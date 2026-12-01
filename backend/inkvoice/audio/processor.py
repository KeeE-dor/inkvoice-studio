"""纯 Python 16-bit PCM 音频裁剪与智能节奏拼接引擎（兼容 Python 3.13+，无 audioop 依赖）。"""

from __future__ import annotations

import array
import io
import math
import subprocess
import wave
from pathlib import Path
from typing import Any

import imageio_ffmpeg

TARGET_SAMPLE_RATE = 24000
TARGET_SPEECH_RMS = 4125.0
PEAK_LIMIT = 30145.0
INNER_THOUGHT_FILTER = (
    "apad=pad_dur=0.22,"
    "highpass=f=170,lowpass=f=5600,"
    "aecho=0.85:0.82:38|72|115:0.22|0.14|0.08,"
    "volume=-1.5dB"
)


def _resample_pcm_mono16(samples: array.array, src_rate: int, dst_rate: int) -> array.array:
    if src_rate == dst_rate or not samples:
        return samples
    ratio = src_rate / dst_rate
    out_len = max(1, int(len(samples) / ratio))
    out = array.array("h")
    n = len(samples)
    for i in range(out_len):
        pos = i * ratio
        idx = int(pos)
        frac = pos - idx
        s0 = samples[idx]
        s1 = samples[idx + 1] if idx + 1 < n else s0
        out.append(int(s0 + (s1 - s0) * frac))
    return out


def normalize_pcm_rms(
    samples: array.array,
    *,
    target_rms: float = TARGET_SPEECH_RMS,
    silence_threshold: int = 220,
    min_gain: float = 0.25,
    max_gain: float = 6.0,
    peak_limit: float = PEAK_LIMIT,
) -> array.array:
    """按有声段均方根（RMS）将单句音频响度拉齐到统一目标电平，并防止削波破音。"""
    if not samples:
        return samples
    active = [s for s in samples if abs(s) >= silence_threshold]
    basis = active if len(active) >= 10 else samples
    active_rms = math.sqrt(sum(s * s for s in basis) / len(basis))
    if active_rms < 35.0:
        return samples

    gain = max(min_gain, min(max_gain, target_rms / active_rms))
    max_abs = max(abs(s) for s in samples)
    if max_abs > 0 and max_abs * gain > peak_limit:
        gain = min(gain, peak_limit / max_abs)

    if abs(gain - 1.0) < 0.03:
        return samples

    out = array.array("h")
    for s in samples:
        scaled = int(round(s * gain))
        if scaled > 32767:
            scaled = 32767
        elif scaled < -32768:
            scaled = -32768
        out.append(scaled)
    return out


def normalize_wav_bytes(
    wav_bytes: bytes,
    *,
    target_rms: float = TARGET_SPEECH_RMS,
) -> bytes:
    """对内存中的 16-bit WAV 音频执行峰值安全响度均衡，保持原始采样率与声道数不变。"""
    try:
        with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
            nchannels = wf.getnchannels()
            sampwidth = wf.getsampwidth()
            framerate = wf.getframerate()
            nframes = wf.getnframes()
            if sampwidth != 2 or nframes == 0:
                return wav_bytes
            pcm = wf.readframes(nframes)
    except Exception:
        return wav_bytes

    samples = array.array("h")
    samples.frombytes(pcm)
    normalized = normalize_pcm_rms(samples, target_rms=target_rms)
    if normalized is samples:
        return wav_bytes

    buf = io.BytesIO()
    with wave.open(buf, "wb") as out_wf:
        out_wf.setnchannels(nchannels)
        out_wf.setsampwidth(sampwidth)
        out_wf.setframerate(framerate)
        out_wf.writeframes(normalized.tobytes())
    return buf.getvalue()


def apply_edge_fade(
    samples: array.array,
    *,
    sample_rate: int = TARGET_SAMPLE_RATE,
    fade_ms: int = 15,
) -> array.array:
    """在音频首尾施加极短淡入淡出，消除拼接边界的零点跳变咔哒声。"""
    n = len(samples)
    fade_len = min(n // 4, int(sample_rate * max(0, fade_ms) / 1000))
    if fade_len <= 1:
        return samples
    out = array.array("h", samples)
    for i in range(fade_len):
        gain = i / fade_len
        out[i] = int(round(out[i] * gain))
        out[n - 1 - i] = int(round(out[n - 1 - i] * gain))
    return out


def load_and_trim_wav(
    wav_path: Path,
    *,
    silence_threshold: int = 220,
    keep_pad_ms: int = 55,
    target_rate: int = TARGET_SAMPLE_RATE,
    normalize_loudness: bool = True,
) -> tuple[bytes, int]:
    """读取单句 WAV，转 24kHz 单声道 16-bit PCM 并温和裁剪首尾过长静音。"""
    raw = wav_path.read_bytes()
    with wave.open(io.BytesIO(raw), "rb") as wf:
        rate = wf.getframerate()
        channels = wf.getnchannels()
        sampwidth = wf.getsampwidth()
        pcm = wf.readframes(wf.getnframes())

    if sampwidth != 2 or not pcm:
        return b"", 0

    samples = array.array("h")
    samples.frombytes(pcm)
    if channels > 1:
        mono = array.array("h")
        for i in range(0, len(samples), channels):
            mono.append(int(sum(samples[i : i + channels]) / channels))
        samples = mono

    if rate != target_rate:
        samples = _resample_pcm_mono16(samples, rate, target_rate)

    n = len(samples)
    if n == 0:
        return b"", 0

    start = 0
    while start < n and abs(samples[start]) < silence_threshold:
        start += 1
    end = n - 1
    while end > start and abs(samples[end]) < silence_threshold:
        end -= 1

    if start >= end:
        return b"", 0

    pad = int(target_rate * keep_pad_ms / 1000)
    trim_start = max(0, start - pad)
    trim_end = min(n, end + 1 + pad)
    trimmed = samples[trim_start:trim_end]
    if normalize_loudness:
        trimmed = normalize_pcm_rms(trimmed, silence_threshold=silence_threshold)
    trimmed = apply_edge_fade(trimmed, sample_rate=target_rate, fade_ms=15)
    duration_ms = int((len(trimmed) / target_rate) * 1000)
    return trimmed.tobytes(), duration_ms


def _silence_bytes(ms: int, sample_rate: int = TARGET_SAMPLE_RATE) -> bytes:
    if ms <= 0:
        return b""
    frames = int(sample_rate * ms / 1000)
    return b"\x00\x00" * frames


def compute_contextual_pause_ms(
    prev_line: dict[str, Any] | None,
    cur_line: dict[str, Any],
    next_line: dict[str, Any] | None,
) -> int:
    """根据角色切换与台词结尾计算自然的句间停顿时长。"""
    base = int(cur_line.get("pause_after_ms") or 320)
    if next_line is None:
        return max(base, 650)
    if base >= 900:
        return min(base, 1500)

    cur_spk = cur_line.get("speaker_name", "")
    next_spk = next_line.get("speaker_name", "")
    if cur_spk == next_spk:
        return max(120, min(base, 260))
    if cur_spk == "旁白" or next_spk == "旁白":
        return max(260, min(base, 550))
    return max(220, min(base, 480))


def concat_wav_bytes(chunks: list[bytes], *, pause_ms: int = 120) -> bytes:
    """将多段 16-bit WAV 音频平滑拼接为单个 WAV（用于超长句拆句合成后回拼）。"""
    valid = [c for c in chunks if c]
    if not valid:
        return b""
    if len(valid) == 1:
        return valid[0]

    target_rate = TARGET_SAMPLE_RATE
    pcm_parts: list[bytes] = []
    for c in valid:
        try:
            with wave.open(io.BytesIO(c), "rb") as wf:
                rate = wf.getframerate()
                ch = wf.getnchannels()
                sw = wf.getsampwidth()
                pcm = wf.readframes(wf.getnframes())
        except Exception:
            continue
        if sw != 2 or not pcm:
            continue
        samples = array.array("h")
        samples.frombytes(pcm)
        if ch > 1:
            mono = array.array("h")
            for i in range(0, len(samples), ch):
                mono.append(int(sum(samples[i : i + ch]) / ch))
            samples = mono
        if rate != target_rate:
            samples = _resample_pcm_mono16(samples, rate, target_rate)
        samples = apply_edge_fade(samples, sample_rate=target_rate, fade_ms=10)
        pcm_parts.append(samples.tobytes())

    if not pcm_parts:
        return valid[0]

    sil = _silence_bytes(pause_ms, target_rate)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as out_wf:
        out_wf.setnchannels(1)
        out_wf.setsampwidth(2)
        out_wf.setframerate(target_rate)
        for idx, part in enumerate(pcm_parts):
            if idx > 0 and sil:
                out_wf.writeframes(sil)
            out_wf.writeframes(part)
    return buf.getvalue()


def split_batched_wav_by_lines(
    wav_bytes: bytes,
    lines: list[dict[str, Any]],
) -> list[tuple[bytes, int]] | None:
    """将合并合成的整段 WAV 按文本比例附近的静音谷底切分为逐句独立 WAV，确保试听 1:1 对应单句。"""
    if len(lines) <= 1 or not wav_bytes:
        return None
    try:
        with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
            nchannels = wf.getnchannels()
            sampwidth = wf.getsampwidth()
            rate = wf.getframerate()
            pcm = wf.readframes(wf.getnframes())
    except Exception:
        return None
    if sampwidth != 2 or rate <= 0 or not pcm:
        return None

    samples = array.array("h")
    samples.frombytes(pcm)
    if nchannels > 1:
        mono = array.array("h")
        for i in range(0, len(samples), nchannels):
            mono.append(int(sum(samples[i : i + nchannels]) / nchannels))
        samples = mono

    total = len(samples)
    min_seg = max(1, int(rate * 0.12))
    if total < len(lines) * min_seg:
        return None

    import re as _re

    weights: list[int] = []
    for ln in lines:
        clean = _re.sub(r"<[^<>]+>", "", str(ln.get("tts_text") or "")).strip()
        weights.append(max(2, len(clean)))
    total_w = sum(weights)

    step = max(1, int(rate * 0.01))
    win_half = max(1, int(rate * 0.015))
    search_radius = max(min_seg, int(total * 0.25))

    cuts: list[int] = [0]
    cum_w = 0
    for idx in range(len(lines) - 1):
        cum_w += weights[idx]
        target = int(total * cum_w / total_w)
        lo = max(cuts[-1] + min_seg, target - search_radius)
        hi = min(total - (len(lines) - 1 - idx) * min_seg, target + search_radius)
        if lo >= hi:
            cuts.append(max(cuts[-1] + min_seg, min(total - min_seg, target)))
            continue
        best_pos = (lo + hi) // 2
        best_energy = float("inf")
        for pos in range(lo, hi + 1, step):
            w0 = max(0, pos - win_half)
            w1 = min(total, pos + win_half)
            seg = samples[w0:w1]
            if not seg:
                continue
            energy = sum(abs(x) for x in seg) / len(seg)
            if energy < best_energy:
                best_energy = energy
                best_pos = pos
        cuts.append(best_pos)
    cuts.append(total)

    parts: list[tuple[bytes, int]] = []
    for idx in range(len(lines)):
        seg_samples = array.array("h", samples[cuts[idx] : cuts[idx + 1]])
        seg_samples = apply_edge_fade(seg_samples, sample_rate=rate, fade_ms=8)
        seg_samples = normalize_pcm_rms(seg_samples)
        buf = io.BytesIO()
        with wave.open(buf, "wb") as out_wf:
            out_wf.setnchannels(1)
            out_wf.setsampwidth(2)
            out_wf.setframerate(rate)
            out_wf.writeframes(seg_samples.tobytes())
        dur_ms = max(1, int((len(seg_samples) / rate) * 1000))
        parts.append((buf.getvalue(), dur_ms))
    return parts


def apply_inner_thought_sfx_wav(wav_bytes: bytes, *, sample_rate: int = TARGET_SAMPLE_RATE) -> bytes:
    """为角色心理独白叠加广播剧级轻度内心空间混响（无损后处理，失败时回退原声）。"""
    if not wav_bytes:
        return wav_bytes
    try:
        ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
        cmd = [
            ffmpeg_exe,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "wav",
            "-i",
            "pipe:0",
            "-af",
            INNER_THOUGHT_FILTER,
            "-ar",
            str(sample_rate),
            "-ac",
            "1",
            "-sample_fmt",
            "s16",
            "-f",
            "wav",
            "pipe:1",
        ]
        res = subprocess.run(cmd, input=wav_bytes, shell=False, capture_output=True, timeout=15)
        if res.returncode == 0 and res.stdout and res.stdout[:4] == b"RIFF":
            return res.stdout
    except Exception:
        pass
    return wav_bytes


def apply_inner_thought_sfx_pcm(pcm_bytes: bytes, *, sample_rate: int = TARGET_SAMPLE_RATE) -> tuple[bytes, int]:
    """对 16-bit 单声道 PCM 施加内心独白音效，返回 (新 PCM, 新时长 ms)。"""
    if not pcm_bytes:
        return pcm_bytes, 0
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm_bytes)
    processed_wav = apply_inner_thought_sfx_wav(buf.getvalue(), sample_rate=sample_rate)
    try:
        with wave.open(io.BytesIO(processed_wav), "rb") as wf:
            frames = wf.getnframes()
            rate = wf.getframerate() or sample_rate
            out_pcm = wf.readframes(frames)
            if out_pcm:
                samples = array.array("h")
                samples.frombytes(out_pcm)
                samples = apply_edge_fade(samples, sample_rate=rate, fade_ms=15)
                dur_ms = int((len(samples) / rate) * 1000)
                return samples.tobytes(), dur_ms
    except Exception:
        pass
    return pcm_bytes, int((len(pcm_bytes) / 2 / sample_rate) * 1000)


def assemble_chapter_wav(
    lines: list[dict[str, Any]],
    out_wav_path: Path,
    *,
    lead_in_ms: int = 450,
    sample_rate: int = TARGET_SAMPLE_RATE,
    apply_thought_sfx: bool = True,
) -> tuple[int, list[dict[str, Any]]]:
    """将一章已合成的所有台词 WAV 按上下文节奏拼接为完整章节 WAV，并返回精确时间轴。"""
    out_wav_path.parent.mkdir(parents=True, exist_ok=True)
    timeline: list[dict[str, Any]] = []
    cursor_ms = 0

    with wave.open(str(out_wav_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)

        lead = _silence_bytes(lead_in_ms, sample_rate)
        if lead:
            wf.writeframes(lead)
            cursor_ms += lead_in_ms

        seen_paths: set[str] = set()
        for i, ln in enumerate(lines):
            ap = ln.get("audio_path") or ""
            if not ap or ap in seen_paths or not Path(ap).exists():
                continue
            seen_paths.add(ap)
            pcm_bytes, dur_ms = load_and_trim_wav(Path(ap), target_rate=sample_rate)
            if not pcm_bytes or dur_ms <= 0:
                continue
            if apply_thought_sfx and bool(ln.get("is_thought")) and (ln.get("speaker_name") or "").strip() != "旁白":
                pcm_bytes, dur_ms = apply_inner_thought_sfx_pcm(pcm_bytes, sample_rate=sample_rate)

            # 若多句共享同一份 Multi-Speaker 音频，合并它们的字幕文本并取最后一句的停顿
            end_idx = i
            group_texts = [(ln.get("source_text") or ln.get("tts_text") or "").strip()]
            while end_idx + 1 < len(lines) and (lines[end_idx + 1].get("audio_path") or "") == ap:
                end_idx += 1
                txt = (lines[end_idx].get("source_text") or lines[end_idx].get("tts_text") or "").strip()
                if txt:
                    group_texts.append(txt)

            start_ms = cursor_ms
            wf.writeframes(pcm_bytes)
            cursor_ms += dur_ms
            end_ms = cursor_ms

            timeline.append(
                {
                    "line_id": ln["id"],
                    "speaker_name": ln["speaker_name"],
                    "text": " ".join(t for t in group_texts if t),
                    "start_ms": start_ms,
                    "end_ms": end_ms,
                }
            )

            last_ln = lines[end_idx]
            prev_ln = lines[i - 1] if i > 0 else None
            next_ln = lines[end_idx + 1] if end_idx + 1 < len(lines) else None
            pause_ms = compute_contextual_pause_ms(prev_ln, last_ln, next_ln)
            sil = _silence_bytes(pause_ms, sample_rate)
            if sil:
                wf.writeframes(sil)
                cursor_ms += pause_ms

    return cursor_ms, timeline
