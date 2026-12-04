"""应用配置、路径常量、预置音色库与 Gemini 3.8 TTS 表演标签白名单。"""

from __future__ import annotations

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[2]


def get_data_dir() -> Path:
    env_dir = os.environ.get("INKVOICE_DATA_DIR")
    if env_dir:
        return Path(env_dir).resolve()
    return BASE_DIR / "data"


def get_db_path() -> Path:
    return get_data_dir() / "inkvoice.db"


def get_projects_dir() -> Path:
    return get_data_dir() / "projects"


DEFAULT_SETTINGS: dict[str, str] = {
    "llm_base_url": os.environ.get("LLM_BASE_URL", "https://api.openai.com/v1"),
    "llm_api_key": os.environ.get("LLM_API_KEY", ""),
    "llm_model": os.environ.get("LLM_MODEL", "gpt-4o-mini"),
    "llm_concurrency": "4",
    "llm_json_mode": "auto",  # auto | json_object | text
    "llm_analyze_chunk_chars": "25000",
    "llm_direct_chunk_chars": "5000",
    "llm_max_tokens": "16384",
    "llm_timeout_seconds": "300",
    "llm_model_fallback": "true",
    "llm_fallback_mode": "sequential",  # sequential | round_robin
    "llm_max_retries": "3",
    "gemini_api_key": os.environ.get("GEMINI_API_KEY", ""),
    "gemini_tts_model": os.environ.get("GEMINI_TTS_MODEL", "gemini-3.8-flash-tts"),
    "gemini_tts_concurrency": "4",
    "gemini_language_code": "zh-CN",
    "gemini_base_url": "",
    "tts_provider": "drama3",  # drama3 | openai_compatible | gemini_relay | gemini_native
    "tts_openai_base_url": os.environ.get("TTS_OPENAI_BASE_URL", "https://api.openai.com/v1"),
    "tts_openai_api_key": os.environ.get("TTS_OPENAI_API_KEY", ""),
    "tts_openai_model": os.environ.get("TTS_OPENAI_MODEL", "gemini-3.8-flash-tts"),
    "tts_openai_endpoint": "speech",  # speech (/audio/speech) | chat_audio (/chat/completions)
    "tts_openai_response_format": "wav",  # wav | mp3 | pcm
    "tts_openai_send_instructions": "true",
    "tts_openai_keep_inline_tags": "true",
    "tts_openai_voices": "",
    "tts_multi_speaker": "true",
    "drama3_multi_speaker": "false",
    "drama3_base_url": "http://127.0.0.1:8879",
    "emotion_intensity_enabled": "true",
    "thought_sfx_enabled": "true",
    "voice_qc_enabled": "true",
    "voice_qc_threshold": "0.65",
    "voice_qc_max_retries": "2",
}

# OpenAI 兼容 TTS 常见标准音色
OPENAI_STANDARD_VOICES: list[dict[str, str]] = [
    {"id": "alloy", "name": "alloy", "gender": "neutral", "style": "均衡自然", "desc": "Balanced neutral"},
    {"id": "ash", "name": "ash", "gender": "male", "style": "清晰沉稳", "desc": "Clear, composed"},
    {"id": "ballad", "name": "ballad", "gender": "male", "style": "叙事抒情", "desc": "Storytelling, warm"},
    {"id": "coral", "name": "coral", "gender": "female", "style": "温暖明快", "desc": "Warm, expressive"},
    {"id": "echo", "name": "echo", "gender": "male", "style": "醇厚男声", "desc": "Deep, resonant"},
    {"id": "fable", "name": "fable", "gender": "neutral", "style": "故事感强", "desc": "Expressive narrative"},
    {"id": "nova", "name": "nova", "gender": "female", "style": "清亮活泼", "desc": "Bright, lively"},
    {"id": "onyx", "name": "onyx", "gender": "male", "style": "低沉磁性", "desc": "Deep, authoritative"},
    {"id": "sage", "name": "sage", "gender": "female", "style": "知性从容", "desc": "Calm, thoughtful"},
    {"id": "shimmer", "name": "shimmer", "gender": "female", "style": "轻柔细腻", "desc": "Soft, gentle"},
]

# Gemini 3.8 TTS 官方支持的 30 个预置 Studio 音色
PREBUILT_VOICES: list[dict[str, str]] = [
    {"id": "Charon", "name": "Charon", "gender": "male", "style": "沉稳博学", "desc": "Informative, steady male"},
    {"id": "Kore", "name": "Kore", "gender": "female", "style": "坚定干练", "desc": "Firm, clear female"},
    {"id": "Puck", "name": "Puck", "gender": "male", "style": "明快朝气", "desc": "Upbeat, lively male"},
    {"id": "Aoede", "name": "Aoede", "gender": "female", "style": "清风自然", "desc": "Breezy, natural female"},
    {"id": "Zephyr", "gender": "female", "style": "明亮清新", "desc": "Bright female"},
    {"id": "Fenrir", "name": "Fenrir", "gender": "male", "style": "情绪饱满", "desc": "Excitable, expressive male"},
    {"id": "Leda", "name": "Leda", "gender": "female", "style": "年轻灵动", "desc": "Youthful female"},
    {"id": "Orus", "name": "Orus", "gender": "male", "style": "果断硬朗", "desc": "Firm male"},
    {"id": "Callirrhoe", "name": "Callirrhoe", "gender": "female", "style": "随和从容", "desc": "Easy-going female"},
    {"id": "Autonoe", "name": "Autonoe", "gender": "female", "style": "透亮悦耳", "desc": "Bright female"},
    {"id": "Enceladus", "name": "Enceladus", "gender": "male", "style": "带气声感", "desc": "Breathy male"},
    {"id": "Iapetus", "name": "Iapetus", "gender": "male", "style": "清晰稳重", "desc": "Clear male"},
    {"id": "Umbriel", "name": "Umbriel", "gender": "male", "style": "平和随性", "desc": "Easy-going male"},
    {"id": "Algieba", "name": "Algieba", "gender": "male", "style": "顺滑磁性", "desc": "Smooth male"},
    {"id": "Despina", "name": "Despina", "gender": "female", "style": "温润丝滑", "desc": "Smooth female"},
    {"id": "Erinome", "name": "Erinome", "gender": "female", "style": "清澈明晰", "desc": "Clear female"},
    {"id": "Algenib", "name": "Algenib", "gender": "male", "style": "微沙哑质感", "desc": "Gravelly male"},
    {"id": "Rasalgethi", "name": "Rasalgethi", "gender": "male", "style": "叙事感强", "desc": "Informative male"},
    {"id": "Laomedeia", "name": "Laomedeia", "gender": "female", "style": "轻快活泼", "desc": "Upbeat female"},
    {"id": "Achernar", "name": "Achernar", "gender": "female", "style": "轻柔细腻", "desc": "Soft female"},
    {"id": "Alnilam", "name": "Alnilam", "gender": "male", "style": "浑厚坚定", "desc": "Firm male"},
    {"id": "Schedar", "name": "Schedar", "gender": "male", "style": "平稳均衡", "desc": "Even male"},
    {"id": "Gacrux", "name": "Gacrux", "gender": "female", "style": "成熟端庄", "desc": "Mature female"},
    {"id": "Pulcherrima", "name": "Pulcherrima", "gender": "female", "style": "直爽明朗", "desc": "Forward female"},
    {"id": "Achird", "name": "Achird", "gender": "male", "style": "亲切友善", "desc": "Friendly male"},
    {"id": "Zubenelgenubi", "name": "Zubenelgenubi", "gender": "male", "style": "松弛口语", "desc": "Casual male"},
    {"id": "Vindemiatrix", "name": "Vindemiatrix", "gender": "female", "style": "温柔舒缓", "desc": "Gentle female"},
    {"id": "Sadachbia", "name": "Sadachbia", "gender": "female", "style": "鲜活生动", "desc": "Lively female"},
    {"id": "Sadaltager", "name": "Sadaltager", "gender": "male", "style": "博闻稳健", "desc": "Knowledgeable male"},
    {"id": "Sulafat", "name": "Sulafat", "gender": "female", "style": "温暖治愈", "desc": "Warm female"},
]

PREBUILT_VOICE_IDS: set[str] = {v["id"] for v in PREBUILT_VOICES}

# 6 个可复用的龙套原型槽位，避免龙套角色耗尽 Gemini 每项目 200 个自定义音色的配额
MINOR_ARCHETYPES: dict[str, dict[str, str]] = {
    "minor_young_male": {
        "display_name": "龙套-青年男声",
        "gender": "male",
        "fallback_voice": "Puck",
        "voice_description_zh": "清亮有朝气的青年男声，适合路人少年、年轻弟子或侍从",
        "voice_prompt": "A clear, youthful Mandarin-speaking male voice in his early 20s with natural conversational pacing and bright articulation.",
    },
    "minor_middle_male": {
        "display_name": "龙套-中年男声",
        "gender": "male",
        "fallback_voice": "Orus",
        "voice_description_zh": "稳重干练的中年男声，适合掌柜、护卫、官员等配角",
        "voice_prompt": "A steady, grounded Mandarin-speaking male voice in his late 30s with firm resonance and clear diction.",
    },
    "minor_elder_male": {
        "display_name": "龙套-老年男声",
        "gender": "male",
        "fallback_voice": "Algenib",
        "voice_description_zh": "略带沧桑沙哑的老年男声，适合老者、长老、说书老人",
        "voice_prompt": "A weathered, slightly gravelly Mandarin-speaking elderly male voice in his 60s with unhurried, seasoned delivery.",
    },
    "minor_young_female": {
        "display_name": "龙套-青年女声",
        "gender": "female",
        "fallback_voice": "Leda",
        "voice_description_zh": "清脆柔和的年轻女声，适合丫鬟、少女、女弟子等龙套",
        "voice_prompt": "A crisp, gentle Mandarin-speaking young female voice in her early 20s with natural rhythm and clear tone.",
    },
    "minor_middle_female": {
        "display_name": "龙套-中年女声",
        "gender": "female",
        "fallback_voice": "Kore",
        "voice_description_zh": "端庄清晰的成熟女声，适合妇人、女掌柜、师长等配角",
        "voice_prompt": "A poised, articulate Mandarin-speaking adult female voice in her late 30s with warm yet composed tone.",
    },
    "minor_elder_female": {
        "display_name": "龙套-老年女声",
        "gender": "female",
        "fallback_voice": "Gacrux",
        "voice_description_zh": "慈祥或威严的老年女声，适合老太太、嬷嬷、老前辈",
        "voice_prompt": "A mature, resonant Mandarin-speaking elderly female voice in her 60s with measured, expressive cadence.",
    },
}

# Gemini 3.8 TTS 官方白名单行内标签（非白名单标签会被自动清洗掉）
ALLOWED_INLINE_TAGS: set[str] = {
    "argh",
    "breath",
    "heavy breath",
    "exhales",
    "cackle",
    "cheer",
    "chuckle",
    "chuckles",
    "cough",
    "cry",
    "gasp",
    "giggle",
    "groan",
    "grunt",
    "grr",
    "hiss",
    "laugh",
    "laughter",
    "moan",
    "pant",
    "pff",
    "phew",
    "scream",
    "shout",
    "shriek",
    "sigh",
    "sighs",
    "sneeze",
    "snicker",
    "snort",
    "sob",
    "throat-clearing",
    "tsk",
    "whimper",
    "whispers",
    "whispering",
    "yawn",
    "short pause",
    "long pause",
}

MAX_CUSTOM_VOICES_QUOTA = 200
