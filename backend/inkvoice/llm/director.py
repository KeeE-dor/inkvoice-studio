"""Stage B：剧情感知的逐句剧本导演、标签白名单清洗与原文覆盖率质检。"""

from __future__ import annotations

import asyncio
import logging
import re
from typing import Any, Awaitable, Callable

from inkvoice import db
from inkvoice.config import ALLOWED_INLINE_TAGS
from inkvoice.llm.analyzer import split_text_by_paragraphs
from inkvoice.llm.client import OpenAICompatibleClient, llm_kwargs_from_settings, llm_stage

logger = logging.getLogger("inkvoice.director")
from inkvoice.llm.prompts import (
    PASS_B1_SYSTEM,
    PASS_B2_SYSTEM,
    build_pass_b1_user,
    build_pass_b2_user,
)

ProgressCallback = Callable[[int, int, str], Awaitable[None] | None]

INLINE_TAG_RE = re.compile(r"<([^<>]{1,40})>")
STRIP_PUNCT_RE = re.compile(r"[\s，。！？；：“”‘’「」『』、…—\-\(\)（）《》【】\[\]\.,!?;:'\"~·]+")
SPEECH_CHAR_RE = re.compile(r"[\u4e00-\u9fff\u3040-\u30ffA-Za-z0-9]")
DECORATIVE_SYMBOL_RE = re.compile(r"[★☆◆◇■□●○※✦✧♡♥✿❀♪♫]+")
PURE_DIVIDER_RE = re.compile(r"^[\s★☆◆◇■□●○※✦✧♡♥✿❀\-_=*~·\.。!！?？…—/\\|A-Za-z0-9]{1,12}$")

_PRIMARY_BRACKET_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("「…」", re.compile(r"「[^「」\n]{1,400}」")),
    ("『…』", re.compile(r"『[^『』\n]{1,400}』")),
    ("“…”", re.compile(r"“[^“”\n]{1,400}”")),
    ("‘…’", re.compile(r"‘[^‘’\n]{1,400}’")),
    ('"…"', re.compile(r'"[^"\n]{1,400}"')),
]

_SECONDARY_BRACKET_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("（…）", re.compile(r"（[^（）\n]{1,200}）")),
    ("(…)", re.compile(r"\([^\(\)\n]{1,200}\)")),
    ("【…】", re.compile(r"【[^【】\n]{1,200}】")),
    ("〈…〉", re.compile(r"〈[^〈〉\n]{1,200}〉")),
    ("〔…〕", re.compile(r"〔[^〔〕\n]{1,200}〕")),
    ("［…］", re.compile(r"［[^［］\n]{1,200}］")),
]


def detect_dialogue_brackets(text: str) -> str:
    """自动探测章节/小说使用的多种对话引号与括号样式，帮助 LLM 区分旁白与角色对话。"""
    if not text:
        return "（未能识别括号特征，请结合上下文严谨区分旁白与对话）"
    primary_hits = [(lbl, len(pat.findall(text))) for lbl, pat in _PRIMARY_BRACKET_PATTERNS]
    primary_hits = [(lbl, cnt) for lbl, cnt in primary_hits if cnt >= 1]
    secondary_hits = [(lbl, len(pat.findall(text))) for lbl, pat in _SECONDARY_BRACKET_PATTERNS]
    secondary_hits = [(lbl, cnt) for lbl, cnt in secondary_hits if cnt >= 1]

    primary_total = sum(cnt for _, cnt in primary_hits)
    all_hits = sorted([*primary_hits, *secondary_hits], key=lambda x: -x[1])

    if primary_total >= 2:
        primary_hits.sort(key=lambda x: -x[1])
        primary_str = "、".join(f"{lbl}（{cnt}处）" for lbl, cnt in primary_hits)
        extra_str = (
            f"；同时还检测到 {'、'.join(f'{lbl}({cnt}处)' for lbl, cnt in sorted(secondary_hits, key=lambda x: -x[1]))}"
            if secondary_hits
            else ""
        )
        multi_note = (
            "同一章内可能同时混用多种括号标注不同场景的对话（例如普通口语、电话/传音、心声、广播/系统音）；"
            if len(all_hits) > 1
            else ""
        )
        return (
            f"本章检测到多种成对引号/括号：{primary_str}{extra_str}。\n"
            "【强约束】\n"
            f"1. {multi_note}凡是不在任何上述成对括号/引号内的句子（哪怕包含第一人称“我”的心理活动、行为动作或描写，例如“我打算把作业写好”“于是我便咻砰！地拉上纸门”），极大概率都是「旁白」，必须标为「旁白」！\n"
            "2. 在任意括号内的内容也并非 100% 都是开口对话（如拟声词、外号、特指名称、旁白中夹带的引用语或补充注释仍归「旁白」），请结合语境二次分辨。"
        )
    if all_hits:
        all_str = "、".join(f"{lbl}（{cnt}处）" for lbl, cnt in all_hits)
        return (
            f"本章对话引号极少或仅见以下括号：{all_str}（同一章可能混用多种括号表达特殊对话或心声）。"
            "请结合语境严谨判定：仅在确认角色明确开口或发声时标为角色，其余不在括号内或非对话的动作/心里话一律归为「旁白」。"
        )
    return "本章未检测到成对对话引号或括号，默认大概率为纯叙述或说明文字；除非确认为口头对话，否则均归为「旁白」。"


def is_non_speech_divider(text: str) -> bool:
    """判断是否为纯装饰分隔符（如 ★O★、***、---、……），避免送入 TTS 幻读。"""
    cleaned = INLINE_TAG_RE.sub("", text or "").strip()
    if not cleaned:
        return True
    if DECORATIVE_SYMBOL_RE.search(cleaned) and PURE_DIVIDER_RE.match(cleaned):
        return True
    stripped_core = re.sub(r"[\s★☆◆◇■□●○※✦✧♡♥✿❀\-_=*~·\.。!！?？…—/\\|，、；：“”‘’「」『』（）\(\)\[\]【】]+", "", cleaned)
    return not bool(SPEECH_CHAR_RE.search(stripped_core))


def sanitize_tts_text(text: str) -> str:
    """只保留 Gemini 3.8 TTS 官方白名单内的行内英文标签，清除幻觉音效标签。"""
    if not text:
        return ""

    def _replace(match: re.Match[str]) -> str:
        inner = match.group(1).strip().lower()
        if inner in ALLOWED_INLINE_TAGS:
            return f"<{inner}>"
        return ""

    cleaned = INLINE_TAG_RE.sub(_replace, text)
    return re.sub(r"\s{2,}", " ", cleaned).strip()


_VAGUE_STYLES = {
    "daily routine",
    "ordinary tone",
    "normal",
    "normal tone",
    "plain",
    "plain tone",
    "neutral",
    "neutral tone",
    "calm tone",
    "regular tone",
    "default",
}


def sanitize_style(style: str) -> str:
    """确保 style 简短有效，清除无意义的空泛抽象词，避免长段文字导致音色漂移。"""
    if not style:
        return ""
    s = " ".join(style.strip().split())
    if s.lower().strip(" .,;:-") in _VAGUE_STYLES:
        return ""
    if len(s) > 80:
        s = s[:80].rsplit(" ", 1)[0]
    return s


def check_verbatim_coverage(raw_chunk: str, lines: list[dict[str, Any]]) -> float:
    """核对生成剧本的 source_text 对原文有效汉字/字母的覆盖率，防止 LLM 吞句漏段。"""
    raw_core = STRIP_PUNCT_RE.sub("", raw_chunk)
    if not raw_core:
        return 1.0
    combined_core = STRIP_PUNCT_RE.sub("", "".join(str(ln.get("source_text") or "") for ln in lines))
    if not combined_core:
        return 0.0
    # 以较短者为基准计算字符覆盖比，避免简单长度虚高
    return min(1.0, len(combined_core) / len(raw_core))


async def _emit(cb: ProgressCallback | None, progress: int, total: int, message: str) -> None:
    if cb is None:
        return
    res = cb(progress, total, message)
    if asyncio.iscoroutine(res):
        await res


def _build_speaker_resolver(characters: list[dict[str, Any]]) -> tuple[dict[str, dict[str, Any]], dict[str, Any] | None]:
    lookup: dict[str, dict[str, Any]] = {}
    narrator: dict[str, Any] | None = None
    for ch in characters:
        if ch["role_tier"] == "narrator" or ch["canonical_name"] == "旁白":
            narrator = ch
        lookup[ch["canonical_name"].strip().lower()] = ch
        for alias in ch.get("aliases") or []:
            k = str(alias).strip().lower()
            if k and k not in lookup:
                lookup[k] = ch
    return lookup, narrator


def _resolve_speaker(
    raw_speaker: str,
    lookup: dict[str, dict[str, Any]],
    narrator: dict[str, Any] | None,
) -> tuple[str, str | None]:
    key = (raw_speaker or "旁白").strip()
    matched = lookup.get(key.lower())
    if matched:
        return matched["canonical_name"], matched["id"]
    if narrator and key in ("旁白", "叙述", "叙述者", "Narrator", ""):
        return narrator["canonical_name"], narrator["id"]
    # 未命中任何已知角色时回落到旁白音色，但保留说话人名字以便用户后续在 UI 指定
    if narrator:
        return key, narrator["id"]
    return key, None


def merge_consecutive_speaker_lines(
    lines: list[dict[str, Any]],
    *,
    max_chars: int = 400,
) -> list[dict[str, Any]]:
    """自动合并连续同一说话人且语气一致的相邻台词，大幅减少 TTS 请求次数。"""
    if not lines:
        return []

    merged: list[dict[str, Any]] = []
    for item in lines:
        nxt = dict(item)
        if not merged:
            merged.append(nxt)
            continue

        cur = merged[-1]
        same_speaker = (
            cur.get("character_id") == nxt.get("character_id")
            and cur.get("speaker_name") == nxt.get("speaker_name")
        )
        is_narrator = (cur.get("speaker_name") or "").strip() == "旁白"
        same_thought = bool(cur.get("is_thought")) == bool(nxt.get("is_thought"))
        cur_int = int(cur.get("emotion_intensity") or 0)
        nxt_int = int(nxt.get("emotion_intensity") or 0)
        same_intensity = (cur_int == nxt_int) and cur_int < 2
        same_style = is_narrator or ((cur.get("style") or "") == (nxt.get("style") or ""))
        combined_len = len(cur.get("tts_text") or "") + len(nxt.get("tts_text") or "") + 1

        if same_speaker and same_thought and same_intensity and same_style and combined_len <= max_chars:
            sep = " <short pause> " if int(cur.get("pause_after_ms") or 300) >= 480 else " "
            cur["source_text"] = f"{cur.get('source_text', '')}{nxt.get('source_text', '')}"
            cur["tts_text"] = f"{cur.get('tts_text', '')}{sep}{nxt.get('tts_text', '')}".strip()
            cur["pause_after_ms"] = int(nxt.get("pause_after_ms") or 300)
            if is_narrator:
                cur["style"] = ""
            if not cur.get("emotion_zh") and nxt.get("emotion_zh"):
                cur["emotion_zh"] = nxt["emotion_zh"]
            if nxt.get("qc_warning") and not cur.get("qc_warning"):
                cur["qc_warning"] = nxt["qc_warning"]
        else:
            merged.append(nxt)

    return merged


def _prepare_chapter_lines(
    chapter: dict[str, Any],
    raw_lines: list[dict[str, Any]],
    narrator_char: dict[str, Any] | None,
    *,
    include_title: bool = True,
) -> list[dict[str, Any]]:
    merged = merge_consecutive_speaker_lines(raw_lines, max_chars=400)
    title_clean = (chapter.get("title") or "").strip()
    if (
        include_title
        and merged
        and title_clean
        and title_clean not in (merged[0].get("source_text") or "")[: len(title_clean) + 6]
    ):
        merged.insert(
            0,
            {
                "speaker_name": "旁白",
                "character_id": narrator_char["id"] if narrator_char else None,
                "source_text": title_clean,
                "tts_text": title_clean,
                "emotion_zh": "章节标题",
                "style": "",
                "emotion_intensity": 0,
                "is_thought": 0,
                "pause_after_ms": 950,
                "qc_warning": "",
            },
        )
    return merged


async def direct_chapters(
    project_id: str,
    *,
    chapter_ids: list[str] | None = None,
    force: bool = False,
    enable_review: bool = True,
    progress_cb: ProgressCallback | None = None,
    cancel_event: asyncio.Event | None = None,
    on_chapter_done: Callable[[str], Awaitable[None] | None] | None = None,
    on_chunk_done: Callable[[str], Awaitable[None] | None] | None = None,
) -> dict[str, Any]:
    project = db.get_project(project_id)
    if not project:
        raise ValueError(f"项目不存在: {project_id}")

    settings = db.get_all_settings()
    direct_chunk_chars = max(1000, int(settings.get("llm_direct_chunk_chars", "5000") or "5000"))
    max_tokens = max(2048, int(settings.get("llm_max_tokens", "16384") or "16384"))
    timeout_s = max(60.0, float(settings.get("llm_timeout_seconds", "300") or "300"))
    llm = OpenAICompatibleClient(**llm_kwargs_from_settings(settings, timeout=timeout_s))

    characters = db.list_characters(project_id)
    if not characters:
        narrator = db.upsert_character(
            project_id=project_id,
            canonical_name="旁白",
            role_tier="narrator",
            gender="male",
            voice_description_zh="沉稳男声说书人",
            voice_prompt="A warm, resonant Mandarin-speaking male storyteller in his mid-30s.",
            voice_source="voice_design",
            voice_id="Charon",
        )
        characters = [narrator]

    lookup, narrator_char = _build_speaker_resolver(characters)
    cast_names = [c["canonical_name"] for c in characters if c["canonical_name"] != "旁白"]

    all_chapters = db.list_chapters(project_id, include_raw=True)
    if chapter_ids:
        id_set = set(chapter_ids)
        chapters = [c for c in all_chapters if c["id"] in id_set]
    else:
        chapters = all_chapters

    if not chapters:
        raise ValueError("未找到待编排的章节。")

    total = len(chapters)
    done_cnt = 0
    total_lines_created = 0
    prev_chapter_by_id: dict[str, dict[str, Any]] = {}
    next_chapter_by_id: dict[str, dict[str, Any]] = {}
    for pos, item in enumerate(all_chapters):
        if pos > 0:
            prev_chapter_by_id[item["id"]] = all_chapters[pos - 1]
        if pos + 1 < len(all_chapters):
            next_chapter_by_id[item["id"]] = all_chapters[pos + 1]

    for ch in chapters:
        if cancel_event and cancel_event.is_set():
            return {"cancelled": True, "chapters_directed": done_cnt}

        if not force and ch["script_status"] == "done" and ch.get("line_count", 0) > 0:
            done_cnt += 1
            if on_chapter_done is not None:
                res = on_chapter_done(ch["id"])
                if asyncio.iscoroutine(res):
                    await res
            await _emit(progress_cb, done_cnt, total, f"跳过已编排章节：{ch['title']}")
            continue

        await _emit(progress_cb, done_cnt, total, f"正在导演编排：{ch['title']}...")
        chunks = split_text_by_paragraphs(ch["raw_text"], max_chars=direct_chunk_chars)
        bracket_hint = detect_dialogue_brackets(ch["raw_text"] or "")
        streaming_chunks = (not enable_review) and (on_chunk_done is not None)
        if streaming_chunks:
            db.replace_chapter_lines(ch["id"], project_id, [])
        logger.info("开始编排 [章 %d/%d] 《%s》 原文=%d字 共%d个片段%s", done_cnt + 1, total, ch["title"], len(ch["raw_text"] or ""), len(chunks), " (无审校·片段直推合成)" if streaming_chunks else "")
        chapter_lines: list[dict[str, Any]] = []

        for idx, chunk in enumerate(chunks, start=1):
            if cancel_event and cancel_event.is_set():
                return {"cancelled": True, "chapters_directed": done_cnt}

            prev_preview = ""
            if not chapter_lines:
                prev_ch = prev_chapter_by_id.get(ch["id"])
                if prev_ch:
                    prev_ch_lines = db.list_chapter_lines(prev_ch["id"])
                    if prev_ch_lines:
                        tail_lines = "\n".join(
                            f"[{ln['speaker_name']}]({ln.get('emotion_zh', '')}): {ln['source_text']}"
                            for ln in prev_ch_lines[-10:]
                        )
                        prev_preview = f"（本章起始；以下为上一章《{prev_ch['title']}》末尾剧本仅供参考）\n{tail_lines}"
                    else:
                        prev_raw = (prev_ch.get("raw_text") or "").strip()[-400:]
                        if prev_raw:
                            prev_preview = f"（本章起始；以下为上一章《{prev_ch['title']}》结尾原文仅供参考）\n{prev_raw}"

            if idx < len(chunks):
                next_preview = chunks[idx][:400].strip()
            else:
                next_ch = next_chapter_by_id.get(ch["id"])
                next_ch_raw = (next_ch.get("raw_text") or "").strip()[:300] if next_ch else ""
                if next_ch and next_ch_raw:
                    next_preview = f"（本章已至结尾；以下为下一章《{next_ch['title']}》开头仅供参考）\n{next_ch_raw}"
                else:
                    next_preview = ""

            stage_tag = f"PassB1 章{done_cnt + 1}/{total}《{ch['title']}》片段{idx}/{len(chunks)}"
            with llm_stage(stage_tag):
                raw_resp = await llm.chat_json(
                    PASS_B1_SYSTEM,
                    build_pass_b1_user(
                        chapter_title=ch["title"],
                        synopsis=ch.get("synopsis", ""),
                        scene_mood=ch.get("scene_mood", ""),
                        cast_list=characters,
                        prev_lines=chapter_lines[-15:],
                        chunk_text=chunk,
                        bracket_hint=bracket_hint,
                        prev_preview=prev_preview,
                        next_preview=next_preview,
                    ),
                    temperature=0.2,
                    max_tokens=max_tokens,
                )
            chunk_lines = raw_resp.get("lines") if isinstance(raw_resp, dict) else (raw_resp if isinstance(raw_resp, list) else [])
            if not isinstance(chunk_lines, list):
                chunk_lines = []

            coverage = check_verbatim_coverage(chunk, chunk_lines)
            logger.info("[%s] 初排=%d句 原文覆盖率=%d%%", stage_tag, len(chunk_lines), int(coverage * 100))
            if coverage < 0.85:
                logger.warning("[%s] 覆盖率 %d%% < 85%%，触发低温补充重排", stage_tag, int(coverage * 100))
                # 覆盖率不足时触发一次补充重排，要求严格不遗漏任何原文
                retry_prompt = (
                    build_pass_b1_user(
                        chapter_title=ch["title"],
                        synopsis=ch.get("synopsis", ""),
                        scene_mood=ch.get("scene_mood", ""),
                        cast_list=characters,
                        prev_lines=chapter_lines[-15:],
                        chunk_text=chunk,
                        bracket_hint=bracket_hint,
                        prev_preview=prev_preview,
                        next_preview=next_preview,
                    )
                    + f"\n\n【警告】上次输出仅覆盖了约 {int(coverage*100)}% 原文，请务必逐句覆盖全部正文，不可省略或概括！"
                )
                with llm_stage(f"{stage_tag}·覆盖率重试"):
                    retry_resp = await llm.chat_json(PASS_B1_SYSTEM, retry_prompt, temperature=0.1, max_tokens=max_tokens)
                retry_lines = (
                    retry_resp.get("lines")
                    if isinstance(retry_resp, dict)
                    else (retry_resp if isinstance(retry_resp, list) else [])
                )
                if isinstance(retry_lines, list) and check_verbatim_coverage(chunk, retry_lines) > coverage:
                    chunk_lines = retry_lines
                    coverage = check_verbatim_coverage(chunk, chunk_lines)
                    logger.info("[%s] 重排后=%d句 覆盖率提升至 %d%%", stage_tag, len(chunk_lines), int(coverage * 100))

            if enable_review and chunk_lines:
                try:
                    with llm_stage(f"PassB2 章{done_cnt + 1}/{total}《{ch['title']}》片段{idx}/{len(chunks)}审校"):
                        reviewed = await llm.chat_json(
                            PASS_B2_SYSTEM,
                            build_pass_b2_user(cast_names, chunk_lines),
                            temperature=0.1,
                            max_tokens=max_tokens,
                        )
                    rev_lines = (
                        reviewed.get("lines")
                        if isinstance(reviewed, dict)
                        else (reviewed if isinstance(reviewed, list) else None)
                    )
                    if isinstance(rev_lines, list) and rev_lines and check_verbatim_coverage(chunk, rev_lines) >= coverage * 0.9:
                        chunk_lines = rev_lines
                        logger.info("[PassB2 章%d/%d 片段%d/%d] 审校采用=%d句", done_cnt + 1, total, idx, len(chunks), len(chunk_lines))
                except Exception as exc:
                    # 审校失败不影响主剧本落盘
                    logger.warning("[PassB2 章%d/%d 片段%d/%d] 审校跳过: %s", done_cnt + 1, total, idx, len(chunks), str(exc)[:120])

            warn_msg = ""
            if coverage < 0.85:
                warn_msg = f"片段{idx}原文覆盖率偏低({int(coverage*100)}%)，建议核对是否漏句"

            chunk_parsed: list[dict[str, Any]] = []
            for li_idx, item in enumerate(chunk_lines):
                if not isinstance(item, dict):
                    continue
                src_txt = str(item.get("source_text") or item.get("tts_text") or "").strip()
                tts_txt = sanitize_tts_text(str(item.get("tts_text") or src_txt))
                if not tts_txt:
                    continue
                if is_non_speech_divider(tts_txt):
                    if chunk_parsed:
                        chunk_parsed[-1]["pause_after_ms"] = max(int(chunk_parsed[-1]["pause_after_ms"]), 1000)
                    elif chapter_lines:
                        chapter_lines[-1]["pause_after_ms"] = max(int(chapter_lines[-1]["pause_after_ms"]), 1000)
                    continue
                spk_name, char_id = _resolve_speaker(str(item.get("speaker") or "旁白"), lookup, narrator_char)
                pause_ms = int(item.get("pause_after_ms") or 320)
                pause_ms = max(80, min(1500, pause_ms))
                try:
                    raw_int = int(item.get("emotion_intensity") or 0)
                except (TypeError, ValueError):
                    raw_int = 0
                emotion_intensity = max(0, min(2, raw_int))
                style_val = sanitize_style(str(item.get("style") or ""))
                if spk_name == "旁白" and emotion_intensity > 1:
                    # 旁白允许 0（平稳说书）和 1（适度画面感与起伏），仅限制不到 2（不嘶吼）
                    emotion_intensity = 1
                parsed_line = {
                    "speaker_name": spk_name,
                    "character_id": char_id,
                    "source_text": src_txt,
                    "tts_text": tts_txt,
                    "emotion_zh": str(item.get("emotion_zh") or "").strip()[:40],
                    "style": style_val,
                    "emotion_intensity": emotion_intensity,
                    "is_thought": 0,
                    "pause_after_ms": pause_ms,
                    "qc_warning": warn_msg if li_idx == 0 and warn_msg else "",
                }
                chunk_parsed.append(parsed_line)
                chapter_lines.append(parsed_line)

            if streaming_chunks:
                chunk_prepared = _prepare_chapter_lines(
                    ch, chunk_parsed, narrator_char, include_title=(idx == 1)
                )
                appended = db.append_chapter_lines(ch["id"], project_id, chunk_prepared)
                total_saved_so_far = len(db.list_chapter_lines(ch["id"]))
                logger.info("[%s] 已追加 %d 句并立即推送语音合成（本章累计 %d 句）", stage_tag, len(appended), total_saved_so_far)
                if appended and on_chunk_done is not None:
                    res = on_chunk_done(ch["id"])
                    if asyncio.iscoroutine(res):
                        await res
                await _emit(
                    progress_cb,
                    done_cnt,
                    total,
                    f"正在导演编排：{ch['title']}（片段 {idx}/{len(chunks)}，已直推合成 {total_saved_so_far} 句）",
                )
            else:
                # 每个片段编排完立即落盘缓存，网页端可实时刷出已生成的台词，中途中断也能保留进度
                partial_lines = _prepare_chapter_lines(ch, chapter_lines, narrator_char)
                db.replace_chapter_lines(ch["id"], project_id, partial_lines)
                await _emit(
                    progress_cb,
                    done_cnt,
                    total,
                    f"正在导演编排：{ch['title']}（片段 {idx}/{len(chunks)}，已入库 {len(partial_lines)} 句）",
                )

        if streaming_chunks:
            saved_lines = db.list_chapter_lines(ch["id"])
            db.update_chapter(ch["id"], script_status="done")
        else:
            final_lines = _prepare_chapter_lines(ch, chapter_lines, narrator_char)
            saved_lines = db.replace_chapter_lines(ch["id"], project_id, final_lines)
            db.update_chapter(ch["id"], script_status="done", synth_status="pending")
        total_lines_created += len(saved_lines)
        done_cnt += 1
        i0 = sum(1 for ln in saved_lines if int(ln.get("emotion_intensity") or 0) == 0)
        i1 = sum(1 for ln in saved_lines if int(ln.get("emotion_intensity") or 0) == 1)
        i2 = sum(1 for ln in saved_lines if int(ln.get("emotion_intensity") or 0) == 2)
        logger.info("完成编排 [章 %d/%d] 《%s》 共%d句 (强度分布 0:%d / 1:%d / 2:%d)", done_cnt, total, ch["title"], len(saved_lines), i0, i1, i2)
        if on_chapter_done is not None:
            res = on_chapter_done(ch["id"])
            if asyncio.iscoroutine(res):
                await res
        await _emit(progress_cb, done_cnt, total, f"已完成剧本编排：{ch['title']}（{len(saved_lines)} 句）")

    return {"chapters_directed": done_cnt, "total_lines": total_lines_created}
