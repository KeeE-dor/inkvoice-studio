"""声纹相似度质检与阶梯式强锁补录单元测试。"""

from __future__ import annotations

import array
import io
import math
import wave

import pytest

from inkvoice.audio.speaker_qc import cosine_similarity, decode_wav_bytes_to_float_mono
from inkvoice.tts.drama3_tts import _drama3_delivery_params
from inkvoice.tts.synthesizer import (
    _run_drift_rescue,
    _strip_drift_prone_tags,
    _voice_qc_config,
)


def _make_sine_wav(duration_sec: float = 1.5, sample_rate: int = 24000, freq: float = 220.0) -> bytes:
    n = int(duration_sec * sample_rate)
    pcm = array.array("h", [int(8000 * math.sin(2.0 * math.pi * freq * i / sample_rate)) for i in range(n)])
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm.tobytes())
    return buf.getvalue()


def test_cosine_similarity_and_decode_wav() -> None:
    assert cosine_similarity([1.0, 0.0], [1.0, 0.0]) == pytest.approx(1.0)
    assert cosine_similarity([1.0, 0.0], [0.0, 1.0]) == pytest.approx(0.0)
    assert cosine_similarity([1.0, 0.0], [-1.0, 0.0]) == pytest.approx(-1.0)
    assert cosine_similarity([], [1.0]) == 0.0

    wav = _make_sine_wav(1.2, sample_rate=24000)
    samples, sr, dur = decode_wav_bytes_to_float_mono(wav)
    assert sr == 24000
    assert dur == pytest.approx(1.2, abs=0.02)
    assert len(samples) == int(1.2 * 24000)


def test_drama3_delivery_params_drift_retry_ladder() -> None:
    d0, t0, p0 = _drama3_delivery_params("sharp, angry", emotion_intensity=2, drift_retry_level=0)
    d1, t1, p1 = _drama3_delivery_params("sharp, angry", emotion_intensity=2, drift_retry_level=1)
    d2, t2, p2 = _drama3_delivery_params("sharp, angry", emotion_intensity=2, drift_retry_level=2)

    assert t0 == 0.74 and p0 == 0.82
    assert t1 < t0 and p1 < p0
    assert "strictly match reference speaker timbre" in d1
    assert t2 == 0.45 and p2 == 0.65
    assert "sharp" not in d2 and "angry" not in d2
    assert "strictly preserve reference voice identity" in d2


def test_strip_drift_prone_tags_keeps_pauses() -> None:
    raw = "<whispering>别出声，<short pause>有人来了！<gasp>快躲起来<long pause>。"
    cleaned = _strip_drift_prone_tags(raw)
    assert "<short pause>" in cleaned
    assert "<long pause>" in cleaned
    assert "<whispering>" not in cleaned
    assert "<gasp>" not in cleaned


def test_voice_qc_config_clamping() -> None:
    assert _voice_qc_config({}) == (True, 0.65, 2)
    assert _voice_qc_config({"voice_qc_enabled": "false", "voice_qc_threshold": "0.99", "voice_qc_max_retries": "9"}) == (
        False,
        0.95,
        3,
    )
    assert _voice_qc_config({"voice_qc_enabled": "true", "voice_qc_threshold": "0.10", "voice_qc_max_retries": "-1"}) == (
        True,
        0.30,
        0,
    )


@pytest.mark.asyncio
async def test_drift_rescue_passes_without_retry(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, int, int]] = []
    wav0 = _make_sine_wav(1.5)

    async def fake_synth(text: str, seed: int, drift_lvl: int) -> bytes:
        calls.append((text, seed, drift_lvl))
        return wav0

    best_wav, _, warn, sim, retries = await _run_drift_rescue(
        orig_text="这是一句正常的中文台词。",
        voice_id="v1",
        speaker_name="主角",
        line_id="L1",
        initial_wav=wav0,
        initial_dur=1500,
        initial_warn="",
        initial_sim=0.78,
        threshold=0.65,
        max_retries=2,
        seed_base=0,
        synth_attempt=fake_synth,
    )
    assert best_wav == wav0
    assert warn == ""
    assert sim == pytest.approx(0.78)
    assert retries == 0
    assert calls == []


@pytest.mark.asyncio
async def test_drift_rescue_stops_early_when_first_retry_passes(monkeypatch: pytest.MonkeyPatch) -> None:
    wav0 = _make_sine_wav(1.5, freq=200.0)
    wav1 = _make_sine_wav(1.5, freq=260.0)
    calls: list[tuple[str, int, int]] = []

    async def fake_score(wav_bytes: bytes, voice_id: str, enabled: bool) -> float | None:
        return 0.73 if wav_bytes == wav1 else 0.52

    monkeypatch.setattr("inkvoice.tts.synthesizer._score_voice_similarity", fake_score)

    async def fake_synth(text: str, seed: int, drift_lvl: int) -> bytes:
        calls.append((text, seed, drift_lvl))
        return wav1

    best_wav, _, warn, sim, retries = await _run_drift_rescue(
        orig_text="<gasp>你竟然敢这么说！",
        voice_id="v1",
        speaker_name="主角",
        line_id="L2",
        initial_wav=wav0,
        initial_dur=1500,
        initial_warn="",
        initial_sim=0.52,
        threshold=0.65,
        max_retries=2,
        seed_base=0,
        synth_attempt=fake_synth,
    )
    assert best_wav == wav1
    assert warn == ""
    assert sim == pytest.approx(0.73)
    assert retries == 1
    assert len(calls) == 1
    assert calls[0] == ("<gasp>你竟然敢这么说！", 1, 1)


@pytest.mark.asyncio
async def test_drift_rescue_picks_best_strips_tags_on_lvl2_and_warns(monkeypatch: pytest.MonkeyPatch) -> None:
    wav0 = _make_sine_wav(1.5, freq=200.0)
    wav1 = _make_sine_wav(1.5, freq=240.0)
    wav2 = _make_sine_wav(1.5, freq=280.0)
    calls: list[tuple[str, int, int]] = []

    async def fake_score(wav_bytes: bytes, voice_id: str, enabled: bool) -> float | None:
        if wav_bytes == wav1:
            return 0.61
        if wav_bytes == wav2:
            return 0.56
        return 0.50

    monkeypatch.setattr("inkvoice.tts.synthesizer._score_voice_similarity", fake_score)

    async def fake_synth(text: str, seed: int, drift_lvl: int) -> bytes:
        calls.append((text, seed, drift_lvl))
        return wav1 if drift_lvl == 1 else wav2

    best_wav, _, warn, sim, retries = await _run_drift_rescue(
        orig_text="<whispering>别动，<short pause>我听见脚步声了。",
        voice_id="v1",
        speaker_name="主角",
        line_id="L3",
        initial_wav=wav0,
        initial_dur=1500,
        initial_warn="",
        initial_sim=0.50,
        threshold=0.65,
        max_retries=2,
        seed_base=0,
        synth_attempt=fake_synth,
    )
    assert best_wav == wav1
    assert sim == pytest.approx(0.61)
    assert retries == 2
    assert "疑似音色漂移(相似度 0.61<0.65，已择优保留)" in warn
    # 第 2 次补录自动剥离 <whispering> 但保留 <short pause>
    assert "<whispering>" not in calls[1][0]
    assert "<short pause>" in calls[1][0]
    assert calls[1][2] == 2
