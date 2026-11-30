"""Stage A 剧情分析、演员表管理、角色合并与 Gemini Voice Design 音色试听路由。"""

from __future__ import annotations

import asyncio
import re
from fastapi import APIRouter, HTTPException

from inkvoice import db
from inkvoice.jobs import job_manager
from inkvoice.llm.analyzer import analyze_project
from inkvoice.models import (
    AnalyzeRequest,
    AuditionRequest,
    CharacterCreate,
    CharacterUpdate,
    DesignVoiceRequest,
    MergeCharactersRequest,
)
from inkvoice.tts.factory import build_tts_client_from_settings
from inkvoice.tts.gemini_tts import GeminiTTSClient

router = APIRouter(prefix="/api", tags=["cast"])


def _get_gemini_tts_client():
    client, _ = build_tts_client_from_settings()
    if not getattr(client, "supports_voice_design", False):
        raise HTTPException(
            status_code=400,
            detail="当前模式不支持 Voice Design 捏音色（仅 Gemini 官方原生或 Drama 3 Studio 支持）；请直接为角色选择音色后点击「试音」。",
        )
    return client


@router.post("/projects/{project_id}/analyze")
async def start_analyze(project_id: str, body: AnalyzeRequest | None = None) -> dict:
    if not db.get_project(project_id):
        raise HTTPException(status_code=404, detail="项目不存在")
    req = body or AnalyzeRequest()
    job = job_manager.start_job(
        project_id,
        "analyze",
        lambda cb, cancel: analyze_project(
            project_id,
            force=req.force,
            chapter_ids=req.chapter_ids,
            progress_cb=cb,
            cancel_event=cancel,
        ),
        message="准备浏览全书剧情与提取角色...",
    )
    return {"job": job}


@router.get("/projects/{project_id}/characters")
def list_characters(project_id: str) -> dict:
    if not db.get_project(project_id):
        raise HTTPException(status_code=404, detail="项目不存在")
    return {"characters": db.list_characters(project_id)}


@router.post("/projects/{project_id}/characters")
def create_character(project_id: str, body: CharacterCreate) -> dict:
    if not db.get_project(project_id):
        raise HTTPException(status_code=404, detail="项目不存在")
    ch = db.upsert_character(project_id=project_id, **body.model_dump())
    return {"character": ch}


@router.put("/characters/{character_id}")
def update_character(character_id: str, body: CharacterUpdate) -> dict:
    ch = db.update_character(character_id, **body.model_dump(exclude_none=True))
    if not ch:
        raise HTTPException(status_code=404, detail="角色不存在")
    return {"character": ch}


@router.delete("/characters/{character_id}")
def delete_character(character_id: str) -> dict:
    ok = db.delete_character(character_id)
    if not ok:
        raise HTTPException(status_code=404, detail="角色不存在")
    return {"ok": True}


@router.post("/projects/{project_id}/characters/merge")
def merge_characters(project_id: str, body: MergeCharactersRequest) -> dict:
    merged = db.merge_characters(project_id, body.target_id, body.source_ids)
    if not merged:
        raise HTTPException(status_code=404, detail="目标角色不存在")
    return {"character": merged, "characters": db.list_characters(project_id)}


@router.post("/characters/{character_id}/design-voice")
async def design_character_voice(character_id: str, body: DesignVoiceRequest | None = None) -> dict:
    ch = db.get_character(character_id)
    if not ch:
        raise HTTPException(status_code=404, detail="角色不存在")

    prompt = (body.prompt if body and body.prompt else ch.get("voice_prompt")) or ""
    if not prompt.strip():
        raise HTTPException(status_code=400, detail="请先填写英文音色设计提示词 (voice_prompt)")

    gender = (body.gender if body and body.gender else ch.get("gender")) or "neutral"
    display_name = (body.display_name if body and body.display_name else ch["canonical_name"]) or "Character"
    lang = body.language_code if body and body.language_code else None

    p_dir = db.project_dir(ch["project_id"])
    sample_path = p_dir / "samples" / f"{ch['id']}.wav"

    try:
        client = _get_gemini_tts_client()
        voice_id, _ = await client.design_voice(
            display_name=display_name,
            prompt=prompt,
            gender=gender,
            language_code=lang,
            sample_out_path=sample_path,
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    updated = db.update_character(
        character_id,
        voice_prompt=prompt,
        gender=gender,
        voice_source="voice_design",
        voice_id=voice_id,
        sample_audio_path=str(sample_path) if sample_path.exists() else "",
    )
    return {"character": updated}


@router.post("/characters/{character_id}/audition")
async def audition_character(character_id: str, body: AuditionRequest) -> dict:
    from urllib.parse import quote
    from inkvoice.routers.audio import find_local_voice_ref_file

    ch = db.get_character(character_id)
    if not ch:
        raise HTTPException(status_code=404, detail="角色不存在")

    voice_id = (ch.get("voice_id") or "").strip()
    # 优先直接播放本地参考音色原声，免去等待 TTS 实时生成
    if voice_id and find_local_voice_ref_file(voice_id) is not None:
        return {
            "audio_url": f"/api/audio/voice-ref/{quote(voice_id, safe='')}?t={db.new_id()}",
            "source": "reference",
        }
    if ch.get("sample_audio_path") and Path(ch["sample_audio_path"]).is_file():
        return {
            "audio_url": f"/api/audio/sample/{character_id}?kind=sample&t={db.new_id()}",
            "source": "sample",
        }

    p_dir = db.project_dir(ch["project_id"])
    audition_path = p_dir / "samples" / f"{ch['id']}_audition.wav"
    audition_path.parent.mkdir(parents=True, exist_ok=True)

    try:
        client, _ = build_tts_client_from_settings()
        wav_bytes = await client.synthesize_line(
            text=body.text,
            voice_id=voice_id or "Charon",
            style=body.style,
            voice_prompt=ch.get("voice_prompt", ""),
        )
        audition_path.write_bytes(wav_bytes)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return {"audio_url": f"/api/audio/sample/{character_id}?kind=audition&t={db.new_id()}"}


@router.post("/projects/{project_id}/design-all-voices")
async def design_all_voices(project_id: str) -> dict:
    if not db.get_project(project_id):
        raise HTTPException(status_code=404, detail="项目不存在")
    client = _get_gemini_tts_client()

    async def _run(progress_cb, cancel_event: asyncio.Event):
        chars = db.list_characters(project_id)
        targets = [
            c
            for c in chars
            if c["role_tier"] in ("narrator", "major", "supporting")
            and not str(c.get("voice_id") or "").startswith("voice_")
            and c.get("voice_prompt")
        ]
        total = len(targets)
        if total == 0:
            await progress_cb(1, 1, "所有主要角色均已拥有专属音色。")
            return {"designed": 0}

        p_dir = db.project_dir(project_id)
        done = 0
        for ch in targets:
            if cancel_event.is_set():
                break
            sample_path = p_dir / "samples" / f"{ch['id']}.wav"
            voice_id, _ = await client.design_voice(
                display_name=ch["canonical_name"],
                prompt=ch["voice_prompt"],
                gender=ch.get("gender", "neutral"),
                sample_out_path=sample_path,
            )
            db.update_character(
                ch["id"],
                voice_source="voice_design",
                voice_id=voice_id,
                sample_audio_path=str(sample_path) if sample_path.exists() else "",
            )
            done += 1
            await progress_cb(done, total, f"已为「{ch['canonical_name']}」生成定制音色 ({done}/{total})")
        return {"designed": done}

    job = job_manager.start_job(project_id, "design_voices", _run, message="正在批量生成定制音色...")
    return {"job": job}


_FEMALE_VOICE_RE = re.compile(r"(_女_|/女/|女/|女声|少女|御姐|萝莉|大妈|老太|阿姨|女性|\bfemale\b)", re.IGNORECASE)
_MALE_VOICE_RE = re.compile(r"(_男_|/男/|男/|男声|大叔|正太|老头|男性|\bmale\b)", re.IGNORECASE)


def _infer_voice_gender(vid: str, hint: str = "") -> str:
    combined = f"{vid} {hint}".strip()
    is_female = bool(_FEMALE_VOICE_RE.search(combined))
    is_male = bool(_MALE_VOICE_RE.search(combined))
    if is_female and not is_male:
        return "female"
    if is_male and not is_female:
        return "male"
    return "neutral"


def _is_gender_compatible(char_gender: str, vid: str, hint: str = "") -> bool:
    cg = (char_gender or "neutral").strip().lower()
    if cg not in ("male", "female"):
        return True
    vg = _infer_voice_gender(vid, hint)
    return vg == "neutral" or vg == cg


def _heuristic_match_voice(
    ch: dict,
    pool: list[str],
    used: set[str],
    hints: dict[str, str] | None = None,
    avoid_voices: set[str] | None = None,
) -> str:
    gender = (ch.get("gender") or "neutral").lower()
    age = (ch.get("age_group") or "adult").lower()
    role = (ch.get("role_tier") or "supporting").lower()
    hints = hints or {}
    avoid = avoid_voices or set()

    def _score(vid: str) -> tuple[int, int, int, int]:
        hint = hints.get(vid, "")
        combined = f"{vid} {hint}"
        v_gender = _infer_voice_gender(vid, hint)
        if gender in ("male", "female"):
            if v_gender == gender:
                gender_rank = 2
            elif v_gender == "neutral":
                gender_rank = 1
            else:
                gender_rank = 0
        else:
            gender_rank = 1

        score = 0
        if role == "narrator":
            if any(k in combined for k in ("沉稳", "稳重", "温和", "磁性", "标准_", "理性", "冷静", "讲述", "说书")):
                score += 8
            if any(k in combined for k in ("中年", "青年")):
                score += 4
            if any(k in combined for k in ("元气", "俏皮", "傲娇", "狂气", "戏谑", "稚嫩", "幼女", "童声", "邦布", "机械", "狂躁", "凶狠")):
                score -= 12
        if age == "elder" and ("老年" in combined or "老头" in combined or "老太" in combined):
            score += 4
        elif age in ("teen", "child") and ("少年" in combined or "少女" in combined or "正太" in combined):
            score += 4
        elif age in ("adult", "middle") and ("中年" in combined or "青年" in combined):
            score += 4
        return (gender_rank, 1 if vid not in used else 0, 1 if vid not in avoid else 0, score)

    best = max(pool, key=_score)
    used.add(best)
    return best


@router.post("/projects/{project_id}/auto-assign-voices")
async def auto_assign_voices(project_id: str, only_unassigned: bool = False) -> dict:
    """结合角色性别/年龄/性格与可用音色池，由 AI 一次性智能分配最贴合的音色。"""
    import csv
    import json
    from inkvoice.config import BASE_DIR, OPENAI_STANDARD_VOICES, PREBUILT_VOICES
    from inkvoice.llm.client import OpenAICompatibleClient

    proj = db.get_project(project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="项目不存在")
    chars = db.list_characters(project_id)
    if not chars:
        return {"ok": True, "updated": 0, "characters": []}

    cfg = db.get_all_settings()
    raw_custom = [v.strip() for v in (cfg.get("tts_openai_voices") or "").replace("，", ",").split(",") if v.strip()]
    provider = (cfg.get("tts_provider") or "gemini_native").strip()
    hints: dict[str, str] = {}
    pool: list[str] = []

    if provider in ("gemini_native", "gemini_relay"):
        pool = [v["id"] for v in PREBUILT_VOICES]
        for v in PREBUILT_VOICES:
            hints[v["id"]] = f"{v['gender']}, {v['style']}"
    elif provider == "drama3":
        import httpx

        base_url = (cfg.get("drama3_base_url") or "http://127.0.0.1:8879").strip().rstrip("/")
        is_local = "127.0.0.1" in base_url or "localhost" in base_url
        try:
            async with httpx.AsyncClient(timeout=6.0, trust_env=not is_local) as hc:
                resp = await hc.get(f"{base_url}/api/voices")
                if resp.status_code < 400:
                    for item in (resp.json().get("voices") or []):
                        if isinstance(item, dict) and item.get("id"):
                            vid = str(item["id"]).strip()
                            pool.append(vid)
                            if item.get("name"):
                                hints[vid] = str(item["name"]).strip()
        except Exception:
            pass
        if not pool:
            pool = list(dict.fromkeys(raw_custom))
    else:
        import httpx

        base_url = (cfg.get("tts_openai_base_url") or "").strip().rstrip("/")
        is_local = "127.0.0.1" in base_url or "localhost" in base_url
        if base_url:
            for u in ([f"{base_url}/voices"] + ([f"{base_url}/v1/voices"] if not base_url.endswith("/v1") else [])):
                try:
                    async with httpx.AsyncClient(timeout=5.0, trust_env=not is_local) as hc:
                        resp = await hc.get(u)
                        if resp.status_code < 400:
                            raw_v = resp.json().get("voices") or []
                            for item in raw_v:
                                if isinstance(item, str) and item.strip():
                                    pool.append(item.strip())
                                elif isinstance(item, dict) and item.get("id"):
                                    pool.append(str(item["id"]).strip())
                            if pool:
                                break
                except Exception:
                    pass
        if not pool:
            pool = list(dict.fromkeys(raw_custom)) if raw_custom else [v["id"] for v in OPENAI_STANDARD_VOICES]
            for v in OPENAI_STANDARD_VOICES:
                hints.setdefault(v["id"], f"{v['gender']}, {v['style']}")

    if not pool:
        raise HTTPException(status_code=400, detail="当前所选 TTS 引擎没有可用音色，请先启动对应服务或同步音色。")

    # 若存在本地 index-tts/voices/音色对照表.csv 且未覆盖 hints，补充简短特征提示
    csv_path = BASE_DIR / "index-tts" / "voices" / "音色对照表.csv"
    if csv_path.exists() and provider in ("openai_compatible", "drama3"):
        try:
            with csv_path.open("r", encoding="utf-8-sig") as f:
                for row in csv.DictReader(f):
                    fn = (row.get("文件名") or "").strip()
                    if not fn:
                        continue
                    stem = fn.rsplit(".", 1)[0]
                    src = (row.get("来源") or row.get("来源/分类标签") or "").strip()
                    role_feat = (row.get("角色/特征") or "").strip()
                    label = f"{src}/{role_feat}".strip("/")
                    hints.setdefault(stem, label)
        except Exception:
            pass

    chars_by_id = {c["id"]: c for c in chars}
    pool_set = set(pool)
    placeholder_ids = {v["id"] for v in PREBUILT_VOICES} | {v["id"] for v in OPENAI_STANDARD_VOICES}
    already_used: set[str] = set()
    if only_unassigned:
        target_chars: list[dict] = []
        for c in chars:
            cur_vid = (c.get("voice_id") or "").strip()
            is_real_custom = (
                c.get("voice_source") == "voice_design"
                and bool(cur_vid)
                and (cur_vid not in placeholder_ids or cur_vid in pool_set)
            )
            is_valid_pool = cur_vid in pool_set and _is_gender_compatible(
                c.get("gender", "neutral"), cur_vid, hints.get(cur_vid, "")
            )
            if is_real_custom or is_valid_pool:
                already_used.add(cur_vid)
            else:
                target_chars.append(c)
        if not target_chars:
            return {"ok": True, "updated": 0, "skipped": len(chars), "characters": chars}
    else:
        target_chars = chars

    assignments: dict[str, str] = {}
    if cfg.get("llm_api_key"):
        try:
            llm = OpenAICompatibleClient(
                base_url=cfg["llm_base_url"],
                api_key=cfg["llm_api_key"],
                model=cfg["llm_model"],
                concurrency=int(cfg.get("llm_concurrency", "4")),
                json_mode=cfg.get("llm_json_mode", "auto"),
            )
            char_payload = [
                {
                    "id": c["id"],
                    "name": c["canonical_name"],
                    "role_tier": c["role_tier"],
                    "gender": c["gender"],
                    "age_group": c["age_group"],
                    "personality": c.get("personality", ""),
                    "voice_desc": c.get("voice_description_zh", ""),
                }
                for c in target_chars
            ]
            voice_lines = [
                f"{vid}" + (f" ({hints[vid]})" if vid in hints else "")
                for vid in pool[:800]
            ]
            sys_prompt = (
                "你是有声书专业配音选角导演。请为每个小说角色从给定的可用音色 ID 列表中挑选最贴合的一个音色。\n"
                "要求：\n"
                "1. 严格匹配性别与年龄段；旁白（narrator）务必优先挑选语速平稳、情绪中性的沉稳朗读型声线，避免挑选元气、傲娇、狂躁或机械等极端角色音色；主角和重要配角尽量不要撞音色。\n"
                "2. 只能使用列表里存在的精确音色 ID（不要自己编造，不要带括号说明）。\n"
                '3. 仅返回 JSON 对象：{"assignments": {"角色id": "音色ID", ...}}'
            )
            user_prompt = (
                f"可用音色列表（共 {len(voice_lines)} 个）：\n"
                + "\n".join(voice_lines)
                + "\n\n需要配音的角色列表：\n"
                + json.dumps(char_payload, ensure_ascii=False)
            )
            assign_max_tokens = max(8192, int(cfg.get("llm_max_tokens", "16384") or "16384"))
            data = await llm.chat_json(sys_prompt, user_prompt, temperature=0.2, max_tokens=assign_max_tokens)
            raw_map = data.get("assignments") if isinstance(data, dict) else None
            if isinstance(raw_map, dict):
                for cid, vid in raw_map.items():
                    if isinstance(vid, str) and vid.strip() in pool_set:
                        clean_vid = vid.strip()
                        ch_obj = chars_by_id.get(str(cid))
                        if ch_obj and not _is_gender_compatible(ch_obj.get("gender", "neutral"), clean_vid, hints.get(clean_vid, "")):
                            continue
                        assignments[str(cid)] = clean_vid
        except Exception:
            pass

    used: set[str] = already_used | set(assignments.values())
    major_voices: set[str] = {
        (c.get("voice_id") or "").strip()
        for c in chars
        if c.get("role_tier") in ("narrator", "major") and (c.get("voice_id") or "").strip()
    } | {
        assignments[c["id"]]
        for c in target_chars
        if c.get("role_tier") in ("narrator", "major") and c["id"] in assignments
    }
    tier_order = {"narrator": 0, "major": 1, "supporting": 2, "minor": 3}
    ordered_targets = sorted(target_chars, key=lambda c: tier_order.get(c.get("role_tier", "supporting"), 2))

    updated = 0
    for c in ordered_targets:
        role = c.get("role_tier", "supporting")
        avoid = major_voices if role in ("supporting", "minor") else None
        vid = assignments.get(c["id"]) or _heuristic_match_voice(c, pool, used, hints, avoid_voices=avoid)
        if role in ("narrator", "major"):
            major_voices.add(vid)
        db.update_character(c["id"], voice_id=vid, voice_source="prebuilt")
        updated += 1

    return {
        "ok": True,
        "updated": updated,
        "skipped": len(chars) - len(target_chars),
        "characters": db.list_characters(project_id),
    }
