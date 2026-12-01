"""Stage A：全书剧情浏览、章节梗概提取与全书角色/音色规划。"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Awaitable, Callable

from inkvoice import db
from inkvoice.config import MINOR_ARCHETYPES, PREBUILT_VOICES
from inkvoice.llm.client import OpenAICompatibleClient, llm_kwargs_from_settings, llm_stage

logger = logging.getLogger("inkvoice.analyzer")
from inkvoice.llm.prompts import (
    PASS_A1_BATCH_SYSTEM,
    PASS_A1_SYSTEM,
    PASS_A2_SYSTEM,
    build_pass_a1_batch_user,
    build_pass_a1_user,
    build_pass_a2_user,
)

ProgressCallback = Callable[[int, int, str], Awaitable[None] | None]


def split_text_by_paragraphs(text: str, max_chars: int = 5000) -> list[str]:
    paras = [p.strip() for p in text.split("\n") if p.strip()]
    if not paras:
        return []
    chunks: list[str] = []
    buf: list[str] = []
    cur_len = 0
    for p in paras:
        if buf and cur_len + len(p) > max_chars:
            chunks.append("\n".join(buf))
            buf = [p]
            cur_len = len(p)
        else:
            buf.append(p)
            cur_len += len(p)
    if buf:
        chunks.append("\n".join(buf))
    return chunks


async def _emit(cb: ProgressCallback | None, progress: int, total: int, message: str) -> None:
    if cb is None:
        return
    res = cb(progress, total, message)
    if asyncio.iscoroutine(res):
        await res


def _merge_character_clues(all_clues: list[dict[str, Any]]) -> list[dict[str, Any]]:
    merged: dict[str, dict[str, Any]] = {}
    for item in all_clues:
        name = str(item.get("name") or "").strip()
        if not name or name in ("旁白", "叙述者", "Narrator"):
            continue
        key = name.lower()
        if key not in merged:
            merged[key] = {
                "name": name,
                "aliases": list(dict.fromkeys(str(a).strip() for a in (item.get("aliases") or []) if str(a).strip())),
                "gender": item.get("gender") or "neutral",
                "age_group": item.get("age_group") or "adult",
                "personality": str(item.get("personality") or ""),
                "vocal_clues": str(item.get("vocal_clues") or ""),
                "dialogue_count": int(item.get("dialogue_count") or 1),
            }
        else:
            cur = merged[key]
            for a in item.get("aliases") or []:
                sa = str(a).strip()
                if sa and sa != cur["name"] and sa not in cur["aliases"]:
                    cur["aliases"].append(sa)
            if cur["gender"] == "neutral" and item.get("gender") in ("male", "female"):
                cur["gender"] = item["gender"]
            if item.get("personality") and item["personality"] not in cur["personality"]:
                cur["personality"] = f"{cur['personality']}；{item['personality']}".strip("；")
            if item.get("vocal_clues") and item["vocal_clues"] not in cur["vocal_clues"]:
                cur["vocal_clues"] = f"{cur['vocal_clues']}；{item['vocal_clues']}".strip("；")
            cur["dialogue_count"] += int(item.get("dialogue_count") or 1)

    ranked = sorted(merged.values(), key=lambda x: x["dialogue_count"], reverse=True)
    return ranked[:200]


def _pack_chapters_into_batches(
    chapters: list[dict[str, Any]],
    max_batch_chars: int,
) -> list[list[dict[str, Any]]]:
    batches: list[list[dict[str, Any]]] = []
    cur_batch: list[dict[str, Any]] = []
    cur_chars = 0
    for ch in chapters:
        ch_len = len(ch.get("raw_text") or "")
        if cur_batch and (cur_chars + ch_len > max_batch_chars):
            batches.append(cur_batch)
            cur_batch = [ch]
            cur_chars = ch_len
        else:
            cur_batch.append(ch)
            cur_chars += ch_len
    if cur_batch:
        batches.append(cur_batch)
    return batches


async def analyze_project(
    project_id: str,
    *,
    force: bool = False,
    chapter_ids: list[str] | None = None,
    progress_cb: ProgressCallback | None = None,
    cancel_event: asyncio.Event | None = None,
) -> dict[str, Any]:
    project = db.get_project(project_id)
    if not project:
        raise ValueError(f"项目不存在: {project_id}")

    settings = db.get_all_settings()
    analyze_chunk_chars = max(2000, int(settings.get("llm_analyze_chunk_chars", "25000") or "25000"))
    max_tokens = max(2048, int(settings.get("llm_max_tokens", "16384") or "16384"))
    timeout_s = max(60.0, float(settings.get("llm_timeout_seconds", "300") or "300"))

    llm = OpenAICompatibleClient(**llm_kwargs_from_settings(settings, timeout=timeout_s))

    all_chapters = db.list_chapters(project_id, include_raw=True)
    if chapter_ids:
        target_set = set(chapter_ids)
        chapters = [c for c in all_chapters if c["id"] in target_set]
    else:
        chapters = all_chapters

    if not chapters:
        raise ValueError("当前项目还没有导入任何章节，请先上传 EPUB 或 TXT 文件。")

    total_steps = len(chapters) + 1
    completed = 0
    raw_clues: list[dict[str, Any]] = []

    await _emit(
        progress_cb,
        0,
        total_steps,
        f"开始浏览全书剧情（共 {len(chapters)} 章，单次喂入上限 {analyze_chunk_chars} 字）...",
    )

    pending_chapters: list[dict[str, Any]] = []
    for ch in chapters:
        if not force and ch["analysis_status"] == "done" and ch["synopsis"]:
            completed += 1
            await _emit(progress_cb, completed, total_steps, f"跳过已分析章节：{ch['title']}")
        elif not (ch.get("raw_text") or "").strip():
            db.update_chapter(ch["id"], synopsis="（空白章节）", scene_mood="平静", analysis_status="done")
            completed += 1
        else:
            pending_chapters.append(ch)

    if not pending_chapters and not force:
        existing_chars = db.list_characters(project_id)
        if existing_chars:
            await _emit(
                progress_cb,
                total_steps,
                total_steps,
                f"所选章节均已分析完成，保留现有 {len(existing_chars)} 个角色。",
            )
            return {
                "chapters_analyzed": 0,
                "characters_count": len(existing_chars),
                "skipped": True,
            }

    batches = _pack_chapters_into_batches(pending_chapters, analyze_chunk_chars)

    async def analyze_solo(ch: dict[str, Any]) -> None:
        nonlocal completed
        if cancel_event and cancel_event.is_set():
            return
        chunks = split_text_by_paragraphs(ch["raw_text"], max_chars=analyze_chunk_chars)
        synopses: list[str] = []
        moods: list[str] = []
        for idx, chunk in enumerate(chunks, start=1):
            if cancel_event and cancel_event.is_set():
                return
            data = await llm.chat_json(
                PASS_A1_SYSTEM,
                build_pass_a1_user(ch["title"], chunk, idx, len(chunks)),
                temperature=0.2,
                max_tokens=max_tokens,
            )
            if isinstance(data, dict):
                if data.get("synopsis"):
                    synopses.append(str(data["synopsis"]).strip())
                if data.get("scene_mood"):
                    moods.append(str(data["scene_mood"]).strip())
                for c in data.get("characters_seen") or []:
                    if isinstance(c, dict):
                        raw_clues.append(c)

        merged_synopsis = " ".join(synopses)[:600]
        merged_mood = " / ".join(dict.fromkeys(m for m in moods if m))[:60]
        db.update_chapter(
            ch["id"],
            synopsis=merged_synopsis,
            scene_mood=merged_mood,
            analysis_status="done",
        )
        completed += 1
        await _emit(progress_cb, completed, total_steps, f"已完成剧情分析：{ch['title']}")

    async def analyze_batch(batch: list[dict[str, Any]]) -> None:
        nonlocal completed
        if cancel_event and cancel_event.is_set():
            return
        if len(batch) == 1:
            await analyze_solo(batch[0])
            return

        with llm_stage(f"PassA1 批量分析 {batch[0]['title']}~{batch[-1]['title']}({len(batch)}章)"):
            data = await llm.chat_json(
                PASS_A1_BATCH_SYSTEM,
                build_pass_a1_batch_user(batch),
                temperature=0.2,
                max_tokens=max_tokens,
            )
        chap_entries = data.get("chapters") if isinstance(data, dict) else []
        if not isinstance(chap_entries, list):
            chap_entries = []

        by_id: dict[str, dict[str, Any]] = {}
        by_title: dict[str, dict[str, Any]] = {}
        for item in chap_entries:
            if not isinstance(item, dict):
                continue
            cid = str(item.get("chapter_id") or "").strip()
            t = str(item.get("title") or "").strip()
            if cid:
                by_id[cid] = item
            if t:
                by_title[t] = item

        if isinstance(data, dict):
            for c in data.get("characters_seen") or []:
                if isinstance(c, dict):
                    raw_clues.append(c)

        for idx, ch in enumerate(batch):
            matched = by_id.get(ch["id"]) or by_title.get(ch["title"])
            if matched is None and idx < len(chap_entries) and isinstance(chap_entries[idx], dict):
                matched = chap_entries[idx]
            synopsis = str((matched or {}).get("synopsis") or "（本批打包章节已浏览）").strip()[:600]
            mood = str((matched or {}).get("scene_mood") or "").strip()[:60]
            db.update_chapter(
                ch["id"],
                synopsis=synopsis,
                scene_mood=mood,
                analysis_status="done",
            )
            completed += 1

        names_preview = f"{batch[0]['title']} ~ {batch[-1]['title']}"
        await _emit(progress_cb, completed, total_steps, f"已完成批量剧情分析（{len(batch)} 章）：{names_preview}")

    await asyncio.gather(*(analyze_batch(b) for b in batches))

    if cancel_event and cancel_event.is_set():
        return {"cancelled": True}

    await _emit(progress_cb, len(chapters), total_steps, "正在归并全书演员表并生成 Voice Design 音色方案...")

    refreshed_chapters = db.list_chapters(project_id, include_raw=False)
    merged_clues = _merge_character_clues(raw_clues)
    logger.info("PassA2 开始归并角色与选角：原始线索=%d -> 合并=%d", len(raw_clues), len(merged_clues))
    with llm_stage(f"PassA2 全书选角《{project['title']}》"):
        cast_plan = await llm.chat_json(
            PASS_A2_SYSTEM,
            build_pass_a2_user(
                book_title=project["title"],
                narrator_pov=project.get("narrator_pov", "third_person"),
                chapter_summaries=refreshed_chapters,
                raw_clues=merged_clues,
            ),
            temperature=0.25,
            max_tokens=max_tokens,
        )

    if isinstance(cast_plan, dict):
        genre = str(cast_plan.get("genre") or project.get("genre") or "").strip()
        pov = str(cast_plan.get("narrator_pov") or project.get("narrator_pov") or "third_person").strip()
        db.update_project(project_id, genre=genre, narrator_pov=pov)
        char_entries = cast_plan.get("characters") or []
    else:
        char_entries = []

    # 保证至少有旁白
    has_narrator = any(
        isinstance(c, dict) and (c.get("role_tier") == "narrator" or c.get("canonical_name") == "旁白")
        for c in char_entries
    )
    if not has_narrator:
        char_entries.insert(
            0,
            {
                "canonical_name": "旁白",
                "aliases": [],
                "role_tier": "narrator",
                "gender": "male",
                "age_group": "adult",
                "personality": "全书叙述者，沉稳富有画面感",
                "vocal_clues": "",
                "voice_description_zh": "沉稳磁性、富有叙事张力的成年男声说书人",
                "voice_prompt": "A warm, resonant Mandarin-speaking male storyteller in his mid-30s with clear diction and natural dramatic cadence.",
                "archetype_key": "",
                "estimated_lines": 100,
            },
        )

    prebuilt_male = [v["id"] for v in PREBUILT_VOICES if v["gender"] == "male"]
    prebuilt_female = [v["id"] for v in PREBUILT_VOICES if v["gender"] == "female"]
    m_idx = 0
    f_idx = 0

    created_chars: list[dict[str, Any]] = []
    for entry in char_entries:
        if not isinstance(entry, dict):
            continue
        name = str(entry.get("canonical_name") or "").strip()
        if not name:
            continue
        tier = str(entry.get("role_tier") or "supporting").strip()
        if tier not in ("narrator", "major", "supporting", "minor"):
            tier = "supporting"
        gender = str(entry.get("gender") or "neutral").strip()
        if gender not in ("male", "female", "neutral"):
            gender = "neutral"

        archetype_key = str(entry.get("archetype_key") or "").strip()
        if tier == "minor":
            if archetype_key not in MINOR_ARCHETYPES:
                age = str(entry.get("age_group") or "adult")
                g_suffix = "female" if gender == "female" else "male"
                if age in ("child", "teen", "young_adult"):
                    archetype_key = f"minor_young_{g_suffix}"
                elif age == "elder":
                    archetype_key = f"minor_elder_{g_suffix}"
                else:
                    archetype_key = f"minor_middle_{g_suffix}"
            arch = MINOR_ARCHETYPES[archetype_key]
            voice_source = "archetype"
            default_voice_id = arch["fallback_voice"]
            voice_prompt = entry.get("voice_prompt") or arch["voice_prompt"]
            voice_desc_zh = entry.get("voice_description_zh") or arch["voice_description_zh"]
        else:
            voice_source = "voice_design"
            # 预设一个合理的预置兜底音色，等用户点击或批量 Voice Design 后自动替换为 voice_...
            if gender == "female":
                default_voice_id = prebuilt_female[f_idx % len(prebuilt_female)]
                f_idx += 1
            else:
                default_voice_id = prebuilt_male[m_idx % len(prebuilt_male)]
                m_idx += 1
            voice_prompt = str(entry.get("voice_prompt") or "").strip()
            voice_desc_zh = str(entry.get("voice_description_zh") or "").strip()

        saved = db.upsert_character(
            project_id=project_id,
            canonical_name=name,
            aliases=[str(a).strip() for a in (entry.get("aliases") or []) if str(a).strip()],
            role_tier=tier,
            gender=gender,
            age_group=str(entry.get("age_group") or "adult"),
            personality=str(entry.get("personality") or ""),
            vocal_clues=str(entry.get("vocal_clues") or ""),
            voice_prompt=voice_prompt,
            voice_description_zh=voice_desc_zh,
            voice_source=voice_source,
            voice_id=default_voice_id,
            line_count=int(entry.get("estimated_lines") or 0),
        )
        created_chars.append(saved)

    await _emit(progress_cb, total_steps, total_steps, f"全书分析完成：已识别 {len(created_chars)} 个角色")
    return {"chapters_analyzed": len(chapters), "characters_count": len(created_chars)}
