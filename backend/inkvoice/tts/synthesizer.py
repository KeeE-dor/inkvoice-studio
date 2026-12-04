"""语音合成调度器、并发控制与声学质量检测（Acoustic QC）。"""

from __future__ import annotations

import array
import asyncio
import io
import logging
import math
import re
import time
import wave
from pathlib import Path
from typing import Any, Awaitable, Callable

from inkvoice import db
from inkvoice.audio.processor import concat_wav_bytes, normalize_wav_bytes, split_batched_wav_by_lines
from inkvoice.audio.speaker_qc import get_speaker_verifier
from inkvoice.llm.director import is_non_speech_divider
from inkvoice.tts.factory import build_tts_client_from_settings
from inkvoice.tts.text_norm import normalize_tts_for_speech, split_long_tts_text

logger = logging.getLogger("inkvoice.tts")


def _make_silence_wav_bytes(duration_ms: int = 800, sample_rate: int = 24000) -> bytes:
    """为纯符号分隔符生成静音 WAV，避免送入 TTS 引擎产生复读幻觉。"""
    dur = max(200, min(5000, int(duration_ms)))
    n_frames = int(sample_rate * dur / 1000)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(b"\x00\x00" * n_frames)
    return buf.getvalue()

ProgressCallback = Callable[[int, int, str], Awaitable[None] | None]

TAG_RE = re.compile(r"<[^<>]+>")
_NON_PAUSE_TAG_RE = re.compile(r"<(?!\s*(?:short|long)\s+pause\s*>)[^<>]+>", re.IGNORECASE)
PUNCT_RE = re.compile(r"[\s，。！？；：“”‘’「」『』、…—\-\(\)（）《》【】\[\]\.,!?;:'\"~·]+")


def _strip_drift_prone_tags(text: str) -> str:
    """在第 2 次强锁音色补录时剥离易诱发音色突变的气口标签，保留停顿标签。"""
    cleaned = _NON_PAUSE_TAG_RE.sub("", text or "")
    return re.sub(r"\s{2,}", " ", cleaned).strip()


def _voice_qc_config(cfg: dict[str, Any]) -> tuple[bool, float, int]:
    enabled = str(cfg.get("voice_qc_enabled", "true")).strip().lower() in ("1", "true", "yes", "on")
    try:
        threshold = float(cfg.get("voice_qc_threshold", "0.65") or 0.65)
    except (TypeError, ValueError):
        threshold = 0.65
    threshold = max(0.30, min(0.95, threshold))
    try:
        max_retries = int(cfg.get("voice_qc_max_retries", "2") or 2)
    except (TypeError, ValueError):
        max_retries = 2
    max_retries = max(0, min(3, max_retries))
    return enabled, threshold, max_retries


def _candidate_rank(acoustic_warn: str, sim: float | None, duration_ms: int) -> tuple[int, float, int]:
    """候选音频择优排序：先保声学完整不漏读，再按声纹相似度最高，最后按时长。"""
    return (0 if acoustic_warn else 1, sim if sim is not None else -1.0, duration_ms)


def _merge_qc_warnings(acoustic_warn: str, sim: float | None, threshold: float) -> str:
    parts: list[str] = []
    if acoustic_warn:
        parts.append(acoustic_warn)
    if sim is not None and sim < threshold:
        parts.append(f"疑似音色漂移(相似度 {sim:.2f}<{threshold:.2f}，已择优保留)")
    return "；".join(parts)


async def _score_voice_similarity(wav_bytes: bytes, voice_id: str, enabled: bool) -> float | None:
    if not enabled or not wav_bytes or not (voice_id or "").strip():
        return None
    return await asyncio.to_thread(get_speaker_verifier().compute_similarity, wav_bytes, voice_id)


async def _run_drift_rescue(
    *,
    orig_text: str,
    voice_id: str,
    speaker_name: str,
    line_id: str,
    initial_wav: bytes,
    initial_dur: int,
    initial_warn: str,
    initial_sim: float | None,
    threshold: float,
    max_retries: int,
    seed_base: int,
    synth_attempt: Callable[[str, int, int], Awaitable[bytes]],
) -> tuple[bytes, int, str, float | None, int]:
    """当声纹相似度低于阈值时，执行阶梯式强锁音色补录并择优保留。"""
    best_wav = initial_wav
    best_dur = initial_dur
    best_warn = initial_warn
    best_sim = initial_sim
    retries_used = 0

    if initial_sim is None or initial_sim >= threshold or max_retries <= 0:
        return best_wav, best_dur, _merge_qc_warnings(best_warn, best_sim, threshold), best_sim, 0

    for retry_idx in range(1, max_retries + 1):
        drift_level = min(2, retry_idx)
        retry_text = _strip_drift_prone_tags(orig_text) if drift_level >= 2 else orig_text
        if not retry_text.strip():
            retry_text = orig_text
        logger.warning(
            "声纹漂移触发第 %d/%d 次强锁补录 line=%s speaker=%s sim=%.3f<%.2f drift_level=%d",
            retry_idx,
            max_retries,
            line_id,
            speaker_name or "旁白",
            best_sim if best_sim is not None else -1.0,
            threshold,
            drift_level,
        )
        retries_used += 1
        r_wav = await synth_attempt(retry_text, seed_base + retry_idx, drift_level)
        r_dur, r_warn = check_audio_qc(r_wav, orig_text)
        r_sim = await _score_voice_similarity(r_wav, voice_id, True)
        logger.info(
            "声纹补录结果 [%d/%d] line=%s sim=%s warn=%s",
            retry_idx,
            max_retries,
            line_id,
            f"{r_sim:.3f}" if r_sim is not None else "skip",
            r_warn or "none",
        )
        if _candidate_rank(r_warn, r_sim, r_dur) > _candidate_rank(best_warn, best_sim, best_dur):
            best_wav, best_dur, best_warn, best_sim = r_wav, r_dur, r_warn, r_sim
        if not r_warn and (r_sim is None or r_sim >= threshold):
            break

    return best_wav, best_dur, _merge_qc_warnings(best_warn, best_sim, threshold), best_sim, retries_used


def check_audio_qc(wav_bytes: bytes, tts_text: str) -> tuple[int, str]:
    """检查 WAV 合法性、音量 RMS 与中文语速时长，返回 (duration_ms, qc_warning)。"""
    try:
        with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
            frames = wf.getnframes()
            rate = wf.getframerate()
            sampwidth = wf.getsampwidth()
            channels = wf.getnchannels()
            pcm = wf.readframes(frames)
    except Exception as exc:
        return 0, f"WAV 解析失败: {exc}"

    if frames == 0 or rate <= 0:
        return 0, "返回音频为空帧"

    duration_ms = int((frames / rate) * 1000)

    if sampwidth == 2 and pcm:
        samples = array.array("h")
        samples.frombytes(pcm)
        if channels > 1:
            samples = samples[::channels]
        if samples:
            sq_sum = sum(s * s for s in samples)
            rms = math.sqrt(sq_sum / len(samples))
            if rms < 35:
                return duration_ms, "音频几乎静音（RMS 过低）"

    spoken_core = PUNCT_RE.sub("", TAG_RE.sub("", tts_text or ""))
    char_cnt = len(spoken_core)
    if char_cnt >= 4:
        ms_per_char = duration_ms / char_cnt
        if ms_per_char < 65:
            return duration_ms, f"语速异常过快或疑似漏读（{int(ms_per_char)}ms/字）"
        if ms_per_char > 1100:
            return duration_ms, f"时长异常过长或疑似幻觉拖音（{int(ms_per_char)}ms/字）"

    return duration_ms, ""


async def _emit(cb: ProgressCallback | None, progress: int, total: int, message: str) -> None:
    if cb is None:
        return
    res = cb(progress, total, message)
    if asyncio.iscoroutine(res):
        await res


async def synthesize_single_line(line_id: str) -> dict[str, Any]:
    line = db.get_script_line(line_id)
    if not line:
        raise ValueError(f"台词不存在: {line_id}")

    cfg = db.get_all_settings()
    intensity_enabled = str(cfg.get("emotion_intensity_enabled", "true")).strip().lower() in ("1", "true", "yes", "on")
    voice_qc_enabled, voice_qc_threshold, voice_qc_max_retries = _voice_qc_config(cfg)
    client, _ = build_tts_client_from_settings()
    voice_id = line.get("voice_id") or "Charon"
    is_narrator = (line.get("speaker_name") or "").strip() == "旁白"
    eff_intensity = max(0, min(2, int(line.get("emotion_intensity") or 0))) if intensity_enabled else 0
    p_dir = db.project_dir(line["project_id"])
    out_path = p_dir / "audio" / line["chapter_id"] / f"{line['id']}.wav"
    out_path.parent.mkdir(parents=True, exist_ok=True)

    spoken_text = normalize_tts_for_speech(line["tts_text"])

    def _build_kwargs(seg_text: str, seed_offset: int = 0, drift_retry_level: int = 0) -> dict[str, Any]:
        kw: dict[str, Any] = {
            "text": seg_text,
            "voice_id": voice_id,
            "style": "" if is_narrator else line.get("style", ""),
            "voice_prompt": line.get("voice_prompt", ""),
        }
        if seed_offset and getattr(client, "supports_seed_offset", False):
            kw["seed_offset"] = seed_offset
        if getattr(client, "supports_emotion_intensity", False):
            kw["emotion_intensity"] = eff_intensity
            kw["emotion_zh"] = (line.get("emotion_zh") or "").strip()
            kw["is_narrator"] = is_narrator
        if drift_retry_level and getattr(client, "supports_drift_retry", False):
            kw["drift_retry_level"] = drift_retry_level
        return kw

    async def _synth_once(raw_text: str, seed_offset: int = 0, drift_retry_level: int = 0) -> bytes:
        seg_spoken = normalize_tts_for_speech(raw_text)
        chunks = split_long_tts_text(seg_spoken, max_chars=360)
        if len(chunks) <= 1:
            return await client.synthesize_line(**_build_kwargs(seg_spoken, seed_offset, drift_retry_level))
        part_wavs = [
            await client.synthesize_line(**_build_kwargs(seg, seed_offset, drift_retry_level))
            for seg in chunks
        ]
        return concat_wav_bytes(part_wavs, pause_ms=120)

    if is_non_speech_divider(line["tts_text"]) or not spoken_text:
        sil_ms = max(600, min(1500, int(line.get("pause_after_ms") or 800)))
        wav_bytes = _make_silence_wav_bytes(sil_ms)
        duration_ms, warning = sil_ms, ""
    else:
        wav_bytes = await _synth_once(line["tts_text"], seed_offset=0, drift_retry_level=0)
        duration_ms, warning = check_audio_qc(wav_bytes, line["tts_text"])
        sim = await _score_voice_similarity(wav_bytes, voice_id, voice_qc_enabled)
        if voice_qc_enabled and sim is not None:
            wav_bytes, duration_ms, warning, sim, _ = await _run_drift_rescue(
                orig_text=line["tts_text"],
                voice_id=voice_id,
                speaker_name=str(line.get("speaker_name") or "旁白"),
                line_id=str(line["id"]),
                initial_wav=wav_bytes,
                initial_dur=duration_ms,
                initial_warn=warning,
                initial_sim=sim,
                threshold=voice_qc_threshold,
                max_retries=voice_qc_max_retries,
                seed_base=0,
                synth_attempt=_synth_once,
            )
        wav_bytes = normalize_wav_bytes(wav_bytes)
    out_path.write_bytes(wav_bytes)

    updated = db.update_script_line(
        line_id,
        audio_path=str(out_path),
        duration_ms=duration_ms,
        synth_status="done",
        qc_warning=warning,
    )
    db.refresh_chapter_synth_status(line["chapter_id"])
    return updated  # type: ignore[return-value]


def group_lines_for_multi_speaker(
    lines: list[dict[str, Any]],
    *,
    max_chars: int = 850,
    max_lines: int = 12,
    max_speakers: int = 2,
) -> list[list[dict[str, Any]]]:
    """将同章节内相邻的 2~N 角色对话打包成 Multi-Speaker 批次，减少 TTS 请求次数。"""
    groups: list[list[dict[str, Any]]] = []
    cur: list[dict[str, Any]] = []
    cur_voices: list[str] = []
    cur_chars = 0

    for ln in lines:
        voice = (ln.get("voice_id") or "Charon").strip()
        txt_len = len((ln.get("tts_text") or "").strip())
        same_chapter = bool(cur) and cur[-1]["chapter_id"] == ln["chapter_id"]
        next_voices = cur_voices if voice in cur_voices else [*cur_voices, voice]

        if (
            cur
            and same_chapter
            and len(next_voices) <= max_speakers
            and len(cur) < max_lines
            and (cur_chars + txt_len) <= max_chars
        ):
            cur.append(ln)
            cur_voices = next_voices
            cur_chars += txt_len
        else:
            if cur:
                groups.append(cur)
            cur = [ln]
            cur_voices = [voice]
            cur_chars = txt_len

    if cur:
        groups.append(cur)
    return groups


def _format_eta(completed: int, total: int, elapsed_s: float) -> str:
    """估算平均单句耗时与预计剩余时间。"""
    if completed <= 0 or completed >= total or elapsed_s <= 0:
        return ""
    avg = elapsed_s / completed
    rem = int(round(avg * (total - completed)))
    if rem < 60:
        eta_str = f"约 {rem} 秒"
    elif rem < 3600:
        eta_str = f"约 {rem // 60} 分 {rem % 60} 秒"
    else:
        eta_str = f"约 {rem // 3600} 小时 {(rem % 3600) // 60} 分"
    return f"{avg:.1f}s/句，预计剩余 {eta_str}；"


def group_lines_for_same_speaker(
    lines: list[dict[str, Any]],
    *,
    max_chars: int = 240,
    max_lines: int = 6,
    narrator_max_chars: int = 360,
    narrator_max_lines: int = 10,
    relax_style: bool = False,
) -> list[list[dict[str, Any]]]:
    """将同章且编号严格相邻的同角色连句合并（不跨越场景切换停顿），减少 TTS 请求次数。"""
    groups: list[list[dict[str, Any]]] = []
    cur: list[dict[str, Any]] = []
    cur_chars = 0

    for ln in lines:
        txt_len = len((ln.get("tts_text") or "").strip())
        if cur:
            prev = cur[-1]
            same_chapter = prev["chapter_id"] == ln["chapter_id"]
            contiguous = int(ln.get("line_index", -1)) == int(prev.get("line_index", -1)) + 1
            no_scene_break = int(prev.get("pause_after_ms") or 0) < 900
            same_voice = (prev.get("voice_id") or "Charon").strip() == (ln.get("voice_id") or "Charon").strip()
            same_thought = bool(prev.get("is_thought")) == bool(ln.get("is_thought"))
            prev_int = int(prev.get("emotion_intensity") or 0)
            ln_int = int(ln.get("emotion_intensity") or 0)
            same_intensity = (prev_int == ln_int) and prev_int < 2
            both_narrator = (
                (prev.get("speaker_name") or "").strip() == "旁白"
                and (ln.get("speaker_name") or "").strip() == "旁白"
            )
            same_style = both_narrator or relax_style or (
                (prev.get("style") or "").strip().lower() == (ln.get("style") or "").strip().lower()
            )
            same_prompt = (prev.get("voice_prompt") or "").strip() == (ln.get("voice_prompt") or "").strip()
            no_divider = not is_non_speech_divider(prev.get("tts_text") or "") and not is_non_speech_divider(ln.get("tts_text") or "")
            limit_lines = narrator_max_lines if both_narrator else max_lines
            limit_chars = narrator_max_chars if both_narrator else max_chars
            can_merge = (
                same_chapter
                and contiguous
                and no_scene_break
                and no_divider
                and same_voice
                and same_thought
                and same_intensity
                and same_style
                and same_prompt
                and len(cur) < limit_lines
                and (cur_chars + txt_len) <= limit_chars
            )
        else:
            can_merge = False

        if can_merge:
            cur.append(ln)
            cur_chars += txt_len
        else:
            if cur:
                groups.append(cur)
            cur = [ln]
            cur_chars = txt_len

    if cur:
        groups.append(cur)
    return groups


def order_batches_by_voice_per_chapter(
    batches: list[list[dict[str, Any]]],
) -> list[list[dict[str, Any]]]:
    """在保持章节顺序不变的前提下，将章内单角色批次按音色聚类执行。

    这样 Drama 3 等本地引擎可连续命中同一参考音的 prefill 缓存与 GPU 专家缓存，
    且不影响最终按 line_index 顺序拼装与导出。
    """
    if len(batches) <= 1:
        return batches

    chapter_order: list[str] = []
    by_chapter: dict[str, list[list[dict[str, Any]]]] = {}
    for batch in batches:
        if not batch:
            continue
        ch_id = str(batch[0].get("chapter_id") or "")
        if ch_id not in by_chapter:
            chapter_order.append(ch_id)
            by_chapter[ch_id] = []
        by_chapter[ch_id].append(batch)

    ordered: list[list[dict[str, Any]]] = []
    for ch_id in chapter_order:
        ch_batches = by_chapter[ch_id]
        voice_order: list[tuple[str, str]] = []
        by_voice: dict[tuple[str, str], list[list[dict[str, Any]]]] = {}
        for batch in ch_batches:
            first = batch[0]
            key = (
                (first.get("voice_id") or "Charon").strip(),
                (first.get("voice_prompt") or "").strip(),
            )
            if key not in by_voice:
                voice_order.append(key)
                by_voice[key] = []
            by_voice[key].append(batch)

        # 优先合成出现频次最高的音色（通常为旁白与主角），同频次按首次出现顺序
        voice_order.sort(key=lambda k: -len(by_voice[k]))
        for key in voice_order:
            ordered.extend(by_voice[key])

    return ordered


def _should_retry_qc(client: Any, warn: str) -> bool:
    """避免与已开启内部静音重试的引擎（如 Drama 3）重复进行静音重试。"""
    if not warn:
        return False
    if getattr(client, "handles_silence_retry", False) and "静音" in warn:
        return False
    return True


def _persist_group_audio(
    p_dir: Path,
    group: list[dict[str, Any]],
    wav_bytes: bytes,
    duration_ms: int,
    warn: str,
    *,
    split_per_line: bool = False,
) -> None:
    if split_per_line and len(group) > 1:
        sliced = split_batched_wav_by_lines(wav_bytes, group)
        if sliced and len(sliced) == len(group):
            for ln, (part_wav, part_dur) in zip(group, sliced):
                out_path = p_dir / "audio" / ln["chapter_id"] / f"{ln['id']}.wav"
                out_path.parent.mkdir(parents=True, exist_ok=True)
                out_path.write_bytes(part_wav)
                db.update_script_line(
                    ln["id"],
                    audio_path=str(out_path),
                    duration_ms=part_dur,
                    synth_status="done",
                    qc_warning=warn,
                )
            return

    first = group[0]
    out_path = p_dir / "audio" / first["chapter_id"] / f"{first['id']}.wav"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(normalize_wav_bytes(wav_bytes))
    db.update_script_line(
        first["id"],
        audio_path=str(out_path),
        duration_ms=duration_ms,
        synth_status="done",
        qc_warning=warn,
    )
    for rest in group[1:]:
        db.update_script_line(
            rest["id"],
            audio_path=str(out_path),
            duration_ms=0,
            synth_status="done",
            qc_warning=warn,
        )


async def synthesize_project_chapters(
    project_id: str,
    *,
    chapter_ids: list[str] | None = None,
    only_pending_or_warnings: bool = True,
    progress_cb: ProgressCallback | None = None,
    cancel_event: asyncio.Event | None = None,
) -> dict[str, Any]:
    project = db.get_project(project_id)
    if not project:
        raise ValueError(f"项目不存在: {project_id}")

    cfg = db.get_all_settings()
    client, concurrency = build_tts_client_from_settings()
    provider = str(cfg.get("tts_provider", "")).strip().lower()
    intensity_enabled = str(cfg.get("emotion_intensity_enabled", "true")).strip().lower() in ("1", "true", "yes", "on")
    voice_qc_enabled, voice_qc_threshold, voice_qc_max_retries = _voice_qc_config(cfg)
    if provider == "drama3":
        multi_speaker_enabled = str(cfg.get("drama3_multi_speaker", "false")).strip().lower() in ("1", "true", "yes", "on")
    else:
        multi_speaker_enabled = str(cfg.get("tts_multi_speaker", "true")).strip().lower() in ("1", "true", "yes", "on")
    use_multi_speaker = multi_speaker_enabled and hasattr(client, "synthesize_multi_speaker")
    all_chapters = db.list_chapters(project_id, include_raw=False)
    if chapter_ids:
        target_set = set(chapter_ids)
        chapters = [c for c in all_chapters if c["id"] in target_set]
    else:
        chapters = all_chapters

    target_lines: list[dict[str, Any]] = []
    for ch in chapters:
        lines = db.list_chapter_lines(ch["id"])
        for ln in lines:
            audio_exists = bool(ln.get("audio_path")) and Path(ln["audio_path"]).exists()
            if only_pending_or_warnings:
                needs_synth = (
                    ln["synth_status"] != "done"
                    or not audio_exists
                    or bool(ln.get("qc_warning"))
                )
            else:
                needs_synth = True
            if needs_synth:
                target_lines.append(ln)

    if not target_lines:
        for ch in chapters:
            db.refresh_chapter_synth_status(ch["id"])
        return {"total_lines": 0, "done": 0, "warnings": 0, "errors": 0}

    sem = asyncio.Semaphore(concurrency)
    p_dir = db.project_dir(project_id)
    total = len(target_lines)
    completed = 0
    warnings_cnt = 0
    errors_cnt = 0
    started_at = time.monotonic()
    multi_speaker_supported = use_multi_speaker

    max_speakers = max(2, int(getattr(client, "max_multi_speaker_voices", 2)))
    batch_max_chars = 320 if provider == "drama3" else 850
    batch_max_lines = 4 if provider == "drama3" else 12
    same_speaker_max_chars = 240 if provider == "drama3" else 260
    narrator_max_chars = 360 if provider == "drama3" else 420
    if use_multi_speaker:
        batches = group_lines_for_multi_speaker(
            target_lines,
            max_chars=batch_max_chars,
            max_lines=batch_max_lines,
            max_speakers=max_speakers,
        )
    else:
        batches = group_lines_for_same_speaker(
            target_lines,
            max_chars=same_speaker_max_chars,
            max_lines=6,
            narrator_max_chars=narrator_max_chars,
            narrator_max_lines=10,
            relax_style=True,
        )
        batches = order_batches_by_voice_per_chapter(batches)
    if use_multi_speaker and len(batches) < total:
        mode_hint = f"，已启用多角色打包（{len(batches)} 次请求）"
    elif not use_multi_speaker and len(batches) < total:
        mode_hint = f"，已按音色分组并合并同角色连句（{len(batches)} 次请求，自动切分逐句试听）"
    elif not use_multi_speaker and len(batches) > 1:
        mode_hint = f"，已按音色分组合成（{len(batches)} 次请求）"
    else:
        mode_hint = ""
    await _emit(progress_cb, 0, total, f"开始批量配音合成（共 {total} 句，并发 {concurrency}{mode_hint}）...")

    async def _emit_progress() -> None:
        eta_hint = _format_eta(completed, total, time.monotonic() - started_at)
        await _emit(
            progress_cb,
            completed,
            total,
            f"合成进度 {completed}/{total}（{eta_hint}异常提示 {warnings_cnt}，失败 {errors_cnt}）",
        )

    def _effective_style(ln: dict[str, Any]) -> str:
        return ln.get("style", "")

    def _effective_intensity(ln: dict[str, Any]) -> int:
        if not intensity_enabled:
            return 0
        return max(0, min(2, int(ln.get("emotion_intensity") or 0)))

    async def _call_synth_line(
        *,
        text: str,
        voice_id: str,
        style: str,
        voice_prompt: str,
        seed_offset: int = 0,
        emotion_intensity: int = 0,
        emotion_zh: str = "",
        is_narrator: bool = False,
        pause_after_ms: int = 800,
        drift_retry_level: int = 0,
    ) -> bytes:
        spoken = normalize_tts_for_speech(text)
        if is_non_speech_divider(text) or not spoken:
            return _make_silence_wav_bytes(max(600, min(1500, pause_after_ms)))
        max_seg_chars = 380 if provider == "drama3" else 450
        segments = split_long_tts_text(spoken, max_chars=max_seg_chars)

        async def _invoke(seg_text: str) -> bytes:
            kwargs: dict[str, Any] = {
                "text": seg_text,
                "voice_id": voice_id,
                "style": style,
                "voice_prompt": voice_prompt,
            }
            if seed_offset and getattr(client, "supports_seed_offset", False):
                kwargs["seed_offset"] = seed_offset
            if getattr(client, "supports_emotion_intensity", False):
                kwargs["emotion_intensity"] = emotion_intensity
                kwargs["emotion_zh"] = emotion_zh
                kwargs["is_narrator"] = is_narrator
            if drift_retry_level and getattr(client, "supports_drift_retry", False):
                kwargs["drift_retry_level"] = drift_retry_level
            return await client.synthesize_line(**kwargs)

        if len(segments) <= 1:
            return await _invoke(spoken)
        part_wavs = [await _invoke(seg) for seg in segments]
        return concat_wav_bytes(part_wavs, pause_ms=120)

    async def synth_single_locked(ln: dict[str, Any]) -> None:
        nonlocal completed, warnings_cnt, errors_cnt
        if cancel_event and cancel_event.is_set():
            return
        async with sem:
            if cancel_event and cancel_event.is_set():
                return
            voice_id = ln.get("voice_id") or "Charon"
            eff_style = _effective_style(ln)
            is_narrator = (ln.get("speaker_name") or "").strip() == "旁白"
            eff_int = _effective_intensity(ln)
            eff_emo_zh = (ln.get("emotion_zh") or "").strip()
            try:
                t_line = time.monotonic()
                is_divider = is_non_speech_divider(ln["tts_text"])
                pause_hint = int(ln.get("pause_after_ms") or 800)
                wav_bytes = await _call_synth_line(
                    text=ln["tts_text"],
                    voice_id=voice_id,
                    style=eff_style,
                    voice_prompt=ln.get("voice_prompt", ""),
                    emotion_intensity=eff_int,
                    emotion_zh=eff_emo_zh,
                    is_narrator=is_narrator,
                    pause_after_ms=pause_hint,
                )
                if is_divider:
                    duration_ms, warn = max(600, min(1500, pause_hint)), ""
                    sim: float | None = None
                else:
                    duration_ms, warn = check_audio_qc(wav_bytes, ln["tts_text"])
                    did_acoustic_retry = False
                    # 若声学 QC 触发异常（如漏读/截断；已内置静音重试的引擎跳过静音重录），自动换 seed 补录 1 次
                    if _should_retry_qc(client, warn):
                        did_acoustic_retry = True
                        logger.warning("单句 QC 异常触发补录 line=%s speaker=%s warn=%s", ln["id"], ln.get("speaker_name"), warn)
                        retry_bytes = await _call_synth_line(
                            text=ln["tts_text"],
                            voice_id=voice_id,
                            style=eff_style,
                            voice_prompt=ln.get("voice_prompt", ""),
                            seed_offset=1,
                            emotion_intensity=eff_int,
                            emotion_zh=eff_emo_zh,
                            is_narrator=is_narrator,
                            pause_after_ms=pause_hint,
                        )
                        r_dur, r_warn = check_audio_qc(retry_bytes, ln["tts_text"])
                        if not r_warn or r_dur > duration_ms:
                            wav_bytes, duration_ms, warn = retry_bytes, r_dur, r_warn

                    sim = await _score_voice_similarity(wav_bytes, voice_id, voice_qc_enabled)
                    if voice_qc_enabled and sim is not None:
                        async def _retry_single(r_text: str, r_seed: int, r_drift_lvl: int) -> bytes:
                            return await _call_synth_line(
                                text=r_text,
                                voice_id=voice_id,
                                style=eff_style,
                                voice_prompt=ln.get("voice_prompt", ""),
                                seed_offset=r_seed,
                                emotion_intensity=eff_int,
                                emotion_zh=eff_emo_zh,
                                is_narrator=is_narrator,
                                pause_after_ms=pause_hint,
                                drift_retry_level=r_drift_lvl,
                            )

                        wav_bytes, duration_ms, warn, sim, _ = await _run_drift_rescue(
                            orig_text=ln["tts_text"],
                            voice_id=voice_id,
                            speaker_name=str(ln.get("speaker_name") or "旁白"),
                            line_id=str(ln["id"]),
                            initial_wav=wav_bytes,
                            initial_dur=duration_ms,
                            initial_warn=warn,
                            initial_sim=sim,
                            threshold=voice_qc_threshold,
                            max_retries=voice_qc_max_retries,
                            seed_base=1 if did_acoustic_retry else 0,
                            synth_attempt=_retry_single,
                        )

                _persist_group_audio(p_dir, [ln], wav_bytes, duration_ms, warn)
                logger.info(
                    "合成完成 [%d/%d] 角色=%s 强度=%d 音频=%.1fs 耗时=%.1fs%s%s",
                    completed + 1,
                    total,
                    ln.get("speaker_name") or "旁白",
                    eff_int,
                    duration_ms / 1000.0,
                    time.monotonic() - t_line,
                    f" sim={sim:.2f}" if sim is not None else "",
                    f" warn={warn}" if warn else "",
                )
                if warn:
                    warnings_cnt += 1
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                errors_cnt += 1
                logger.warning("单句合成失败 line=%s voice=%s: %s", ln["id"], voice_id, exc)
                db.update_script_line(
                    ln["id"],
                    synth_status="error",
                    qc_warning=f"合成失败: {str(exc)[:120]}",
                )
            finally:
                completed += 1
                if not (cancel_event and cancel_event.is_set()):
                    await _emit_progress()

    async def synth_same_speaker_group_locked(group: list[dict[str, Any]]) -> None:
        nonlocal completed, warnings_cnt
        if cancel_event and cancel_event.is_set():
            return
        first = group[0]
        voice_id = first.get("voice_id") or "Charon"
        eff_style = next((s for ln in group if (s := _effective_style(ln).strip())), "")
        is_narrator = (first.get("speaker_name") or "").strip() == "旁白"
        eff_int = max(_effective_intensity(ln) for ln in group)
        eff_emo_zh = next((e for ln in group if (e := (ln.get("emotion_zh") or "").strip())), "")
        joiner = " <short pause> " if provider == "drama3" else "\n"
        combined_text = joiner.join((ln.get("tts_text") or "").strip() for ln in group if (ln.get("tts_text") or "").strip())
        fallback_needed = False
        async with sem:
            if cancel_event and cancel_event.is_set():
                return
            try:
                wav_bytes = await _call_synth_line(
                    text=combined_text,
                    voice_id=voice_id,
                    style=eff_style,
                    voice_prompt=first.get("voice_prompt", ""),
                    emotion_intensity=eff_int,
                    emotion_zh=eff_emo_zh,
                    is_narrator=is_narrator,
                )
                duration_ms, warn = check_audio_qc(wav_bytes, combined_text)
                if _should_retry_qc(client, warn):
                    retry_bytes = await _call_synth_line(
                        text=combined_text,
                        voice_id=voice_id,
                        style=eff_style,
                        voice_prompt=first.get("voice_prompt", ""),
                        seed_offset=1,
                        emotion_intensity=eff_int,
                        emotion_zh=eff_emo_zh,
                        is_narrator=is_narrator,
                    )
                    r_dur, r_warn = check_audio_qc(retry_bytes, combined_text)
                    if not r_warn or r_dur > duration_ms:
                        wav_bytes, duration_ms, warn = retry_bytes, r_dur, r_warn

                if voice_qc_enabled and len(group) > 1:
                    sliced = split_batched_wav_by_lines(wav_bytes, group)
                    if sliced and len(sliced) == len(group):
                        group_warns = 0
                        for ln, (part_wav, part_dur) in zip(group, sliced):
                            part_sim = await _score_voice_similarity(part_wav, voice_id, True)
                            part_warn = warn
                            if part_sim is not None and part_sim < voice_qc_threshold:
                                ln_style = _effective_style(ln)
                                ln_int = _effective_intensity(ln)
                                ln_emo_zh = (ln.get("emotion_zh") or "").strip()
                                ln_pause = int(ln.get("pause_after_ms") or 800)

                                async def _rescue_sliced(
                                    r_text: str,
                                    r_seed: int,
                                    r_drift_lvl: int,
                                    _ln: dict[str, Any] = ln,
                                    _st: str = ln_style,
                                    _in: int = ln_int,
                                    _ez: str = ln_emo_zh,
                                    _ps: int = ln_pause,
                                ) -> bytes:
                                    return await _call_synth_line(
                                        text=r_text,
                                        voice_id=voice_id,
                                        style=_st,
                                        voice_prompt=_ln.get("voice_prompt", ""),
                                        seed_offset=r_seed,
                                        emotion_intensity=_in,
                                        emotion_zh=_ez,
                                        is_narrator=is_narrator,
                                        pause_after_ms=_ps,
                                        drift_retry_level=r_drift_lvl,
                                    )

                                part_wav, part_dur, part_warn, part_sim, _ = await _run_drift_rescue(
                                    orig_text=ln["tts_text"],
                                    voice_id=voice_id,
                                    speaker_name=str(ln.get("speaker_name") or "旁白"),
                                    line_id=str(ln["id"]),
                                    initial_wav=part_wav,
                                    initial_dur=part_dur,
                                    initial_warn=part_warn,
                                    initial_sim=part_sim,
                                    threshold=voice_qc_threshold,
                                    max_retries=voice_qc_max_retries,
                                    seed_base=0,
                                    synth_attempt=_rescue_sliced,
                                )
                                part_wav = normalize_wav_bytes(part_wav)
                            out_path = p_dir / "audio" / ln["chapter_id"] / f"{ln['id']}.wav"
                            out_path.parent.mkdir(parents=True, exist_ok=True)
                            out_path.write_bytes(part_wav)
                            db.update_script_line(
                                ln["id"],
                                audio_path=str(out_path),
                                duration_ms=part_dur,
                                synth_status="done",
                                qc_warning=part_warn,
                            )
                            if part_warn:
                                group_warns += 1
                        warnings_cnt += group_warns
                        completed += len(group)
                        await _emit_progress()
                        return
                    # 无法切分时，对整段做声纹检查；若漂移则回退逐句合成以逐句强锁
                    whole_sim = await _score_voice_similarity(wav_bytes, voice_id, True)
                    if whole_sim is not None and whole_sim < voice_qc_threshold:
                        logger.warning(
                            "同角色合并段声纹漂移 (sim=%.3f<%.2f)，拆回逐句强锁合成 (%d 句)",
                            whole_sim,
                            voice_qc_threshold,
                            len(group),
                        )
                        fallback_needed = True
                    else:
                        _persist_group_audio(p_dir, group, wav_bytes, duration_ms, warn, split_per_line=True)
                        if warn:
                            warnings_cnt += len(group)
                        completed += len(group)
                        await _emit_progress()
                        return
                else:
                    _persist_group_audio(p_dir, group, wav_bytes, duration_ms, warn, split_per_line=True)
                    if warn:
                        warnings_cnt += len(group)
                    completed += len(group)
                    await _emit_progress()
                    return
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("同角色短句合并合成失败，自动回退逐句合成 (%d 句): %s", len(group), exc)
                fallback_needed = True

        if fallback_needed:
            for ln in group:
                await synth_single_locked(ln)

    async def worker_batch(batch: list[dict[str, Any]]) -> None:
        nonlocal completed, warnings_cnt, multi_speaker_supported
        if cancel_event and cancel_event.is_set():
            return

        distinct_voices = list(dict.fromkeys((ln.get("voice_id") or "Charon").strip() for ln in batch))
        if not (multi_speaker_supported and len(batch) >= 2 and 2 <= len(distinct_voices) <= max_speakers):
            if len(batch) >= 2 and len(distinct_voices) == 1:
                await synth_same_speaker_group_locked(batch)
            else:
                for ln in batch:
                    await synth_single_locked(ln)
            return

        voice_to_label = {vid: f"S{idx + 1}" for idx, vid in enumerate(distinct_voices)}
        speaker_voices = {f"S{idx + 1}": vid for idx, vid in enumerate(distinct_voices)}
        turns = [
            (voice_to_label[(ln.get("voice_id") or "Charon").strip()], normalize_tts_for_speech(ln["tts_text"]))
            for ln in batch
        ]
        combined_text = " ".join((ln.get("tts_text") or "").strip() for ln in batch)

        fallback_needed = False
        async with sem:
            if cancel_event and cancel_event.is_set():
                return
            try:
                wav_bytes = await client.synthesize_multi_speaker(
                    turns=turns,
                    speaker_voices=speaker_voices,
                )
                duration_ms, warn = check_audio_qc(wav_bytes, combined_text)
                _persist_group_audio(
                    p_dir,
                    batch,
                    wav_bytes,
                    duration_ms,
                    warn,
                    split_per_line=(provider == "drama3"),
                )
                if warn:
                    warnings_cnt += len(batch)
                completed += len(batch)
                await _emit_progress()
                return
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                msg_low = str(exc).lower()
                logger.warning("多角色打包合成失败，自动回退逐句合成 (%d 句): %s", len(batch), exc)
                if any(k in msg_low for k in ("multispeaker", "multi_speaker", "speakervoice", "unsupported", "http 400")):
                    multi_speaker_supported = False
                fallback_needed = True

        if fallback_needed:
            for ln in batch:
                await synth_single_locked(ln)

    await asyncio.gather(*(worker_batch(b) for b in batches))
    for ch in chapters:
        db.refresh_chapter_synth_status(ch["id"])

    return {
        "total_lines": total,
        "done": completed - errors_cnt,
        "warnings": warnings_cnt,
        "errors": errors_cnt,
    }
