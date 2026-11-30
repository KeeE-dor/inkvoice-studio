"""Stage B 逐句剧本导演、单句精修/拆分/合并与单句重录路由。"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from inkvoice import db
from inkvoice.jobs import job_manager
from inkvoice.llm.director import (
    direct_chapters,
    merge_consecutive_speaker_lines,
    sanitize_style,
    sanitize_tts_text,
)
from inkvoice.models import (
    DirectRequest,
    MergeLinesRequest,
    ScriptLineCreate,
    ScriptLineUpdate,
    SplitLineRequest,
)
from inkvoice.tts.synthesizer import synthesize_single_line

router = APIRouter(prefix="/api", tags=["script"])


@router.post("/projects/{project_id}/direct")
async def start_direct(project_id: str, body: DirectRequest | None = None) -> dict:
    if not db.get_project(project_id):
        raise HTTPException(status_code=404, detail="项目不存在")
    req = body or DirectRequest()
    job = job_manager.start_job(
        project_id,
        "direct",
        lambda cb, cancel: direct_chapters(
            project_id,
            chapter_ids=req.chapter_ids,
            force=req.force,
            enable_review=req.enable_review,
            progress_cb=cb,
            cancel_event=cancel,
        ),
        message="正在准备逐句剧本导演...",
    )
    return {"job": job}


@router.get("/chapters/{chapter_id}/lines")
def list_lines(chapter_id: str) -> dict:
    ch = db.get_chapter(chapter_id)
    if not ch:
        raise HTTPException(status_code=404, detail="章节不存在")
    return {"chapter": ch, "lines": db.list_chapter_lines(chapter_id)}


@router.post("/chapters/{chapter_id}/lines")
def create_line(chapter_id: str, body: ScriptLineCreate) -> dict:
    ch = db.get_chapter(chapter_id)
    if not ch:
        raise HTTPException(status_code=404, detail="章节不存在")
    line = db.insert_script_line_after(
        body.after_line_id,
        chapter_id,
        ch["project_id"],
        {
            "speaker_name": body.speaker_name,
            "character_id": body.character_id,
            "source_text": body.source_text,
            "tts_text": sanitize_tts_text(body.tts_text or body.source_text),
            "emotion_zh": body.emotion_zh,
            "style": sanitize_style(body.style),
            "emotion_intensity": body.emotion_intensity,
            "is_thought": 1 if body.is_thought else 0,
            "pause_after_ms": body.pause_after_ms,
        },
    )
    return {"line": line}


@router.put("/lines/{line_id}")
def update_line(line_id: str, body: ScriptLineUpdate) -> dict:
    existing = db.get_script_line(line_id)
    if not existing:
        raise HTTPException(status_code=404, detail="台词不存在")

    updates = body.model_dump(exclude_none=True)
    if "tts_text" in updates:
        updates["tts_text"] = sanitize_tts_text(updates["tts_text"])
    if "style" in updates:
        updates["style"] = sanitize_style(updates["style"])
    if "is_thought" in updates:
        updates["is_thought"] = 1 if updates["is_thought"] else 0

    # 如果改变了说话人、台词、表演读法或情绪强度，标记需重录（切换心理独白音效为无损后处理，无需重录）
    needs_resynth = any(
        k in updates for k in ("character_id", "speaker_name", "tts_text", "style", "emotion_intensity")
    )
    if needs_resynth and (existing.get("synth_status") == "done" or existing.get("audio_path")):
        if existing.get("audio_path"):
            db.invalidate_shared_audio_group(existing["chapter_id"], existing["audio_path"])
        updates["audio_path"] = ""
        updates["duration_ms"] = 0
        updates["synth_status"] = "pending"
        updates["qc_warning"] = ""

    updated = db.update_script_line(line_id, **updates)
    db.refresh_chapter_synth_status(existing["chapter_id"])
    return {"line": updated}


@router.delete("/lines/{line_id}")
def delete_line(line_id: str) -> dict:
    existing = db.get_script_line(line_id)
    if not existing:
        raise HTTPException(status_code=404, detail="台词不存在")
    ok = db.delete_script_line(line_id)
    if not ok:
        raise HTTPException(status_code=404, detail="台词不存在")
    db.refresh_chapter_synth_status(existing["chapter_id"])
    return {"ok": True}


@router.post("/lines/{line_id}/split")
def split_line(line_id: str, body: SplitLineRequest) -> dict:
    existing = db.get_script_line(line_id)
    if not existing:
        raise HTTPException(status_code=404, detail="台词不存在")
    txt = existing["tts_text"]
    idx = body.split_index
    if idx <= 0 or idx >= len(txt):
        raise HTTPException(status_code=400, detail="拆分位置越界")

    left_txt = txt[:idx].strip()
    right_txt = txt[idx:].strip()
    if not left_txt or not right_txt:
        raise HTTPException(status_code=400, detail="拆分后两侧文本均不能为空")

    if existing.get("audio_path"):
        db.invalidate_shared_audio_group(existing["chapter_id"], existing["audio_path"])
    first = db.update_script_line(
        line_id,
        source_text=left_txt,
        tts_text=left_txt,
        audio_path="",
        duration_ms=0,
        synth_status="pending",
        qc_warning="",
    )
    second = db.insert_script_line_after(
        line_id,
        existing["chapter_id"],
        existing["project_id"],
        {
            "speaker_name": existing["speaker_name"],
            "character_id": existing.get("character_id"),
            "source_text": right_txt,
            "tts_text": right_txt,
            "emotion_zh": existing.get("emotion_zh", ""),
            "style": existing.get("style", ""),
            "pause_after_ms": existing.get("pause_after_ms", 300),
        },
    )
    db.refresh_chapter_synth_status(existing["chapter_id"])
    return {"lines": [first, second]}


@router.post("/lines/merge")
def merge_lines(body: MergeLinesRequest) -> dict:
    items = [db.get_script_line(lid) for lid in body.line_ids]
    if any(x is None for x in items):
        raise HTTPException(status_code=404, detail="部分待合并台词不存在")
    valid = [x for x in items if x is not None]
    valid.sort(key=lambda x: x["line_index"])
    chapter_id = valid[0]["chapter_id"]
    if any(x["chapter_id"] != chapter_id for x in valid):
        raise HTTPException(status_code=400, detail="只能合并同一章节内的台词")

    merged_src = "".join(x["source_text"] for x in valid)
    merged_tts = " ".join(x["tts_text"] for x in valid if x["tts_text"]).strip()
    for x in valid:
        if x.get("audio_path"):
            db.invalidate_shared_audio_group(chapter_id, x["audio_path"])
    first = valid[0]
    updated = db.update_script_line(
        first["id"],
        source_text=merged_src,
        tts_text=merged_tts,
        audio_path="",
        duration_ms=0,
        synth_status="pending",
        qc_warning="",
    )
    for rest in valid[1:]:
        db.delete_script_line(rest["id"])
    db.refresh_chapter_synth_status(chapter_id)
    return {"line": updated}


class BatchDeleteLinesRequest(BaseModel):
    line_ids: list[str] = Field(..., min_length=1)


@router.post("/lines/batch-delete")
def batch_delete_lines(body: BatchDeleteLinesRequest) -> dict:
    affected_chapters: set[str] = set()
    deleted = 0
    for lid in body.line_ids:
        existing = db.get_script_line(lid)
        if not existing:
            continue
        affected_chapters.add(existing["chapter_id"])
        if db.delete_script_line(lid):
            deleted += 1
    for cid in affected_chapters:
        db.refresh_chapter_synth_status(cid)
    return {"ok": True, "deleted": deleted}


@router.post("/chapters/{chapter_id}/merge-consecutive")
def merge_chapter_consecutive(chapter_id: str, max_chars: int = 400) -> dict:
    ch = db.get_chapter(chapter_id)
    if not ch:
        raise HTTPException(status_code=404, detail="章节不存在")
    existing = db.list_chapter_lines(chapter_id)
    if not existing:
        return {"before": 0, "after": 0, "lines": []}
    merged = merge_consecutive_speaker_lines(existing, max_chars=max(100, min(1000, max_chars)))
    saved = db.replace_chapter_lines(chapter_id, ch["project_id"], merged)
    db.refresh_chapter_synth_status(chapter_id)
    return {"before": len(existing), "after": len(saved), "lines": saved}


@router.post("/lines/{line_id}/synthesize")
async def synth_one_line(line_id: str) -> dict:
    try:
        updated = await synthesize_single_line(line_id)
        return {"line": updated}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
