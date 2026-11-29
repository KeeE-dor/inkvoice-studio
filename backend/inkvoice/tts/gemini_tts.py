"""Google Gemini 3.8 Flash TTS 客户端封装（Interactions API + Voice Design）。"""

from __future__ import annotations

import asyncio
import base64
import time
from pathlib import Path
from typing import Any

from google import genai

from inkvoice.config import MAX_CUSTOM_VOICES_QUOTA


def decode_audio_payload(data: Any) -> bytes:
    """兼容 google-genai 返回 base64 str 或已解码 bytes 的音频载荷。"""
    if data is None:
        return b""
    if isinstance(data, (bytes, bytearray)):
        raw = bytes(data)
        if raw.startswith(b"RIFF"):
            return raw
        # 可能是 base64 bytes
        try:
            decoded = base64.b64decode(raw, validate=True)
            if decoded:
                return decoded
        except Exception:
            pass
        return raw
    if isinstance(data, str):
        return base64.b64decode(data)
    raise TypeError(f"不支持的音频数据类型: {type(data)}")


def extract_interaction_audio(interaction: Any) -> bytes:
    """从 Interaction 响应中提取音频字节（优先 output_audio，兜底遍历 steps）。"""
    out_audio = getattr(interaction, "output_audio", None)
    if out_audio is not None and getattr(out_audio, "data", None):
        return decode_audio_payload(out_audio.data)

    steps = getattr(interaction, "steps", None) or []
    for step in reversed(steps):
        if getattr(step, "type", None) == "model_output":
            for item in getattr(step, "content", None) or []:
                if getattr(item, "type", None) == "audio" and getattr(item, "data", None):
                    return decode_audio_payload(item.data)

    raise RuntimeError("Gemini TTS 未返回音频数据。")


class GeminiTTSClient:
    """封装 Gemini 3.8 Flash TTS（Voice Design、音色管理与带导演控制的语音合成）。"""

    supports_voice_design = True

    def __init__(
        self,
        api_key: str,
        model: str = "gemini-3.8-flash-tts",
        language_code: str = "zh-CN",
        base_url: str = "",
    ) -> None:
        if not api_key:
            raise ValueError("尚未配置 Gemini API Key，请先在右上角「接口配置」中填写。")
        self.api_key = api_key.strip()
        self.model = (model or "gemini-3.8-flash-tts").strip()
        self.language_code = (language_code or "zh-CN").strip()
        http_options: dict[str, Any] = {"api_version": "v1beta"}
        if base_url and base_url.strip():
            http_options["base_url"] = base_url.strip().rstrip("/")
        self.client = genai.Client(api_key=self.api_key, http_options=http_options)

    async def test_connection(self) -> dict[str, Any]:
        t0 = time.perf_counter()

        def _call() -> Any:
            return self.client.voices.list(type_=["prompted"], page_size=200)

        resp = await asyncio.to_thread(_call)
        voices = getattr(resp, "voices", None) or []
        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        return {
            "ok": True,
            "model": self.model,
            "latency_ms": elapsed_ms,
            "custom_voice_count": len(voices),
            "custom_voice_quota": MAX_CUSTOM_VOICES_QUOTA,
        }

    async def list_voices(
        self,
        voice_type: list[str] | None = None,
        language_code: list[str] | None = None,
        page_size: int = 100,
    ) -> list[dict[str, Any]]:
        def _call() -> Any:
            kwargs: dict[str, Any] = {"page_size": page_size}
            if voice_type:
                kwargs["type_"] = voice_type
            if language_code:
                kwargs["language_code"] = language_code
            return self.client.voices.list(**kwargs)

        resp = await asyncio.to_thread(_call)
        items = getattr(resp, "voices", None) or []
        result: list[dict[str, Any]] = []
        for v in items:
            result.append(
                {
                    "id": getattr(v, "id", ""),
                    "display_name": getattr(v, "display_name", ""),
                    "type": getattr(v, "type", ""),
                    "gender": getattr(v, "gender", ""),
                    "language_code": getattr(v, "language_code", ""),
                    "description": getattr(v, "description", ""),
                }
            )
        return result

    async def delete_voice(self, voice_id: str) -> None:
        def _call() -> None:
            self.client.voices.delete(id=voice_id)

        await asyncio.to_thread(_call)

    async def design_voice(
        self,
        *,
        display_name: str,
        prompt: str,
        gender: str = "neutral",
        language_code: str | None = None,
        sample_out_path: Path | None = None,
    ) -> tuple[str, bytes]:
        if gender not in ("male", "female", "neutral"):
            gender = "neutral"
        lang = language_code or self.language_code or "zh-CN"

        def _call() -> Any:
            return self.client.voices.create(
                store=True,
                voice={
                    "model": self.model,
                    "type": "prompted",
                    "display_name": display_name[:60],
                    "gender": gender,
                    "language_code": lang,
                    "prompted": {"input": prompt.strip()},
                },
            )

        last_err: Exception | None = None
        created = None
        for attempt in range(3):
            try:
                created = await asyncio.to_thread(_call)
                break
            except Exception as exc:
                last_err = exc
                if attempt == 2:
                    raise RuntimeError(f"Voice Design 创建失败: {last_err}") from last_err
                await asyncio.sleep(1.5 * (2**attempt))

        voice_id = getattr(created, "id", "")
        if not voice_id:
            raise RuntimeError("Voice Design 未返回有效 voice_id。")

        sample_obj = getattr(created, "sample_audio", None)
        sample_bytes = b""
        if sample_obj is not None and getattr(sample_obj, "data", None):
            sample_bytes = decode_audio_payload(sample_obj.data)
            if sample_out_path is not None and sample_bytes:
                sample_out_path.parent.mkdir(parents=True, exist_ok=True)
                sample_out_path.write_bytes(sample_bytes)

        return voice_id, sample_bytes

    async def synthesize_line(
        self,
        *,
        text: str,
        voice_id: str,
        style: str = "",
        voice_prompt: str = "",
        model: str | None = None,
    ) -> bytes:
        clean_text = text.strip()
        if not clean_text:
            raise ValueError("待合成文本为空。")

        metadata: dict[str, Any] = {"type": "speech_metadata"}
        if style and style.strip():
            metadata["style"] = style.strip()

        target_model = (model or self.model).strip()
        target_voice = (voice_id or "Charon").strip()

        def _call() -> Any:
            return self.client.interactions.create(
                model=target_model,
                input=[
                    {
                        "type": "user_input",
                        "content": [
                            {
                                "type": "text",
                                "text": clean_text,
                                "annotations": [metadata],
                            }
                        ],
                    }
                ],
                response_format={"type": "audio", "mime_type": "audio/wav"},
                generation_config={
                    "speech_config": [{"voice": target_voice}],
                },
            )

        last_err: Exception | None = None
        for attempt in range(4):
            try:
                interaction = await asyncio.to_thread(_call)
                return extract_interaction_audio(interaction)
            except Exception as exc:
                last_err = exc
                if attempt == 3:
                    break
                await asyncio.sleep(1.5 * (2**attempt))

        raise RuntimeError(f"Gemini TTS 合成失败: {last_err}") from last_err
