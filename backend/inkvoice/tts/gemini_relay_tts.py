"""Gemini 中转站 (New API / generateContent) TTS 客户端。"""

from __future__ import annotations

import asyncio
import base64
import time
from typing import Any

import httpx

from inkvoice.config import PREBUILT_VOICE_IDS
from inkvoice.tts.openai_tts import ensure_wav_bytes


def normalize_gemini_host_root(base_url: str) -> str:
    """规范化中转站地址，兼容用户填写带 /v1、/v1beta 或根域名的 URL。"""
    u = (base_url or "https://generativelanguage.googleapis.com").strip().rstrip("/")
    for suffix in ("/v1beta", "/v1"):
        if u.lower().endswith(suffix):
            u = u[: -len(suffix)].rstrip("/")
            break
    return u


def _parse_model_list(model_spec: str, default: str = "gemini-3.8-flash-tts") -> list[str]:
    cleaned = (model_spec or "").replace("，", ",").replace("\r", "\n").replace("\n", ",")
    parts = [p.strip() for p in cleaned.split(",") if p.strip()]
    ordered = list(dict.fromkeys(parts))
    return ordered or [default]


class GeminiRelayTTSClient:
    """通过 /v1beta/models/{model}:generateContent 透传 Gemini 3.8 TTS（适配 New API 等中转站），支持多模型顺延备选与重试。"""

    supports_voice_design = False

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        model: str = "gemini-3.8-flash-tts",
        language_code: str = "zh-CN",
        timeout: float = 120.0,
    ) -> None:
        if not api_key or not api_key.strip():
            raise ValueError("尚未配置 Gemini 中转站 API Key，请先在「接口配置」中填写。")
        self.host_root = normalize_gemini_host_root(base_url)
        self.api_key = api_key.strip()
        self.models = _parse_model_list(model, "gemini-3.8-flash-tts")
        self.model = self.models[0]
        self.last_used_model = self.models[0]
        self.language_code = (language_code or "zh-CN").strip()
        self.timeout = timeout

    def _resolve_voice(self, voice_id: str) -> str:
        v = (voice_id or "").strip()
        if not v or v.startswith("voice_") or v.startswith("voicekey_"):
            return "Charon"
        if v in PREBUILT_VOICE_IDS:
            return v
        # OpenAI 风格名映射到接近的 Gemini 预置音色
        fallback_map = {
            "alloy": "Charon",
            "ash": "Orus",
            "ballad": "Rasalgethi",
            "coral": "Sulafat",
            "echo": "Alnilam",
            "fable": "Schedar",
            "nova": "Aoede",
            "onyx": "Algenib",
            "sage": "Kore",
            "shimmer": "Achernar",
        }
        return fallback_map.get(v.lower(), v)

    async def test_connection(self) -> dict[str, Any]:
        t0 = time.perf_counter()
        wav_bytes = await self.synthesize_line(
            text="你好，这是一段语音接口连通性测试。",
            voice_id="Charon",
        )
        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        return {
            "ok": True,
            "provider": "gemini_relay",
            "model": self.last_used_model,
            "models": self.models,
            "latency_ms": elapsed_ms,
            "bytes": len(wav_bytes),
        }

    async def _post_generate_content(
        self,
        payload: dict[str, Any],
        *,
        model: str | None = None,
    ) -> bytes:
        target_models = _parse_model_list(model, self.model) if (model and model.strip()) else self.models
        headers = {
            "x-goog-api-key": self.api_key,
            "Content-Type": "application/json",
        }

        last_err: Exception | None = None
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            for target_model in target_models:
                url = f"{self.host_root}/v1beta/models/{target_model}:generateContent"
                for attempt in range(6):
                    try:
                        resp = await client.post(url, headers=headers, json=payload)
                        body_low = resp.text.lower()
                        retriable_400 = resp.status_code == 400 and any(
                            h in body_low for h in ("api key not valid", "invalid api key", "upstream", "channel", "quota", "overloaded")
                        )
                        if resp.status_code == 429:
                            last_err = RuntimeError(f"[{target_model}] HTTP 429: {resp.text[:220]}")
                            if attempt < 5:
                                await asyncio.sleep(min(45.0, 4.0 * (2**attempt)))
                                continue
                            break
                        elif resp.status_code in (500, 502, 503, 504) or retriable_400:
                            last_err = RuntimeError(f"[{target_model}] HTTP {resp.status_code}: {resp.text[:220]}")
                            if attempt < 5:
                                await asyncio.sleep(1.5 * (2**attempt))
                                continue
                            break
                        if resp.status_code >= 400:
                            last_err = RuntimeError(f"[{target_model}] HTTP {resp.status_code}: {resp.text[:300]}")
                            if len(target_models) > 1:
                                break
                            raise last_err

                        data = resp.json()
                        parts = (
                            data.get("candidates", [{}])[0]
                            .get("content", {})
                            .get("parts", [])
                        )
                        inline = None
                        for p in parts:
                            inline = p.get("inlineData") or p.get("inline_data")
                            if inline and inline.get("data"):
                                break
                        if not inline or not inline.get("data"):
                            raise RuntimeError(f"generateContent 响应中未找到音频数据: {str(data)[:220]}")

                        raw_bytes = base64.b64decode(inline["data"])
                        mime = str(inline.get("mimeType") or inline.get("mime_type") or "audio/wav").lower()
                        fmt = "pcm" if ("l16" in mime or "pcm" in mime) else ("mp3" if "mp3" in mime or "mpeg" in mime else "wav")
                        wav_bytes = await asyncio.to_thread(ensure_wav_bytes, raw_bytes, response_format=fmt)
                        self.last_used_model = target_model
                        return wav_bytes
                    except (httpx.TimeoutException, httpx.TransportError, KeyError, IndexError, ValueError) as exc:
                        last_err = exc
                        if attempt == 5:
                            break
                        await asyncio.sleep(1.5 * (2**attempt))

        raise RuntimeError(f"Gemini 中转站 TTS 请求失败: {last_err}") from last_err

    async def synthesize_line(
        self,
        *,
        text: str,
        voice_id: str,
        style: str = "",
        voice_prompt: str = "",
        model: str | None = None,
    ) -> bytes:
        clean_text = (text or "").strip()
        if not clean_text:
            raise ValueError("待合成文本为空。")

        target_voice = self._resolve_voice(voice_id)
        payload: dict[str, Any] = {
            "contents": [{"parts": [{"text": clean_text}]}],
            "generationConfig": {
                "responseModalities": ["AUDIO"],
                "speechConfig": {
                    "voiceConfig": {
                        "prebuiltVoiceConfig": {"voiceName": target_voice},
                    }
                },
            },
        }
        return await self._post_generate_content(payload, model=model)

    async def synthesize_multi_speaker(
        self,
        *,
        turns: list[tuple[str, str]],
        speaker_voices: dict[str, str],
        model: str | None = None,
    ) -> bytes:
        """使用 Gemini multiSpeakerVoiceConfig 在单次请求中合成多角色交替对话。"""
        if not turns or len(speaker_voices) < 2:
            raise ValueError("多角色打包合成至少需要 2 个不同说话人。")

        speaker_names = list(speaker_voices.keys())
        transcript = "\n".join(f"{spk}: {txt.strip()}" for spk, txt in turns if txt.strip())
        prompt = f"TTS the following conversation between {' and '.join(speaker_names)}:\n{transcript}"
        payload: dict[str, Any] = {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {
                "responseModalities": ["AUDIO"],
                "speechConfig": {
                    "multiSpeakerVoiceConfig": {
                        "speakerVoiceConfigs": [
                            {
                                "speaker": spk,
                                "voiceConfig": {
                                    "prebuiltVoiceConfig": {"voiceName": self._resolve_voice(vid)},
                                },
                            }
                            for spk, vid in speaker_voices.items()
                        ]
                    }
                },
            },
        }
        return await self._post_generate_content(payload, model=model)
