"""API 请求与响应的 Pydantic 模型定义。"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class SettingsUpdate(BaseModel):
    llm_base_url: str | None = None
    llm_api_key: str | None = None
    llm_model: str | None = None
    llm_concurrency: str | None = None
    llm_json_mode: str | None = None
    llm_analyze_chunk_chars: str | None = None
    llm_direct_chunk_chars: str | None = None
    llm_max_tokens: str | None = None
    llm_timeout_seconds: str | None = None
    llm_model_fallback: str | None = None
    llm_fallback_mode: str | None = None
    llm_max_retries: str | None = None
    gemini_api_key: str | None = None
    gemini_tts_model: str | None = None
    gemini_tts_concurrency: str | None = None
    gemini_language_code: str | None = None
    gemini_base_url: str | None = None
    tts_provider: str | None = None
    tts_openai_base_url: str | None = None
    tts_openai_api_key: str | None = None
    tts_openai_model: str | None = None
    tts_openai_endpoint: str | None = None
    tts_openai_response_format: str | None = None
    tts_openai_send_instructions: str | None = None
    tts_openai_keep_inline_tags: str | None = None
    tts_openai_voices: str | None = None
    tts_multi_speaker: str | None = None
    drama3_multi_speaker: str | None = None
    drama3_base_url: str | None = None
    emotion_intensity_enabled: str | None = None
    thought_sfx_enabled: str | None = None
    voice_qc_enabled: str | None = None
    voice_qc_threshold: str | None = None
    voice_qc_max_retries: str | None = None


class ProjectCreate(BaseModel):
    title: str = Field(..., min_length=1, max_length=200)
    author: str = ""
    description: str = ""
    genre: str = ""
    narrator_pov: str = "third_person"


class ProjectUpdate(BaseModel):
    title: str | None = None
    author: str | None = None
    description: str | None = None
    genre: str | None = None
    narrator_pov: str | None = None


class ReorderFilesRequest(BaseModel):
    file_ids: list[str]


class AnalyzeRequest(BaseModel):
    force: bool = False
    chapter_ids: list[str] | None = None


class CharacterCreate(BaseModel):
    canonical_name: str = Field(..., min_length=1)
    aliases: list[str] = Field(default_factory=list)
    role_tier: Literal["narrator", "major", "supporting", "minor"] = "supporting"
    gender: Literal["male", "female", "neutral"] = "neutral"
    age_group: str = "adult"
    personality: str = ""
    vocal_clues: str = ""
    voice_prompt: str = ""
    voice_description_zh: str = ""
    voice_source: Literal["voice_design", "prebuilt", "archetype"] = "voice_design"
    voice_id: str = ""


class CharacterUpdate(BaseModel):
    canonical_name: str | None = None
    aliases: list[str] | None = None
    role_tier: Literal["narrator", "major", "supporting", "minor"] | None = None
    gender: Literal["male", "female", "neutral"] | None = None
    age_group: str | None = None
    personality: str | None = None
    vocal_clues: str | None = None
    voice_prompt: str | None = None
    voice_description_zh: str | None = None
    voice_source: Literal["voice_design", "prebuilt", "archetype"] | None = None
    voice_id: str | None = None


class MergeCharactersRequest(BaseModel):
    target_id: str
    source_ids: list[str]


class DesignVoiceRequest(BaseModel):
    prompt: str | None = None
    gender: Literal["male", "female", "neutral"] | None = None
    language_code: str | None = None
    display_name: str | None = None


class AuditionRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=1000)
    style: str = ""


class DirectRequest(BaseModel):
    chapter_ids: list[str] | None = None
    force: bool = False
    enable_review: bool = True


class ScriptLineCreate(BaseModel):
    after_line_id: str | None = None
    speaker_name: str = "旁白"
    character_id: str | None = None
    source_text: str = ""
    tts_text: str = ""
    emotion_zh: str = ""
    style: str = ""
    emotion_intensity: int = Field(default=0, ge=0, le=2)
    is_thought: bool = False
    pause_after_ms: int = 300


class ScriptLineUpdate(BaseModel):
    speaker_name: str | None = None
    character_id: str | None = None
    source_text: str | None = None
    tts_text: str | None = None
    emotion_zh: str | None = None
    style: str | None = None
    emotion_intensity: int | None = Field(default=None, ge=0, le=2)
    is_thought: bool | None = None
    pause_after_ms: int | None = None


class SplitLineRequest(BaseModel):
    split_index: int = Field(..., gt=0)


class MergeLinesRequest(BaseModel):
    line_ids: list[str] = Field(..., min_length=2)


class SynthesizeRequest(BaseModel):
    chapter_ids: list[str] | None = None
    only_pending_or_warnings: bool = True


class ExportBundleSpec(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    chapter_ids: list[str] = Field(..., min_length=1)


class ExportRequest(BaseModel):
    formats: list[Literal["mp3", "m4b", "lrc", "srt"]] = Field(default_factory=lambda: ["mp3", "m4b", "lrc"])
    chapter_ids: list[str] | None = None
    bundles: list[ExportBundleSpec] | None = None
    loudnorm: bool = True
    mp3_bitrate: str = "192k"
    m4b_bitrate: str = "128k"
