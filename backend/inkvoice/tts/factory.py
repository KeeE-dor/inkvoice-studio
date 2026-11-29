"""根据配置构造 Gemini 原生、Gemini 中转站或 OpenAI 兼容 TTS 客户端。"""

from __future__ import annotations

from typing import Union

from inkvoice import db
from inkvoice.tts.drama3_tts import Drama3TTSClient
from inkvoice.tts.gemini_relay_tts import GeminiRelayTTSClient
from inkvoice.tts.gemini_tts import GeminiTTSClient
from inkvoice.tts.openai_tts import OpenAICompatibleTTSClient

TTSClient = Union[GeminiTTSClient, GeminiRelayTTSClient, OpenAICompatibleTTSClient, Drama3TTSClient]


def _as_bool(val: str | bool | None, default: bool = True) -> bool:
    if isinstance(val, bool):
        return val
    if val is None:
        return default
    return str(val).strip().lower() in ("1", "true", "yes", "on")


def build_tts_client_from_settings(settings: dict[str, str] | None = None) -> tuple[TTSClient, int]:
    cfg = settings if settings is not None else db.get_all_settings()
    provider = (cfg.get("tts_provider") or "gemini_native").strip()
    concurrency = max(1, int(cfg.get("gemini_tts_concurrency", "4") or "4"))

    if provider == "drama3":
        return Drama3TTSClient(base_url=cfg.get("drama3_base_url") or "http://127.0.0.1:8879"), concurrency

    if provider == "openai_compatible":
        client = OpenAICompatibleTTSClient(
            base_url=cfg.get("tts_openai_base_url", "https://api.openai.com/v1"),
            api_key=cfg.get("tts_openai_api_key", ""),
            model=cfg.get("tts_openai_model", "gemini-3.8-flash-tts"),
            endpoint=cfg.get("tts_openai_endpoint", "speech"),
            response_format=cfg.get("tts_openai_response_format", "wav"),
            send_instructions=_as_bool(cfg.get("tts_openai_send_instructions"), True),
            keep_inline_tags=_as_bool(cfg.get("tts_openai_keep_inline_tags"), True),
        )
        return client, concurrency

    if provider == "gemini_relay":
        base_url = (
            cfg.get("gemini_base_url")
            or cfg.get("tts_openai_base_url")
            or cfg.get("llm_base_url")
            or ""
        )
        api_key = cfg.get("gemini_api_key") or cfg.get("tts_openai_api_key") or ""
        model = cfg.get("gemini_tts_model") or cfg.get("tts_openai_model") or "gemini-3.8-flash-tts"
        relay_client = GeminiRelayTTSClient(
            base_url=base_url,
            api_key=api_key,
            model=model,
            language_code=cfg.get("gemini_language_code", "zh-CN"),
        )
        return relay_client, concurrency

    gemini_client = GeminiTTSClient(
        api_key=cfg.get("gemini_api_key", ""),
        model=cfg.get("gemini_tts_model", "gemini-3.8-flash-tts"),
        language_code=cfg.get("gemini_language_code", "zh-CN"),
        base_url=cfg.get("gemini_base_url", ""),
    )
    return gemini_client, concurrency
