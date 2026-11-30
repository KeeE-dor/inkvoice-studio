"""有声书母带导出器（MP3、带章节目录与封面的 M4B、LRC/SRT 字幕），底层由 imageio-ffmpeg 提供 ffmpeg。"""

from __future__ import annotations

import asyncio
import re
import subprocess
from pathlib import Path
from typing import Any, Awaitable, Callable

import imageio_ffmpeg
from mutagen.id3 import APIC, ID3, TALB, TIT2, TPE1, TRCK
from mutagen.mp3 import MP3

from inkvoice import db
from inkvoice.audio.processor import assemble_chapter_wav

ProgressCallback = Callable[[int, int, str], Awaitable[None] | None]


def safe_filename(name: str, max_len: int = 60) -> str:
    cleaned = re.sub(r'[\\/:*?"<>|\r\n]+', "_", (name or "untitled").strip())
    return cleaned[:max_len].strip("._ ") or "untitled"


def _fmt_lrc_time(ms: int) -> str:
    total_cs = max(0, ms // 10)
    cs = total_cs % 100
    total_s = total_cs // 100
    s = total_s % 60
    m = total_s // 60
    return f"{m:02d}:{s:02d}.{cs:02d}"


def _fmt_srt_time(ms: int) -> str:
    ms = max(0, ms)
    hrs = ms // 3_600_000
    ms %= 3_600_000
    mins = ms // 60_000
    ms %= 60_000
    secs = ms // 1000
    rem = ms % 1000
    return f"{hrs:02d}:{mins:02d}:{secs:02d},{rem:03d}"


def write_lrc_file(timeline: list[dict[str, Any]], out_path: Path, title: str = "") -> None:
    lines = [f"[ti:{title}]"] if title else []
    for item in timeline:
        ts = _fmt_lrc_time(item["start_ms"])
        spk = item["speaker_name"]
        txt = item["text"].replace("\n", " ").strip()
        lines.append(f"[{ts}][{spk}] {txt}")
    out_path.write_text("\n".join(lines), encoding="utf-8")


def write_srt_file(timeline: list[dict[str, Any]], out_path: Path) -> None:
    blocks: list[str] = []
    for idx, item in enumerate(timeline, start=1):
        start_s = _fmt_srt_time(item["start_ms"])
        end_s = _fmt_srt_time(max(item["end_ms"], item["start_ms"] + 200))
        spk = item["speaker_name"]
        txt = item["text"].replace("\n", " ").strip()
        blocks.append(f"{idx}\n{start_s} --> {end_s}\n[{spk}] {txt}\n")
    out_path.write_text("\n".join(blocks), encoding="utf-8")


def _escape_ffmetadata(val: str) -> str:
    return (
        (val or "")
        .replace("\\", "\\\\")
        .replace("=", "\\=")
        .replace(";", "\\;")
        .replace("#", "\\#")
        .replace("\n", "\\\n")
    )


def _run_ffmpeg(args: list[str]) -> None:
    ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
    cmd = [ffmpeg_exe, "-y", "-hide_banner", "-loglevel", "error", *args]
    res = subprocess.run(cmd, shell=False, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if res.returncode != 0:
        raise RuntimeError(f"ffmpeg 执行失败: {res.stderr or res.stdout}")


def _tag_mp3(mp3_path: Path, title: str, album: str, artist: str, track_no: int, cover_path: Path | None) -> None:
    audio = MP3(str(mp3_path), ID3=ID3)
    if audio.tags is None:
        audio.add_tags()
    audio.tags.add(TIT2(encoding=3, text=title))
    audio.tags.add(TALB(encoding=3, text=album))
    if artist:
        audio.tags.add(TPE1(encoding=3, text=artist))
    audio.tags.add(TRCK(encoding=3, text=str(track_no)))
    if cover_path and cover_path.exists():
        mime = "image/png" if cover_path.suffix.lower() == ".png" else "image/jpeg"
        audio.tags.add(
            APIC(
                encoding=3,
                mime=mime,
                type=3,
                desc="Cover",
                data=cover_path.read_bytes(),
            )
        )
    audio.save()


async def _emit(cb: ProgressCallback | None, progress: int, total: int, message: str) -> None:
    if cb is None:
        return
    res = cb(progress, total, message)
    if asyncio.iscoroutine(res):
        await res


def _build_concat_and_meta(
    built_items: list[dict[str, Any]],
    exports_dir: Path,
    *,
    album_title: str,
    author: str,
) -> tuple[Path, Path]:
    tok = db.new_id("tmp")
    concat_txt = exports_dir / f"_concat_{tok}.txt"
    concat_lines = []
    for bc in built_items:
        p_str = str(bc["wav_path"].resolve()).replace("\\", "/").replace("'", "'\\''")
        concat_lines.append(f"file '{p_str}'")
    concat_txt.write_text("\n".join(concat_lines), encoding="utf-8")

    meta_txt = exports_dir / f"_ffmetadata_{tok}.txt"
    meta_lines = [
        ";FFMETADATA1",
        f"title={_escape_ffmetadata(album_title)}",
        f"album={_escape_ffmetadata(album_title)}",
        f"artist={_escape_ffmetadata(author or 'InkVoice Studio')}",
        "",
    ]
    cursor = 0
    for bc in built_items:
        start = cursor
        end = cursor + bc["duration_ms"]
        meta_lines.extend(
            [
                "[CHAPTER]",
                "TIMEBASE=1/1000",
                f"START={start}",
                f"END={end}",
                f"title={_escape_ffmetadata(bc['title'])}",
                "",
            ]
        )
        cursor = end
    meta_txt.write_text("\n".join(meta_lines), encoding="utf-8")
    return concat_txt, meta_txt


async def _encode_concat_mp3(
    built_items: list[dict[str, Any]],
    out_mp3: Path,
    exports_dir: Path,
    *,
    title: str,
    album: str,
    author: str,
    track_no: int,
    cover_path: Path | None,
    loudnorm: bool,
    mp3_bitrate: str,
) -> None:
    if len(built_items) == 1:
        ff_args = ["-i", str(built_items[0]["wav_path"])]
        concat_txt = None
    else:
        concat_txt = exports_dir / f"_concat_mp3_{db.new_id('tmp')}.txt"
        concat_lines = [
            "file '{}'".format(str(bc["wav_path"].resolve()).replace("\\", "/").replace("'", "'\\''"))
            for bc in built_items
        ]
        concat_txt.write_text("\n".join(concat_lines), encoding="utf-8")
        ff_args = ["-f", "concat", "-safe", "0", "-i", str(concat_txt)]

    if loudnorm:
        ff_args += ["-af", "loudnorm=I=-16:TP=-1.5:LRA=11"]
    ff_args += ["-codec:a", "libmp3lame", "-b:a", mp3_bitrate, str(out_mp3)]
    try:
        await asyncio.to_thread(_run_ffmpeg, ff_args)
    finally:
        if concat_txt:
            concat_txt.unlink(missing_ok=True)
    await asyncio.to_thread(_tag_mp3, out_mp3, title, album, author, track_no, cover_path)


async def _encode_m4b(
    built_items: list[dict[str, Any]],
    out_m4b: Path,
    exports_dir: Path,
    *,
    album_title: str,
    author: str,
    cover_path: Path | None,
    loudnorm: bool,
    m4b_bitrate: str,
) -> None:
    concat_txt, meta_txt = _build_concat_and_meta(
        built_items, exports_dir, album_title=album_title, author=author
    )
    ff_args = ["-f", "concat", "-safe", "0", "-i", str(concat_txt), "-i", str(meta_txt)]
    has_cover = bool(cover_path and cover_path.exists())
    if has_cover:
        ff_args += ["-i", str(cover_path)]
    ff_args += ["-map", "0:a", "-map_metadata", "1"]
    if has_cover:
        ff_args += ["-map", "2:v", "-c:v", "copy", "-disposition:v:0", "attached_pic"]
    if loudnorm:
        ff_args += ["-af", "loudnorm=I=-16:TP=-1.5:LRA=11"]
    ff_args += ["-c:a", "aac", "-b:a", m4b_bitrate, "-movflags", "+faststart", str(out_m4b)]
    try:
        await asyncio.to_thread(_run_ffmpeg, ff_args)
    finally:
        concat_txt.unlink(missing_ok=True)
        meta_txt.unlink(missing_ok=True)


async def export_project(
    project_id: str,
    *,
    formats: list[str],
    chapter_ids: list[str] | None = None,
    bundles: list[dict[str, Any]] | None = None,
    loudnorm: bool = True,
    mp3_bitrate: str = "192k",
    m4b_bitrate: str = "128k",
    progress_cb: ProgressCallback | None = None,
) -> list[dict[str, Any]]:
    project = db.get_project(project_id)
    if not project:
        raise ValueError(f"项目不存在: {project_id}")

    all_chapters = db.list_chapters(project_id, include_raw=False)
    if bundles:
        needed_ids = {cid for b in bundles for cid in (b.get("chapter_ids") or [])}
        chapters = [c for c in all_chapters if c["id"] in needed_ids]
    elif chapter_ids:
        target_set = set(chapter_ids)
        chapters = [c for c in all_chapters if c["id"] in target_set]
    else:
        chapters = all_chapters

    p_dir = db.project_dir(project_id)
    chapters_wav_dir = p_dir / "chapters"
    exports_dir = p_dir / "exports"
    exports_dir.mkdir(parents=True, exist_ok=True)
    cover_path = Path(project["cover_path"]) if project.get("cover_path") else None

    built_by_id: dict[str, dict[str, Any]] = {}
    built_chapters: list[dict[str, Any]] = []
    extra_steps = len(bundles) if bundles else (1 if "m4b" in formats else 0)
    total_steps = len(chapters) + extra_steps
    done = 0

    cfg = db.get_all_settings()
    thought_sfx_enabled = str(cfg.get("thought_sfx_enabled", "true")).strip().lower() in ("1", "true", "yes", "on")

    await _emit(progress_cb, 0, total_steps, "正在按剧本节奏拼装各章音频...")

    for ch in chapters:
        lines = db.list_chapter_lines(ch["id"])
        ready_lines = [ln for ln in lines if ln.get("audio_path") and Path(ln["audio_path"]).exists()]
        if not ready_lines:
            done += 1
            continue

        wav_path = chapters_wav_dir / f"{ch['chapter_index']:04d}_{safe_filename(ch['title'])}.wav"
        dur_ms, timeline = await asyncio.to_thread(
            assemble_chapter_wav,
            ready_lines,
            wav_path,
            apply_thought_sfx=thought_sfx_enabled,
        )
        if dur_ms <= 0:
            done += 1
            continue

        item = {
            "id": ch["id"],
            "chapter_index": ch["chapter_index"],
            "title": ch["title"],
            "wav_path": wav_path,
            "duration_ms": dur_ms,
            "timeline": timeline,
        }
        built_by_id[ch["id"]] = item
        built_chapters.append(item)

        if not bundles:
            stem = f"{ch['chapter_index']:04d}_{safe_filename(ch['title'])}"
            if "lrc" in formats:
                write_lrc_file(timeline, exports_dir / f"{stem}.lrc", title=ch["title"])
            if "srt" in formats:
                write_srt_file(timeline, exports_dir / f"{stem}.srt")
            if "mp3" in formats:
                await _encode_concat_mp3(
                    [item],
                    exports_dir / f"{stem}.mp3",
                    exports_dir,
                    title=ch["title"],
                    album=project["title"],
                    author=project.get("author", ""),
                    track_no=ch["chapter_index"],
                    cover_path=cover_path,
                    loudnorm=loudnorm,
                    mp3_bitrate=mp3_bitrate,
                )

        done += 1
        await _emit(progress_cb, done, total_steps, f"已完成章节音频拼装：{ch['title']}")

    if not built_chapters:
        raise ValueError("所选章节还没有任何已合成音频，请先执行配音合成。")

    if bundles:
        for b_idx, bundle in enumerate(bundles, start=1):
            b_name = str(bundle.get("name") or f"合集_{b_idx}").strip()
            b_items = [built_by_id[cid] for cid in (bundle.get("chapter_ids") or []) if cid in built_by_id]
            if not b_items:
                done += 1
                continue

            stem = f"{b_idx:02d}_{safe_filename(b_name)}"
            combined_timeline: list[dict[str, Any]] = []
            offset_ms = 0
            for bi in b_items:
                for t in bi["timeline"]:
                    combined_timeline.append(
                        {
                            **t,
                            "start_ms": t["start_ms"] + offset_ms,
                            "end_ms": t["end_ms"] + offset_ms,
                        }
                    )
                offset_ms += bi["duration_ms"]

            if "lrc" in formats:
                write_lrc_file(combined_timeline, exports_dir / f"{stem}.lrc", title=b_name)
            if "srt" in formats:
                write_srt_file(combined_timeline, exports_dir / f"{stem}.srt")
            if "mp3" in formats:
                await _encode_concat_mp3(
                    b_items,
                    exports_dir / f"{stem}.mp3",
                    exports_dir,
                    title=b_name,
                    album=project["title"],
                    author=project.get("author", ""),
                    track_no=b_idx,
                    cover_path=cover_path,
                    loudnorm=loudnorm,
                    mp3_bitrate=mp3_bitrate,
                )
            if "m4b" in formats:
                await _encode_m4b(
                    b_items,
                    exports_dir / f"{stem}.m4b",
                    exports_dir,
                    album_title=b_name,
                    author=project.get("author", ""),
                    cover_path=cover_path,
                    loudnorm=loudnorm,
                    m4b_bitrate=m4b_bitrate,
                )
            done += 1
            await _emit(progress_cb, done, total_steps, f"已完成分组导出：{b_name}")
    elif "m4b" in formats:
        await _emit(progress_cb, done, total_steps, "正在封装整书 M4B（含章节目录与封面）...")
        await _encode_m4b(
            built_chapters,
            exports_dir / f"{safe_filename(project['title'])}.m4b",
            exports_dir,
            album_title=project["title"],
            author=project.get("author", ""),
            cover_path=cover_path,
            loudnorm=loudnorm,
            m4b_bitrate=m4b_bitrate,
        )

    await _emit(progress_cb, total_steps, total_steps, "有声书导出完成！")
    return list_exported_files(project_id)


def list_exported_files(project_id: str) -> list[dict[str, Any]]:
    exports_dir = db.project_dir(project_id) / "exports"
    if not exports_dir.exists():
        return []
    files: list[dict[str, Any]] = []
    for p in sorted(exports_dir.iterdir()):
        if p.is_file() and not p.name.startswith("_"):
            files.append(
                {
                    "filename": p.name,
                    "ext": p.suffix.lstrip(".").lower(),
                    "size_bytes": p.stat().st_size,
                    "download_url": f"/api/projects/{project_id}/exports/{p.name}",
                }
            )
    return files
