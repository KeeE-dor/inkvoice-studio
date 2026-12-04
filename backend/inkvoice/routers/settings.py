"""接口配置、连通性测试与 Gemini 音色库管理路由。"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException
import httpx
import logging

from inkvoice import db

logger = logging.getLogger("inkvoice.settings")
from inkvoice.config import (
    ALLOWED_INLINE_TAGS,
    MAX_CUSTOM_VOICES_QUOTA,
    MINOR_ARCHETYPES,
    OPENAI_STANDARD_VOICES,
    PREBUILT_VOICES,
)
from inkvoice.llm.client import OpenAICompatibleClient, llm_kwargs_from_settings
from inkvoice.models import SettingsUpdate
from inkvoice.tts.factory import build_tts_client_from_settings
from inkvoice.tts.gemini_relay_tts import normalize_gemini_host_root
from inkvoice.tts.gemini_tts import GeminiTTSClient

router = APIRouter(prefix="/api", tags=["settings"])


def _normalize_voice_gender(raw: str | None, fallback_text: str = "") -> str:
    val = (raw or "").strip().lower()
    if val in ("male", "m", "男", "男声"):
        return "male"
    if val in ("female", "f", "女", "女声"):
        return "female"
    if val in ("neutral", "other", "中性", "其他", "其它"):
        return "neutral"
    comb = fallback_text or ""
    if any(k in comb for k in ("非人机械", "非人恶魔", "· 其他/", "· 中性/", "机械男音", "机械女音", "机械骑士", "机械老者", "狂躁机械")):
        return "neutral"
    if "· 男/" in comb or any(k in comb for k in ("男童", "老年男", "中年男", "青年男", "少年男", "糙汉", "猛男", "壮汉", "大叔", "老将军")):
        return "male"
    if "· 女/" in comb or any(k in comb for k in ("女童", "老年女", "中年女", "青年女", "少女", "御姐", "幼女", "老太太", "老奶奶", "老嬷嬷", "女将", "老板娘")):
        return "female"
    return "neutral"


def _load_drama3_local_voices() -> list[dict[str, str]]:
    import json
    from inkvoice.config import BASE_DIR

    voices_dir = BASE_DIR / "drama3-studio" / "Drama3 Windows NVIDIA" / "ui_data" / "voices"
    items: list[dict[str, str]] = []
    if not voices_dir.exists():
        return items
    for p in sorted(voices_dir.iterdir()):
        vf = p / "voice.json"
        if p.is_dir() and vf.is_file():
            try:
                data = json.loads(vf.read_text(encoding="utf-8"))
                name = str(data.get("name") or p.name)
                gender = _normalize_voice_gender(data.get("gender"), f"{p.name} {name}")
                items.append({"id": p.name, "name": name, "gender": gender})
            except Exception:
                continue
    items.sort(key=lambda x: x["name"])
    return items


def _load_indextts_local_voices() -> list[dict[str, str]]:
    import csv
    from inkvoice.config import BASE_DIR

    voices_dir = BASE_DIR / "voices"
    if not voices_dir.is_dir():
        return []

    supported = {".wav", ".mp3", ".flac", ".ogg", ".m4a"}
    stems = {p.stem for p in voices_dir.iterdir() if p.is_file() and p.suffix.lower() in supported}
    if not stems:
        return []

    labels: dict[str, str] = {}
    genders: dict[str, str] = {}
    csv_path = voices_dir / "音色对照表.csv"
    if csv_path.is_file():
        try:
            with csv_path.open("r", encoding="utf-8-sig") as f:
                for row in csv.DictReader(f):
                    fn = (row.get("文件名") or "").strip()
                    if not fn:
                        continue
                    stem = fn.rsplit(".", 1)[0]
                    src = (row.get("来源/分类标签") or row.get("来源") or "").strip()
                    feat = (row.get("角色/特征") or row.get("音色特征与定位") or "").strip()
                    if src and feat:
                        labels[stem] = f"[{src}] {feat}"
                    elif feat:
                        labels[stem] = feat
                    genders[stem] = _normalize_voice_gender(row.get("性别分类"), f"{src} {feat} {stem}")
        except Exception:
            pass

    items = [
        {
            "id": stem,
            "name": labels.get(stem) or stem,
            "gender": genders.get(stem) or _normalize_voice_gender("", stem),
        }
        for stem in sorted(stems)
    ]
    items.sort(key=lambda x: x["name"])
    return items


@router.get("/settings")
def get_settings() -> dict:
    return {
        "settings": db.get_all_settings(),
        "prebuilt_voices": PREBUILT_VOICES,
        "openai_voices": OPENAI_STANDARD_VOICES,
        "drama3_voices": _load_drama3_local_voices(),
        "indextts_voices": _load_indextts_local_voices(),
        "minor_archetypes": MINOR_ARCHETYPES,
        "allowed_inline_tags": sorted(ALLOWED_INLINE_TAGS),
        "custom_voice_quota": MAX_CUSTOM_VOICES_QUOTA,
    }


@router.put("/settings")
def put_settings(body: SettingsUpdate) -> dict:
    updated = db.update_settings(body.model_dump(exclude_none=True))
    return {"settings": updated}


@router.post("/settings/test-llm")
async def test_llm(body: SettingsUpdate | None = None) -> dict:
    settings = db.get_all_settings()
    if body:
        for k, v in body.model_dump(exclude_none=True).items():
            settings[k] = str(v)
    try:
        client = OpenAICompatibleClient(**llm_kwargs_from_settings(settings))
        return await client.test_connection()
    except Exception as exc:
        logger.warning("test-llm 失败: %s", exc)
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/settings/test-tts")
async def test_tts(body: SettingsUpdate | None = None) -> dict:
    settings = db.get_all_settings()
    if body:
        for k, v in body.model_dump(exclude_none=True).items():
            settings[k] = str(v)
    try:
        client, _ = build_tts_client_from_settings(settings)
        return await client.test_connection()
    except Exception as exc:
        logger.warning("test-tts 失败: %s", exc)
        raise HTTPException(status_code=400, detail=str(exc)) from exc


async def _fetch_openai_models(base_url: str, api_key: str) -> list[str]:
    clean_base = (base_url or "https://api.openai.com/v1").strip().rstrip("/")
    headers = {"Authorization": f"Bearer {api_key}"}
    candidates = [f"{clean_base}/models"]
    if not clean_base.endswith("/v1"):
        candidates.append(f"{clean_base}/v1/models")

    is_local = "127.0.0.1" in clean_base or "localhost" in clean_base
    async with httpx.AsyncClient(timeout=20.0, trust_env=not is_local) as client:
        last_err = ""
        for url in candidates:
            resp = await client.get(url, headers=headers)
            if resp.status_code == 404:
                last_err = f"HTTP 404: {resp.text[:200]}"
                continue
            if resp.status_code >= 400:
                raise RuntimeError(f"HTTP {resp.status_code}: {resp.text[:250]}")
            data = resp.json()
            raw_list = data.get("data") if isinstance(data, dict) else None
            if not isinstance(raw_list, list):
                raise RuntimeError(f"接口返回格式异常: {str(data)[:200]}")
            models = sorted({str(item["id"]).strip() for item in raw_list if isinstance(item, dict) and item.get("id")})
            return models
        raise RuntimeError(last_err or "未找到 /models 接口")


async def _fetch_gemini_models(base_url: str, api_key: str) -> list[str]:
    host_root = normalize_gemini_host_root(base_url)
    url = f"{host_root}/v1beta/models"
    is_local = "127.0.0.1" in clean_base or "localhost" in clean_base
    async with httpx.AsyncClient(timeout=20.0, trust_env=not is_local) as client:
        resp = await client.get(url, headers={"x-goog-api-key": api_key}, params={"pageSize": 200})
        if resp.status_code >= 400:
            raise RuntimeError(f"HTTP {resp.status_code}: {resp.text[:250]}")
        data = resp.json()
        raw_list = data.get("models") if isinstance(data, dict) else None
        if not isinstance(raw_list, list):
            return []
        out: set[str] = set()
        for item in raw_list:
            if isinstance(item, dict) and item.get("name"):
                name = str(item["name"]).strip()
                out.add(name.removeprefix("models/"))
        return sorted(out)


@router.post("/settings/list-models")
async def list_available_models(target: str = "llm", body: SettingsUpdate | None = None) -> dict:
    settings = db.get_all_settings()
    if body:
        for k, v in body.model_dump(exclude_none=True).items():
            settings[k] = str(v)

    try:
        if target == "llm":
            api_key = (settings.get("llm_api_key") or "").strip()
            if not api_key:
                raise ValueError("请先填写 LLM API Key")
            models = await _fetch_openai_models(settings.get("llm_base_url", ""), api_key)
        elif target == "tts":
            provider = (settings.get("tts_provider") or "gemini_native").strip()
            if provider == "openai_compatible":
                api_key = (settings.get("tts_openai_api_key") or "").strip()
                if not api_key:
                    raise ValueError("请先填写 OpenAI 兼容 TTS API Key")
                models = await _fetch_openai_models(settings.get("tts_openai_base_url", ""), api_key)
            elif provider == "gemini_relay":
                api_key = (settings.get("gemini_api_key") or settings.get("tts_openai_api_key") or "").strip()
                if not api_key:
                    raise ValueError("请先填写中转站 API Key")
                raw_base = (settings.get("gemini_base_url") or settings.get("tts_openai_base_url") or "").strip()
                host_root = normalize_gemini_host_root(raw_base)
                try:
                    models = await _fetch_openai_models(f"{host_root}/v1", api_key)
                except Exception:
                    models = await _fetch_gemini_models(raw_base, api_key)
            else:
                api_key = (settings.get("gemini_api_key") or "").strip()
                if not api_key:
                    raise ValueError("请先填写 Gemini API Key")
                models = await _fetch_gemini_models(settings.get("gemini_base_url", ""), api_key)
        else:
            raise ValueError(f"未知的 target: {target}")

        return {"ok": True, "target": target, "models": models, "count": len(models)}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/settings/list-remote-voices")
async def list_remote_voices(body: SettingsUpdate | None = None) -> dict:
    """从 OpenAI 兼容 / 本地 IndexTTS 接口的 /v1/voices 拉取可用音色列表。"""
    settings = db.get_all_settings()
    if body:
        for k, v in body.model_dump(exclude_none=True).items():
            settings[k] = str(v)

    provider = (settings.get("tts_provider") or "gemini_native").strip()
    if provider == "drama3":
        base_url = (settings.get("drama3_base_url") or "http://127.0.0.1:8879").strip().rstrip("/")
        ids: list[str] = []
        is_local = "127.0.0.1" in base_url or "localhost" in base_url
        try:
            async with httpx.AsyncClient(timeout=8.0, trust_env=not is_local) as client:
                resp = await client.get(f"{base_url}/api/voices")
                resp.raise_for_status()
                for item in (resp.json().get("voices") or []):
                    if isinstance(item, dict) and item.get("id"):
                        ids.append(str(item["id"]).strip())
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"连接 Drama 3 音色库失败：{exc}") from exc
        if not ids:
            raise HTTPException(
                status_code=400,
                detail="Drama 3 当前音色库为空，请先在 Drama 3 Studio 中添加或导入音色。",
            )
        return {"ok": True, "voices": ids, "count": len(ids)}

    base_url = (settings.get("tts_openai_base_url") or "").strip().rstrip("/")
    if not base_url:
        raise HTTPException(status_code=400, detail="请先填写 TTS Base URL")
    api_key = (settings.get("tts_openai_api_key") or "local").strip()
    candidates = [f"{base_url}/voices"]
    if not base_url.endswith("/v1"):
        candidates.append(f"{base_url}/v1/voices")
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}

    is_local = "127.0.0.1" in base_url or "localhost" in base_url
    try:
        async with httpx.AsyncClient(timeout=10.0, trust_env=not is_local) as client:
            for url in candidates:
                resp = await client.get(url, headers=headers)
                if resp.status_code == 404:
                    continue
                if resp.status_code >= 400:
                    raise RuntimeError(f"HTTP {resp.status_code}: {resp.text[:200]}")
                data = resp.json()
                raw_voices = data.get("voices") if isinstance(data, dict) else data
                if not isinstance(raw_voices, list):
                    raise RuntimeError("返回格式中未包含 voices 列表")
                ids: list[str] = []
                for item in raw_voices:
                    if isinstance(item, str) and item.strip():
                        ids.append(item.strip())
                    elif isinstance(item, dict) and item.get("id"):
                        ids.append(str(item["id"]).strip())
                return {"ok": True, "voices": ids, "count": len(ids)}
        raise RuntimeError("该接口未提供 /voices 端点")
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/voices")
async def list_voices(voice_type: str | None = None) -> dict:
    settings = db.get_all_settings()
    custom_voices: list[dict] = []
    error = ""
    if settings.get("gemini_api_key"):
        try:
            client = GeminiTTSClient(
                api_key=settings["gemini_api_key"],
                model=settings.get("gemini_tts_model", "gemini-3.8-flash-tts"),
                language_code=settings.get("gemini_language_code", "zh-CN"),
                base_url=settings.get("gemini_base_url", ""),
            )
            types = [voice_type] if voice_type else ["prompted", "replicated"]
            custom_voices = await client.list_voices(voice_type=types, page_size=200)
        except Exception as exc:
            error = str(exc)

    return {
        "custom_voices": custom_voices,
        "custom_count": len(custom_voices),
        "custom_quota": MAX_CUSTOM_VOICES_QUOTA,
        "prebuilt_voices": PREBUILT_VOICES,
        "error": error,
    }


@router.delete("/voices/{voice_id}")
async def delete_voice(voice_id: str) -> dict:
    settings = db.get_all_settings()
    try:
        client = GeminiTTSClient(
            api_key=settings["gemini_api_key"],
            model=settings.get("gemini_tts_model", "gemini-3.8-flash-tts"),
            language_code=settings.get("gemini_language_code", "zh-CN"),
            base_url=settings.get("gemini_base_url", ""),
        )
        await client.delete_voice(voice_id)
        return {"ok": True, "deleted": voice_id}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
