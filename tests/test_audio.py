"""测试纯 Python PCM 音频裁剪、声学 QC、章节拼装及 ffmpeg 导出 MP3/M4B/LRC/SRT。"""

from __future__ import annotations

import io
import math
import struct
import wave
from pathlib import Path

import pytest

from inkvoice import db
from inkvoice.audio.exporter import export_project
from inkvoice.audio.processor import assemble_chapter_wav, load_and_trim_wav
from inkvoice.tts.synthesizer import check_audio_qc


def _make_sine_wav_bytes(duration_ms: int = 800, freq: float = 440.0, rate: int = 24000, amp: int = 8000) -> bytes:
    n_samples = int(rate * duration_ms / 1000)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        frames = bytearray()
        # 前后各加 100ms 静音，测试裁剪
        pad = int(rate * 0.1)
        for i in range(n_samples):
            if i < pad or i > n_samples - pad:
                val = 0
            else:
                val = int(amp * math.sin(2 * math.pi * freq * i / rate))
            frames.extend(struct.pack("<h", val))
        wf.writeframes(bytes(frames))
    return buf.getvalue()


def test_audio_qc_and_trim(tmp_path: Path):
    wav_bytes = _make_sine_wav_bytes(duration_ms=1000)
    dur, warn = check_audio_qc(wav_bytes, "这是一句正常长度的测试台词")
    assert 950 <= dur <= 1050
    assert warn == ""

    wav_path = tmp_path / "line1.wav"
    wav_path.write_bytes(wav_bytes)
    pcm, trimmed_dur = load_and_trim_wav(wav_path)
    assert pcm
    assert 750 <= trimmed_dur <= 950


@pytest.mark.asyncio
async def test_export_mp3_m4b_lrc_srt(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("INKVOICE_DATA_DIR", str(tmp_path / "data"))
    db.init_db()
    proj = db.create_project(title="测试有声书", author="测试作者")
    p_dir = db.project_dir(proj["id"])

    # 添加两章并挂载合成 WAV
    sf = db.add_source_file_with_chapters(
        proj["id"],
        "book.txt",
        "txt",
        str(p_dir / "sources" / "book.txt"),
        [
            {"volume_title": "卷一", "title": "第一章 起航", "raw_text": "风起云涌。"},
            {"volume_title": "卷一", "title": "第二章 归途", "raw_text": "月落乌啼。"},
        ],
    )
    assert sf["chapter_count"] == 2
    chapters = db.list_chapters(proj["id"])

    for ch in chapters:
        db.replace_chapter_lines(
            ch["id"],
            proj["id"],
            [
                {
                    "speaker_name": "旁白",
                    "source_text": ch["title"],
                    "tts_text": ch["title"],
                    "pause_after_ms": 300,
                }
            ],
        )
        line = db.list_chapter_lines(ch["id"])[0]
        wav_file = p_dir / "audio" / ch["id"] / f"{line['id']}.wav"
        wav_file.parent.mkdir(parents=True, exist_ok=True)
        wav_file.write_bytes(_make_sine_wav_bytes(700))
        db.update_script_line(line["id"], audio_path=str(wav_file), duration_ms=700, synth_status="done")

    # 直接测试章节拼装
    ch_wav = tmp_path / "ch1.wav"
    total_ms, timeline = assemble_chapter_wav(db.list_chapter_lines(chapters[0]["id"]), ch_wav)
    assert total_ms > 500
    assert len(timeline) == 1

    # 真实调用 imageio-ffmpeg 导出 MP3 / M4B / LRC / SRT
    exported = await export_project(
        proj["id"],
        formats=["mp3", "m4b", "lrc", "srt"],
        loudnorm=False,
    )
    exts = {f["ext"] for f in exported}
    assert {"mp3", "m4b", "lrc", "srt"}.issubset(exts)
    for f in exported:
        assert f["size_bytes"] > 0

    # 测试自定义分组导出（多章合并为一个文件）
    bundled = await export_project(
        proj["id"],
        formats=["mp3", "m4b", "lrc", "srt"],
        bundles=[{"name": "第一卷合集", "chapter_ids": [chapters[0]["id"], chapters[1]["id"]]}],
        loudnorm=False,
    )
    bundle_names = {f["filename"] for f in bundled}
    assert "01_第一卷合集.mp3" in bundle_names
    assert "01_第一卷合集.m4b" in bundle_names
    assert "01_第一卷合集.lrc" in bundle_names
    assert "01_第一卷合集.srt" in bundle_names


def _wav_rms_and_peak(wav_bytes: bytes) -> tuple[float, int]:
    import array as _arr

    with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
        pcm = wf.readframes(wf.getnframes())
    samples = _arr.array("h")
    samples.frombytes(pcm)
    active = [s for s in samples if abs(s) >= 220] or list(samples)
    rms = math.sqrt(sum(s * s for s in active) / len(active))
    peak = max(abs(s) for s in samples)
    return rms, peak


def _pcm_rms_and_peak(pcm_bytes: bytes) -> tuple[float, int]:
    import array as _arr

    samples = _arr.array("h")
    samples.frombytes(pcm_bytes)
    active = [s for s in samples if abs(s) >= 220] or list(samples)
    rms = math.sqrt(sum(s * s for s in active) / len(active))
    peak = max(abs(s) for s in samples)
    return rms, peak


def test_per_line_loudness_normalization_equalizes_quiet_and_loud_voices(tmp_path: Path):
    from inkvoice.audio.processor import normalize_wav_bytes

    quiet_wav = _make_sine_wav_bytes(duration_ms=800, amp=1200)
    loud_wav = _make_sine_wav_bytes(duration_ms=800, amp=22000)

    norm_quiet = normalize_wav_bytes(quiet_wav)
    norm_loud = normalize_wav_bytes(loud_wav)
    q_rms, q_peak = _wav_rms_and_peak(norm_quiet)
    l_rms, l_peak = _wav_rms_and_peak(norm_loud)
    assert abs(q_rms - l_rms) / max(q_rms, l_rms) < 0.15
    assert q_peak <= 31000
    assert l_peak <= 31000

    quiet_path = tmp_path / "quiet.wav"
    loud_path = tmp_path / "loud.wav"
    quiet_path.write_bytes(quiet_wav)
    loud_path.write_bytes(loud_wav)

    q_pcm, _ = load_and_trim_wav(quiet_path)
    l_pcm, _ = load_and_trim_wav(loud_path)
    q_trim_rms, q_trim_peak = _pcm_rms_and_peak(q_pcm)
    l_trim_rms, l_trim_peak = _pcm_rms_and_peak(l_pcm)
    assert abs(q_trim_rms - l_trim_rms) / max(q_trim_rms, l_trim_rms) < 0.15
    assert q_trim_peak <= 31000
    assert l_trim_peak <= 31000

    # 首尾 15ms 淡入淡出应使首采样与尾采样平滑归零，避免拼接爆音
    import array as _arr
    s_q = _arr.array("h")
    s_q.frombytes(q_pcm)
    assert s_q[0] == 0
    assert s_q[-1] == 0


def test_scene_break_pause_preserved_and_concat_wav():
    from inkvoice.audio.processor import compute_contextual_pause_ms, concat_wav_bytes

    pause = compute_contextual_pause_ms(
        None,
        {"speaker_name": "旁白", "pause_after_ms": 1200},
        {"speaker_name": "旁白"},
    )
    assert pause == 1200

    w1 = _make_sine_wav_bytes(duration_ms=300)
    w2 = _make_sine_wav_bytes(duration_ms=300)
    merged = concat_wav_bytes([w1, w2], pause_ms=100)
    assert merged[:4] == b"RIFF"
    with wave.open(io.BytesIO(merged), "rb") as wf:
        dur_ms = int((wf.getnframes() / wf.getframerate()) * 1000)
    assert dur_ms >= 650


def test_same_speaker_merging_and_voice_batch_ordering():
    from inkvoice.tts.synthesizer import (
        group_lines_for_same_speaker,
        order_batches_by_voice_per_chapter,
    )

    lines = [
        {"id": "l1", "chapter_id": "ch1", "line_index": 0, "speaker_name": "旁白", "voice_id": "v_nar", "tts_text": "第一句旁白。", "style": "平静", "pause_after_ms": 300},
        {"id": "l2", "chapter_id": "ch1", "line_index": 1, "speaker_name": "旁白", "voice_id": "v_nar", "tts_text": "第二句旁白。", "style": "低沉", "pause_after_ms": 1100},
        # l2 有 1100ms 场景切换停顿，不能与 l3 合并
        {"id": "l3", "chapter_id": "ch1", "line_index": 2, "speaker_name": "旁白", "voice_id": "v_nar", "tts_text": "场景切换后的旁白。", "style": "平静", "pause_after_ms": 300},
        {"id": "l4", "chapter_id": "ch1", "line_index": 3, "speaker_name": "女主", "voice_id": "v_f", "tts_text": "喂，你等等！", "style": "急切", "pause_after_ms": 200},
        # 同角色相邻句，style 不同但 relax_style=True 应合并
        {"id": "l5", "chapter_id": "ch1", "line_index": 4, "speaker_name": "女主", "voice_id": "v_f", "tts_text": "我还有话要说。", "style": "轻声", "pause_after_ms": 300},
        {"id": "l6", "chapter_id": "ch1", "line_index": 5, "speaker_name": "旁白", "voice_id": "v_nar", "tts_text": "她停下脚步。", "style": "", "pause_after_ms": 300},
        {"id": "l7", "chapter_id": "ch2", "line_index": 0, "speaker_name": "男主", "voice_id": "v_m", "tts_text": "第二章开场。", "style": "", "pause_after_ms": 300},
        {"id": "l8", "chapter_id": "ch2", "line_index": 1, "speaker_name": "旁白", "voice_id": "v_nar", "tts_text": "第二章旁白。", "style": "", "pause_after_ms": 300},
    ]

    groups = group_lines_for_same_speaker(lines, relax_style=True)
    # 预期：[l1,l2], [l3], [l4,l5], [l6], [l7], [l8]
    assert [[ln["id"] for ln in g] for g in groups] == [
        ["l1", "l2"],
        ["l3"],
        ["l4", "l5"],
        ["l6"],
        ["l7"],
        ["l8"],
    ]

    ordered = order_batches_by_voice_per_chapter(groups)
    # ch1 必须在 ch2 之前；ch1 内 v_nar (3批) 聚在一起先执行，再 v_f (1批)
    assert [[ln["id"] for ln in g] for g in ordered] == [
        ["l1", "l2"],
        ["l3"],
        ["l6"],
        ["l4", "l5"],
        ["l7"],
        ["l8"],
    ]


def test_emotion_intensity_params_and_inner_thought_sfx():
    from inkvoice.audio.processor import apply_inner_thought_sfx_wav
    from inkvoice.tts.drama3_tts import _drama3_delivery_params
    from inkvoice.tts.synthesizer import group_lines_for_same_speaker

    # 1. Drama 3 分级采样温度与 direction 柔化
    d0, t0, p0 = _drama3_delivery_params("furious demanding", emotion_intensity=0, is_narrator=False)
    assert "furious" not in d0.lower()
    assert "keep reference voice consistent" in d0.lower()
    assert t0 <= 0.65 and p0 <= 0.78

    d1, t1, p1 = _drama3_delivery_params("furious warm teasing", emotion_intensity=1, is_narrator=False)
    assert "furious" not in d1.lower()
    assert "warm teasing" in d1.lower()
    assert t0 < t1 < 0.75

    d2, t2, p2 = _drama3_delivery_params("furious battle cry", emotion_intensity=2, is_narrator=False)
    assert "furious battle cry" in d2.lower()
    assert t2 > t1

    # 2. 心理独白、高潮句与纯符号分隔行不与普通句合并
    lines = [
        {"id": "a1", "chapter_id": "ch1", "line_index": 0, "speaker_name": "女主", "voice_id": "v1", "tts_text": "你好。", "emotion_intensity": 0, "is_thought": 0},
        {"id": "a2", "chapter_id": "ch1", "line_index": 1, "speaker_name": "女主", "voice_id": "v1", "tts_text": "心里想的话。", "emotion_intensity": 0, "is_thought": 1},
        {"id": "a3", "chapter_id": "ch1", "line_index": 2, "speaker_name": "女主", "voice_id": "v1", "tts_text": "给我住手！", "emotion_intensity": 2, "is_thought": 0},
        {"id": "a4", "chapter_id": "ch1", "line_index": 3, "speaker_name": "旁白", "voice_id": "v2", "tts_text": "★O★", "emotion_intensity": 0, "is_thought": 0},
        {"id": "a5", "chapter_id": "ch1", "line_index": 4, "speaker_name": "旁白", "voice_id": "v2", "tts_text": "下一句正常旁白。", "emotion_intensity": 0, "is_thought": 0},
    ]
    groups = group_lines_for_same_speaker(lines, relax_style=True)
    assert [[x["id"] for x in g] for g in groups] == [["a1"], ["a2"], ["a3"], ["a4"], ["a5"]]

    # 3. 心理独白无损音效输出合法 WAV 且含柔和混响尾音
    dry = _make_sine_wav_bytes(duration_ms=400)
    wet = apply_inner_thought_sfx_wav(dry)
    assert wet[:4] == b"RIFF"
    assert wet != dry
    with wave.open(io.BytesIO(wet), "rb") as wf:
        wet_ms = int((wf.getnframes() / wf.getframerate()) * 1000)
    assert wet_ms >= 550


def test_split_batched_wav_by_lines_creates_independent_parts():
    from inkvoice.audio.processor import concat_wav_bytes, split_batched_wav_by_lines

    w1 = _make_sine_wav_bytes(duration_ms=450)
    w2 = _make_sine_wav_bytes(duration_ms=700)
    w3 = _make_sine_wav_bytes(duration_ms=500)
    batched = concat_wav_bytes([w1, w2, w3], pause_ms=300)

    lines = [
        {"id": "l1", "tts_text": "第一句短话。"},
        {"id": "l2", "tts_text": "第二句稍微长一点的话语。"},
        {"id": "l3", "tts_text": "第三句收尾。"},
    ]
    parts = split_batched_wav_by_lines(batched, lines)
    assert parts is not None
    assert len(parts) == 3
    for part_bytes, part_dur in parts:
        assert part_bytes[:4] == b"RIFF"
        assert part_dur >= 350
