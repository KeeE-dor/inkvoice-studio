"""OpenAI 兼容 TTS 客户端（支持 /audio/speech 与 /chat/completions audio 输出及自动转码为 WAV）。"""

from __future__ import annotations

import asyncio
import base64
import io
import re
import subprocess
import tempfile
import time
import wave
from pathlib import Path
from typing import Any

import httpx
import imageio_ffmpeg

TAG_STRIP_RE = re.compile(r"<[^<>]{1,40}>")


def strip_inline_tags(text: str) -> str:
    """去除行内表演标签（用于不支持 <sigh> 等标签的普通 OpenAI 兼容 TTS 模型）。"""
    cleaned = TAG_STRIP_RE.sub("", text or "")
    return re.sub(r"\s{2,}", " ", cleaned).strip()


def ensure_wav_bytes(
    raw_bytes: bytes,
    *,
    response_format: str = "wav",
    sample_rate: int = 24000,
) -> bytes:
    """将服务端返回的 WAV / PCM / MP3 等音频统一规范为 24kHz 单声道 16-bit WAV 字节流。"""
    if not raw_bytes:
        raise RuntimeError("TTS 返回了空音频数据")
    if raw_bytes[:4] == b"RIFF":
        return raw_bytes

    fmt = (response_format or "wav").lower().strip()
    if fmt == "pcm":
        buf = io.BytesIO()
        with wave.open(buf, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(sample_rate)
            wf.writeframes(raw_bytes)
        return buf.getvalue()

    # 其他压缩格式（如 mp3 / opus / flac / aac）通过 ffmpeg 转为标准 24kHz 单声道 WAV
    ext = fmt if fmt in ("mp3", "opus", "aac", "flac", "ogg", "webm", "m4a") else "mp3"
    ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
    with tempfile.TemporaryDirectory() as tmpdir:
        in_path = Path(tmpdir) / f"in.{ext}"
        out_path = Path(tmpdir) / "out.wav"
        in_path.write_bytes(raw_bytes)
        cmd = [
            ffmpeg_exe,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(in_path),
            "-ar",
            str(sample_rate),
            "-ac",
            "1",
            "-sample_fmt",
            "s16",
            str(out_path),
        ]
        res = subprocess.run(cmd, shell=False, capture_output=True, text=True, encoding="utf-8", errors="replace")
        if res.returncode != 0 or not out_path.exists():
            raise RuntimeError(f"音频转码 WAV 失败: {res.stderr or res.stdout}")
        return out_path.read_bytes()


def _build_instructions(style: str, voice_prompt: str) -> str:
    parts: list[str] = []
    if voice_prompt and voice_prompt.strip():
        parts.append(voice_prompt.strip())
    if style and style.strip():
        parts.append(f"Delivery style: {style.strip()}")
    return " ".join(parts).strip()


class OpenAICompatibleTTSClient:
    """支持 OpenAI 兼容 /audio/speech 与 /chat/completions 音频合成的客户端（含本地 IndexTTS2 适配）。"""

    supports_voice_design = False
    supports_emotion_intensity = True

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        model: str = "gemini-3.8-flash-tts",
        endpoint: str = "speech",
        response_format: str = "wav",
        send_instructions: bool = True,
        keep_inline_tags: bool = True,
        timeout: float = 120.0,
    ) -> None:
        if not api_key or not api_key.strip():
            raise ValueError("尚未配置 OpenAI 兼容 TTS API Key，请先在「接口配置」中填写。")
        self.base_url = (base_url or "https://api.openai.com/v1").strip().rstrip("/")
        self.api_key = api_key.strip()
        raw_models = [p.strip() for p in re.split(r"[,，\r\n]+", model or "gemini-3.8-flash-tts") if p.strip()]
        self.models = list(dict.fromkeys(raw_models)) or ["gemini-3.8-flash-tts"]
        self.model = self.models[0]
        self.last_used_model = self.models[0]
        self.endpoint = endpoint if endpoint in ("speech", "chat_audio") else "speech"
        self.response_format = (response_format or "wav").strip().lower()
        self.send_instructions = bool(send_instructions)
        self.keep_inline_tags = bool(keep_inline_tags)
        self.timeout = timeout

    def _prepare_text(self, text: str) -> str:
        t = (text or "").strip()
        if not self.keep_inline_tags:
            t = strip_inline_tags(t)
        if not t:
            raise ValueError("待合成文本为空。")
        return t

    async def test_connection(self) -> dict[str, Any]:
        t0 = time.perf_counter()
        wav_bytes = await self.synthesize_line(
            text="你好，这是一段语音接口连通性测试。",
            voice_id="Charon",
            style="calm and clear",
        )
        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        return {
            "ok": True,
            "provider": "openai_compatible",
            "model": self.last_used_model,
            "models": self.models,
            "latency_ms": elapsed_ms,
            "bytes": len(wav_bytes),
        }

    async def _call_speech_endpoint(
        self,
        *,
        text: str,
        voice_id: str,
        instructions: str,
        target_model: str,
        extra_params: dict[str, Any] | None = None,
    ) -> bytes:
        url = f"{self.base_url}/audio/speech"
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        payload: dict[str, Any] = {
            "model": target_model,
            "input": text,
            "voice": voice_id,
            "response_format": self.response_format,
        }
        if self.send_instructions and instructions:
            payload["instructions"] = instructions
        if extra_params:
            payload.update(extra_params)

        last_err: Exception | None = None
        is_local = "127.0.0.1" in self.base_url or "localhost" in self.base_url
        async with httpx.AsyncClient(timeout=self.timeout, trust_env=not is_local) as client:
            for attempt in range(4):
                try:
                    resp = await client.post(url, headers=headers, json=payload)
                    body_low = resp.text.lower()
                    if resp.status_code in (400, 422) and "instructions" in payload:
                        if "instructions" in body_low or "unknown" in body_low or "extra" in body_low or "unrecognized" in body_low:
                            payload.pop("instructions", None)
                            continue
                    retriable_400 = resp.status_code == 400 and any(
                        h in body_low for h in ("api key not valid", "invalid api key", "upstream", "channel", "quota", "overloaded")
                    )
                    if resp.status_code == 429:
                        last_err = RuntimeError(f"[{target_model}] HTTP 429: {resp.text[:200]}")
                        if attempt < 5:
                            await asyncio.sleep(min(45.0, 4.0 * (2**attempt)))
                            continue
                        break
                    elif resp.status_code in (500, 502, 503, 504) or retriable_400:
                        last_err = RuntimeError(f"[{target_model}] HTTP {resp.status_code}: {resp.text[:200]}")
                        if attempt < 5:
                            await asyncio.sleep(1.5 * (2**attempt))
                            continue
                        break
                    if resp.status_code >= 400:
                        raise RuntimeError(f"[{target_model}] HTTP {resp.status_code}: {resp.text[:300]}")
                    return await asyncio.to_thread(
                        ensure_wav_bytes,
                        resp.content,
                        response_format=self.response_format,
                    )
                except (httpx.TimeoutException, httpx.TransportError) as exc:
                    last_err = exc
                    if attempt == 5:
                        break
                    await asyncio.sleep(1.5 * (2**attempt))

        raise RuntimeError(f"OpenAI 兼容 TTS 请求失败: {last_err}") from last_err

    async def _call_chat_audio_endpoint(
        self,
        *,
        text: str,
        voice_id: str,
        instructions: str,
        target_model: str,
    ) -> bytes:
        url = f"{self.base_url}/chat/completions"
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        audio_fmt = "wav" if self.response_format == "wav" else "mp3"
        sys_prompt = (
            "Read the user's text verbatim as audiobook narration without adding or omitting words."
        )
        if self.send_instructions and instructions:
            sys_prompt += f" Voice and delivery instructions: {instructions}"

        payload: dict[str, Any] = {
            "model": target_model,
            "modalities": ["text", "audio"],
            "audio": {"voice": voice_id, "format": audio_fmt},
            "messages": [
                {"role": "system", "content": sys_prompt},
                {"role": "user", "content": text},
            ],
        }

        last_err: Exception | None = None
        is_local = "127.0.0.1" in self.base_url or "localhost" in self.base_url
        async with httpx.AsyncClient(timeout=self.timeout, trust_env=not is_local) as client:
            for attempt in range(6):
                try:
                    resp = await client.post(url, headers=headers, json=payload)
                    body_low = resp.text.lower()
                    retriable_400 = resp.status_code == 400 and any(
                        h in body_low for h in ("api key not valid", "invalid api key", "upstream", "channel", "quota", "overloaded")
                    )
                    if resp.status_code == 429:
                        last_err = RuntimeError(f"[{target_model}] HTTP 429: {resp.text[:200]}")
                        if attempt < 5:
                            await asyncio.sleep(min(45.0, 4.0 * (2**attempt)))
                            continue
                        break
                    elif resp.status_code in (500, 502, 503, 504) or retriable_400:
                        last_err = RuntimeError(f"[{target_model}] HTTP {resp.status_code}: {resp.text[:200]}")
                        if attempt < 5:
                            await asyncio.sleep(1.5 * (2**attempt))
                            continue
                        break
                    if resp.status_code >= 400:
                        raise RuntimeError(f"[{target_model}] HTTP {resp.status_code}: {resp.text[:300]}")
                    data = resp.json()
                    msg = data["choices"][0]["message"]
                    b64_audio = (msg.get("audio") or {}).get("data")
                    detected_fmt = audio_fmt
                    if not b64_audio:
                        content_str = str(msg.get("content") or "")
                        m = re.search(
                            r"data:audio/([a-zA-Z0-9.+-]+);base64,([A-Za-z0-9+/=\s]+)",
                            content_str,
                        )
                        if m:
                            sub_fmt = m.group(1).lower()
                            if "mp3" in sub_fmt or "mpeg" in sub_fmt:
                                detected_fmt = "mp3"
                            elif "wav" in sub_fmt:
                                detected_fmt = "wav"
                            b64_audio = re.sub(r"\s+", "", m.group(2))
                    if not b64_audio:
                        raise RuntimeError("chat/completions 响应中未包含音频数据")
                    raw_audio = base64.b64decode(b64_audio)
                    return await asyncio.to_thread(
                        ensure_wav_bytes,
                        raw_audio,
                        response_format=detected_fmt,
                    )
                except (httpx.TimeoutException, httpx.TransportError, KeyError, ValueError) as exc:
                    last_err = exc
                    if attempt == 5:
                        break
                    await asyncio.sleep(1.5 * (2**attempt))

        raise RuntimeError(f"OpenAI Chat Audio TTS 请求失败: {last_err}") from last_err

    async def synthesize_line(
        self,
        *,
        text: str,
        voice_id: str,
        style: str = "",
        voice_prompt: str = "",
        model: str | None = None,
        emotion_intensity: int | None = None,
        emotion_zh: str = "",
        is_narrator: bool = False,
    ) -> bytes:
        prepared = self._prepare_text(text)
        if model and model.strip():
            raw = [p.strip() for p in re.split(r"[,，\r\n]+", model) if p.strip()]
            target_models = list(dict.fromkeys(raw)) or self.models
        else:
            target_models = self.models
        target_voice = (voice_id or "Charon").strip()
        is_local = "127.0.0.1" in self.base_url or "localhost" in self.base_url

        eff_style = style
        extra_params: dict[str, Any] | None = None
        if emotion_intensity is not None:
            level = max(0, min(2, int(emotion_intensity)))
            if is_narrator or level <= 0:
                eff_style = ""
            elif level == 1 and style:
                eff_style = f"subtle and natural, {style}"

            if is_local or any("indextts" in m.lower() for m in target_models):
                if is_narrator or level <= 0:
                    extra_params = {"emo_alpha": 0.6, "temperature": 0.68, "top_p": 0.78}
                elif level == 1:
                    extra_params = {"emo_alpha": 0.8, "temperature": 0.74, "top_p": 0.82}
                else:
                    extra_params = {"emo_alpha": 1.0, "temperature": 0.82, "top_p": 0.86}

        if emotion_intensity is not None and (is_local or any("indextts" in m.lower() for m in target_models)):
            # 传给 IndexTTS QwenEmotion 统一使用中文：1/2 档优先传中文情绪标注，0 档或无标注时留空由服务端自动取中文台词原文
            level = max(0, min(2, int(emotion_intensity)))
            zh_emo = (emotion_zh or "").strip()
            instructions = zh_emo if (not is_narrator and level >= 1 and zh_emo) else ""
        else:
            instructions = _build_instructions(eff_style, voice_prompt)

        last_err: Exception | None = None
        for target_model in target_models:
            try:
                if self.endpoint == "chat_audio":
                    wav = await self._call_chat_audio_endpoint(
                        text=prepared,
                        voice_id=target_voice,
                        instructions=instructions,
                        target_model=target_model,
                    )
                else:
                    use_extra = extra_params if (is_local or "indextts" in target_model.lower()) else None
                    wav = await self._call_speech_endpoint(
                        text=prepared,
                        voice_id=target_voice,
                        instructions=instructions,
                        target_model=target_model,
                        extra_params=use_extra,
                    )
                self.last_used_model = target_model
                return wav
            except Exception as exc:
                last_err = exc
                continue

        raise RuntimeError(f"OpenAI 兼容 TTS 请求失败: {last_err}") from last_err
