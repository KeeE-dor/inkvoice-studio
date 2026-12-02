"""Stage C 批量语音合成、音频流试听与有声书导出路由。"""

from __future__ import annotations

import asyncio
import logging
import os
import subprocess
import sys
from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field

from inkvoice import db
from inkvoice.audio.exporter import export_project, list_exported_files
from inkvoice.audio.processor import apply_inner_thought_sfx_wav
from inkvoice.config import BASE_DIR
from inkvoice.jobs import job_manager
from inkvoice.llm.analyzer import analyze_project
from inkvoice.llm.director import direct_chapters
from inkvoice.models import ExportRequest, SynthesizeRequest
from inkvoice.tts.synthesizer import synthesize_project_chapters

logger = logging.getLogger("inkvoice.audio")
router = APIRouter(prefix="/api", tags=["audio"])


class ClearAudioRequest(BaseModel):
    chapter_ids: list[str] = Field(default_factory=list)


@router.post("/projects/{project_id}/audio/clear")
def clear_chapters_audio_endpoint(project_id: str, body: ClearAudioRequest) -> dict:
    if not db.get_project(project_id):
        raise HTTPException(status_code=404, detail="项目不存在")
    if not body.chapter_ids:
        raise HTTPException(status_code=400, detail="请指定要清空配音的章节")
    cleared = db.clear_chapters_audio(project_id, body.chapter_ids)
    return {"cleared": cleared}


@router.post("/projects/{project_id}/synthesize")
async def start_synthesize(project_id: str, body: SynthesizeRequest | None = None) -> dict:
    if not db.get_project(project_id):
        raise HTTPException(status_code=404, detail="项目不存在")
    req = body or SynthesizeRequest()
    job = job_manager.start_job(
        project_id,
        "synthesize",
        lambda cb, cancel: synthesize_project_chapters(
            project_id,
            chapter_ids=req.chapter_ids,
            only_pending_or_warnings=req.only_pending_or_warnings,
            progress_cb=cb,
            cancel_event=cancel,
        ),
        message="正在准备批量配音合成...",
    )
    return {"job": job}


@router.get("/audio/line/{line_id}")
def get_line_audio(line_id: str):
    line = db.get_script_line(line_id)
    if not line or not line.get("audio_path"):
        raise HTTPException(status_code=404, detail="该台词尚未合成音频")
    ap = Path(line["audio_path"])
    if not ap.exists():
        raise HTTPException(status_code=404, detail="音频文件不存在")
    if bool(line.get("is_thought")) and (line.get("speaker_name") or "").strip() != "旁白":
        cfg = db.get_all_settings()
        if str(cfg.get("thought_sfx_enabled", "true")).strip().lower() in ("1", "true", "yes", "on"):
            processed = apply_inner_thought_sfx_wav(ap.read_bytes())
            return Response(content=processed, media_type="audio/wav")
    return FileResponse(ap, media_type="audio/wav")


_REF_AUDIO_EXTS = (".wav", ".mp3", ".flac", ".ogg", ".m4a")
_REF_MEDIA_TYPES = {
    ".wav": "audio/wav",
    ".mp3": "audio/mpeg",
    ".flac": "audio/flac",
    ".ogg": "audio/ogg",
    ".m4a": "audio/mp4",
}


def find_local_voice_ref_file(voice_id: str) -> Path | None:
    """查找本地参考音色库（IndexTTS voices/ 与 Drama 3 ui_data/voices/）中的原始参考音频。"""
    vid = (voice_id or "").strip()
    if not vid or "/" in vid or "\\" in vid or ".." in vid:
        return None

    idx_dir = BASE_DIR / "index-tts" / "voices"
    if idx_dir.is_dir():
        for ext in _REF_AUDIO_EXTS:
            cand = idx_dir / f"{vid}{ext}"
            if cand.is_file():
                return cand

    d3_dir = BASE_DIR / "drama3-studio" / "Drama3 Windows NVIDIA" / "ui_data" / "voices" / vid
    if d3_dir.is_dir():
        for ext in _REF_AUDIO_EXTS:
            matches = sorted(d3_dir.glob(f"*{ext}"))
            if matches and matches[0].is_file():
                return matches[0]
    return None


@router.get("/audio/voice-ref/{voice_id}")
def get_voice_ref_audio(voice_id: str):
    ref_path = find_local_voice_ref_file(voice_id)
    if not ref_path:
        raise HTTPException(status_code=404, detail="未找到该音色的本地参考音频")
    media_type = _REF_MEDIA_TYPES.get(ref_path.suffix.lower(), "audio/wav")
    return FileResponse(ref_path, media_type=media_type)


@router.get("/audio/sample/{character_id}")
def get_sample_audio(character_id: str, kind: str = "sample"):
    ch = db.get_character(character_id)
    if not ch:
        raise HTTPException(status_code=404, detail="角色不存在")
    p_dir = db.project_dir(ch["project_id"])
    if kind == "audition":
        ap = p_dir / "samples" / f"{ch['id']}_audition.wav"
    else:
        ap = Path(ch["sample_audio_path"]) if ch.get("sample_audio_path") else (p_dir / "samples" / f"{ch['id']}.wav")
    if not ap.exists():
        raise HTTPException(status_code=404, detail="暂无音色试听样本")
    return FileResponse(ap, media_type="audio/wav")


@router.post("/projects/{project_id}/export")
async def start_export(project_id: str, body: ExportRequest | None = None) -> dict:
    if not db.get_project(project_id):
        raise HTTPException(status_code=404, detail="项目不存在")
    req = body or ExportRequest()
    job = job_manager.start_job(
        project_id,
        "export",
        lambda cb, _cancel: export_project(
            project_id,
            formats=req.formats,
            chapter_ids=req.chapter_ids,
            bundles=[b.model_dump() for b in req.bundles] if req.bundles else None,
            loudnorm=req.loudnorm,
            mp3_bitrate=req.mp3_bitrate,
            m4b_bitrate=req.m4b_bitrate,
            progress_cb=cb,
        ),
        message="正在准备导出有声书...",
    )
    return {"job": job}


@router.get("/projects/{project_id}/exports")
def get_exports(project_id: str) -> dict:
    if not db.get_project(project_id):
        raise HTTPException(status_code=404, detail="项目不存在")
    exports_dir = (db.project_dir(project_id) / "exports").resolve()
    return {"files": list_exported_files(project_id), "export_dir": str(exports_dir)}


class OpenExportRequest(BaseModel):
    filename: str | None = None


@router.post("/projects/{project_id}/exports/open")
def open_export_folder(project_id: str, body: OpenExportRequest | None = None) -> dict:
    if not db.get_project(project_id):
        raise HTTPException(status_code=404, detail="项目不存在")
    exports_dir = (db.project_dir(project_id) / "exports").resolve()
    exports_dir.mkdir(parents=True, exist_ok=True)
    target_file: Path | None = None
    if body and body.filename:
        cand = (exports_dir / body.filename).resolve()
        if cand.parent == exports_dir and cand.exists():
            target_file = cand

    if sys.platform.startswith("win"):
        if target_file is not None:
            subprocess.Popen(["explorer", "/select,", str(target_file)])
        else:
            os.startfile(str(exports_dir))  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", "-R", str(target_file)] if target_file else ["open", str(exports_dir)])
    else:
        subprocess.Popen(["xdg-open", str(exports_dir)])
    return {"ok": True, "path": str(target_file or exports_dir)}


@router.get("/projects/{project_id}/exports/{filename}")
def download_export(project_id: str, filename: str):
    exports_dir = (db.project_dir(project_id) / "exports").resolve()
    target = (exports_dir / filename).resolve()
    if target.parent != exports_dir or not target.exists() or not target.is_file():
        raise HTTPException(status_code=404, detail="导出文件不存在")
    return FileResponse(target, filename=target.name)


class OneClickRequest(BaseModel):
    chapter_ids: list[str] | None = None
    formats: list[str] = Field(default_factory=lambda: ["mp3", "lrc", "m4b"])
    enable_review: bool = True


@router.post("/projects/{project_id}/one-click-generate")
async def one_click_generate(project_id: str, body: OneClickRequest | None = None) -> dict:
    """一键全自动执行：剧情分析选角 -> 智能分配音色 -> 剧本编排 -> 语音合成 -> 导出成品。"""
    from inkvoice.routers.cast import auto_assign_voices

    if not db.get_project(project_id):
        raise HTTPException(status_code=404, detail="项目不存在")
    req = body or OneClickRequest()

    async def _run_pipeline(cb, cancel):
        def _stage_cb(start: int, span: int, prefix: str):
            async def _inner(p: int, t: int, m: str) -> None:
                ratio = min(1.0, max(0.0, (p / t) if t > 0 else 0.0))
                pct = start + int(round(span * ratio))
                sub = f" ({p}/{t})" if t > 0 and f"{p}/{t}" not in m else ""
                await cb(pct, 1000, f"{prefix} {m}{sub}")

            return _inner

        await cb(0, 1000, "[1/4 分析选角] 正在进行剧情分析与角色提取...")
        await analyze_project(
            project_id,
            chapter_ids=req.chapter_ids,
            force=False,
            progress_cb=_stage_cb(0, 150, "[1/4 分析选角]"),
            cancel_event=cancel,
        )
        if cancel.is_set():
            return {"cancelled": True}

        cfg = db.get_all_settings()
        if (cfg.get("tts_openai_voices") or "").strip() or cfg.get("tts_provider") in ("openai_compatible", "drama3"):
            await cb(150, 1000, "[1/4 分析选角] 正在为未分配角色智能匹配音色...")
            try:
                await auto_assign_voices(project_id, only_unassigned=True)
            except Exception as exc:
                logger.warning("一键生成自动分配音色失败（将保留已有/默认音色继续）: %s", exc)
                await cb(165, 1000, f"[1/4 分析选角] 自动分配音色跳过: {str(exc)[:100]}")
        if cancel.is_set():
            return {"cancelled": True}

        all_chapters = db.list_chapters(project_id, include_raw=False)
        target_ch_count = (
            len([c for c in all_chapters if c["id"] in set(req.chapter_ids)])
            if req.chapter_ids
            else len(all_chapters)
        )
        target_ch_count = max(1, target_ch_count)

        chapter_queue: asyncio.Queue[tuple[str, bool] | None] = asyncio.Queue()
        directed_done = 0
        synth_done = 0
        cur_synth_ratio = 0.0
        latest_dir_msg = "准备编排剧本..."
        latest_syn_msg = "等待首个片段编排完成..." if not req.enable_review else "等待首章编排完成..."

        async def _emit_pipeline() -> None:
            dir_ratio = min(1.0, directed_done / target_ch_count)
            syn_ratio = min(1.0, (synth_done + cur_synth_ratio) / target_ch_count)
            pct = 180 + int(round(170 * dir_ratio + 570 * syn_ratio))
            await cb(
                pct,
                1000,
                f"[2~3/4 编排合成并行] 编排 {directed_done}/{target_ch_count} 章 | 合成 {synth_done}/{target_ch_count} 章：{latest_syn_msg}",
            )

        async def _director_producer() -> None:
            nonlocal directed_done, latest_dir_msg

            async def _dir_cb(p: int, t: int, m: str) -> None:
                nonlocal directed_done, latest_dir_msg
                if t > 0:
                    directed_done = p
                latest_dir_msg = m
                await _emit_pipeline()

            try:
                await direct_chapters(
                    project_id,
                    chapter_ids=req.chapter_ids,
                    force=False,
                    enable_review=req.enable_review,
                    progress_cb=_dir_cb,
                    cancel_event=cancel,
                    on_chapter_done=lambda cid: chapter_queue.put((cid, True)),
                    on_chunk_done=(lambda cid: chapter_queue.put((cid, False))) if not req.enable_review else None,
                )
            finally:
                await chapter_queue.put(None)

        async def _synth_consumer() -> None:
            nonlocal synth_done, cur_synth_ratio, latest_syn_msg

            async def _syn_cb(p: int, t: int, m: str) -> None:
                nonlocal cur_synth_ratio, latest_syn_msg
                cur_synth_ratio = min(1.0, max(0.0, (p / t) if t > 0 else 0.0))
                latest_syn_msg = m
                await _emit_pipeline()

            while True:
                item = await chapter_queue.get()
                if item is None or cancel.is_set():
                    break
                cid, is_final = item
                cur_synth_ratio = 0.0
                await synthesize_project_chapters(
                    project_id,
                    chapter_ids=[cid],
                    only_pending_or_warnings=True,
                    progress_cb=_syn_cb,
                    cancel_event=cancel,
                )
                if is_final:
                    synth_done += 1
                    cur_synth_ratio = 0.0
                await _emit_pipeline()

        await cb(180, 1000, "[2~3/4 编排合成并行] 正在启动剧本编排与语音合成流水线...")
        producer_task = asyncio.create_task(_director_producer())
        consumer_task = asyncio.create_task(_synth_consumer())
        try:
            done_tasks, pending_tasks = await asyncio.wait(
                {producer_task, consumer_task},
                return_when=asyncio.FIRST_EXCEPTION,
            )
            for t in done_tasks:
                if not t.cancelled() and t.exception() is not None:
                    cancel.set()
                    for p_t in pending_tasks:
                        p_t.cancel()
                    await asyncio.gather(*pending_tasks, return_exceptions=True)
                    raise t.exception()  # type: ignore[misc]
            if pending_tasks:
                await asyncio.gather(*pending_tasks)
        except asyncio.CancelledError:
            cancel.set()
            producer_task.cancel()
            consumer_task.cancel()
            await asyncio.gather(producer_task, consumer_task, return_exceptions=True)
            raise
        if cancel.is_set():
            return {"cancelled": True}

        await cb(920, 1000, "[4/4 成品导出] 正在拼接母带并导出有声书成品...")
        exp = await export_project(
            project_id,
            chapter_ids=req.chapter_ids,
            formats=req.formats,
            loudnorm=True,
            progress_cb=_stage_cb(920, 80, "[4/4 成品导出]"),
        )
        await cb(1000, 1000, "一键生成完成！")
        return exp

    job = job_manager.start_job(
        project_id,
        "one_click",
        _run_pipeline,
        message="正在启动一键全流程生成...",
    )
    return {"job": job}
