"""基于 sherpa-onnx + 3D-Speaker CAM++ 的轻量级中文声纹相似度质检模块（纯 CPU，零显存占用）。"""

from __future__ import annotations

import array
import io
import logging
import math
import subprocess
import threading
import wave
from pathlib import Path
from typing import Any

import httpx
import imageio_ffmpeg

from inkvoice.config import BASE_DIR

logger = logging.getLogger("inkvoice.speaker_qc")

SPEAKER_MODEL_FILENAME = "3dspeaker_speech_campplus_sv_zh-cn_16k-common.onnx"
SPEAKER_MODEL_URL = (
    "https://github.com/k2-fsa/sherpa-onnx/releases/download/"
    "speaker-recongition-models/3dspeaker_speech_campplus_sv_zh-cn_16k-common.onnx"
)
MIN_QC_DURATION_SEC = 0.8
_AUDIO_EXTS = (".wav", ".mp3", ".flac", ".ogg", ".m4a")


def get_speaker_model_path() -> Path:
    return BASE_DIR / "models" / "speaker" / SPEAKER_MODEL_FILENAME


def resolve_reference_audio_path(voice_id: str) -> Path | None:
    """按 voice_id 查找本地参考音频（优先 Drama 3 音色库，其次本地 voices/ 目录）。"""
    vid = (voice_id or "").strip()
    if not vid:
        return None

    drama3_ref = (
        BASE_DIR
        / "drama3-studio"
        / "Drama3 Windows NVIDIA"
        / "ui_data"
        / "voices"
        / vid
        / "reference.wav"
    )
    if drama3_ref.is_file():
        return drama3_ref

    voices_dir = BASE_DIR / "voices"
    if voices_dir.is_dir():
        for ext in _AUDIO_EXTS:
            cand = voices_dir / f"{vid}{ext}"
            if cand.is_file():
                return cand
    return None


def cosine_similarity(vec_a: list[float], vec_b: list[float]) -> float:
    """计算两个向量的余弦相似度（纯 Python，无 numpy 依赖）。"""
    if not vec_a or not vec_b or len(vec_a) != len(vec_b):
        return 0.0
    dot = 0.0
    na = 0.0
    nb = 0.0
    for a, b in zip(vec_a, vec_b):
        dot += a * b
        na += a * a
        nb += b * b
    denom = math.sqrt(na) * math.sqrt(nb)
    if denom <= 1e-12:
        return 0.0
    return max(-1.0, min(1.0, dot / denom))


def _decode_via_ffmpeg(data_or_path: bytes | Path, *, target_rate: int = 16000) -> tuple[list[float], int, float]:
    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    if isinstance(data_or_path, Path):
        cmd = [
            ffmpeg,
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(data_or_path),
            "-ac",
            "1",
            "-ar",
            str(target_rate),
            "-f",
            "s16le",
            "-acodec",
            "pcm_s16le",
            "pipe:1",
        ]
        stdin_bytes = None
    else:
        cmd = [
            ffmpeg,
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            "pipe:0",
            "-ac",
            "1",
            "-ar",
            str(target_rate),
            "-f",
            "s16le",
            "-acodec",
            "pcm_s16le",
            "pipe:1",
        ]
        stdin_bytes = data_or_path

    proc = subprocess.run(
        cmd,
        input=stdin_bytes,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )
    if proc.returncode != 0 or not proc.stdout:
        raise RuntimeError(f"ffmpeg 解码音频失败: {proc.stderr.decode('utf-8', errors='ignore')[:160]}")

    raw = proc.stdout
    usable = len(raw) - (len(raw) % 2)
    pcm = array.array("h")
    pcm.frombytes(raw[:usable])
    samples = [s / 32768.0 for s in pcm]
    dur = len(samples) / float(target_rate) if target_rate > 0 else 0.0
    return samples, target_rate, dur


def decode_wav_bytes_to_float_mono(wav_bytes: bytes) -> tuple[list[float], int, float]:
    """将 WAV 字节流快速解码为 [-1.0, 1.0] 单声道浮点波形，返回 (samples, sample_rate, duration_sec)。"""
    try:
        with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
            nchannels = wf.getnchannels()
            sampwidth = wf.getsampwidth()
            framerate = wf.getframerate()
            nframes = wf.getnframes()
            if sampwidth == 2 and nframes > 0 and framerate > 0:
                pcm_bytes = wf.readframes(nframes)
                pcm = array.array("h")
                pcm.frombytes(pcm_bytes)
                if nchannels == 1:
                    samples = [s / 32768.0 for s in pcm]
                else:
                    # 多声道均值混缩为单声道
                    samples = [
                        sum(pcm[i + c] for c in range(nchannels)) / (nchannels * 32768.0)
                        for i in range(0, len(pcm) - nchannels + 1, nchannels)
                    ]
                dur = len(samples) / float(framerate)
                return samples, framerate, dur
    except Exception:
        pass
    return _decode_via_ffmpeg(wav_bytes)


def load_audio_file_to_float_mono(path: Path) -> tuple[list[float], int, float]:
    if path.suffix.lower() == ".wav":
        try:
            return decode_wav_bytes_to_float_mono(path.read_bytes())
        except Exception:
            pass
    return _decode_via_ffmpeg(path)


class SpeakerVerifier:
    """懒加载、线程安全的 CAM++ 声纹提取与相似度比对器。"""

    def __init__(self, model_path: Path | None = None, *, num_threads: int = 2) -> None:
        self._model_path = model_path
        self._num_threads = max(1, int(num_threads))
        self._lock = threading.Lock()
        self._extractor: Any = None
        self._init_error: str | None = None
        self._ref_cache: dict[str, tuple[int, list[float]]] = {}

    @property
    def model_path(self) -> Path:
        return self._model_path or get_speaker_model_path()

    def ensure_model_downloaded(self) -> Path:
        path = self.model_path
        if path.is_file() and path.stat().st_size > 1_000_000:
            return path
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = path.with_suffix(path.suffix + ".part")
        logger.info("正在下载中文声纹质检模型 (CAM++ ~28MB) -> %s", path)
        with httpx.Client(follow_redirects=True, timeout=180.0) as client:
            with client.stream("GET", SPEAKER_MODEL_URL) as resp:
                resp.raise_for_status()
                with tmp_path.open("wb") as fp:
                    for chunk in resp.iter_bytes(chunk_size=1024 * 256):
                        if chunk:
                            fp.write(chunk)
        tmp_path.replace(path)
        logger.info("声纹质检模型下载完成: %s (%.1f MB)", path.name, path.stat().st_size / 1e6)
        return path

    def _get_extractor(self) -> Any | None:
        if self._extractor is not None:
            return self._extractor
        if self._init_error is not None:
            return None
        with self._lock:
            if self._extractor is not None:
                return self._extractor
            if self._init_error is not None:
                return None
            try:
                import sherpa_onnx  # type: ignore[import-not-found]
            except Exception as exc:
                self._init_error = f"sherpa-onnx 未安装或不可用: {exc}"
                logger.warning("声纹质检已跳过：%s", self._init_error)
                return None
            try:
                model_file = self.ensure_model_downloaded()
                cfg = sherpa_onnx.SpeakerEmbeddingExtractorConfig(
                    model=str(model_file),
                    num_threads=self._num_threads,
                    debug=False,
                    provider="cpu",
                )
                if not cfg.validate():
                    raise RuntimeError(f"无效的声纹模型配置: {model_file}")
                self._extractor = sherpa_onnx.SpeakerEmbeddingExtractor(cfg)
                logger.info("声纹质检模型已就绪 (CPU, dim=%d): %s", self._extractor.dim, model_file.name)
                return self._extractor
            except Exception as exc:
                self._init_error = f"声纹模型初始化失败: {exc}"
                logger.warning("声纹质检已降级关闭：%s", self._init_error)
                return None

    def extract_embedding(self, samples: list[float], sample_rate: int) -> list[float] | None:
        extractor = self._get_extractor()
        if extractor is None or not samples or sample_rate <= 0:
            return None
        with self._lock:
            stream = extractor.create_stream()
            stream.accept_waveform(sample_rate=sample_rate, waveform=samples)
            stream.input_finished()
            if not extractor.is_ready(stream):
                return None
            emb = extractor.compute(stream)
            return [float(x) for x in emb]

    def get_reference_embedding(self, voice_id: str) -> list[float] | None:
        ref_path = resolve_reference_audio_path(voice_id)
        if ref_path is None:
            return None
        try:
            mtime = ref_path.stat().st_mtime_ns
        except OSError:
            return None

        cached = self._ref_cache.get(voice_id)
        if cached is not None and cached[0] == mtime:
            return cached[1]

        try:
            samples, sr, dur = load_audio_file_to_float_mono(ref_path)
            if dur < 0.3:
                return None
            emb = self.extract_embedding(samples, sr)
            if emb is not None:
                self._ref_cache[voice_id] = (mtime, emb)
            return emb
        except Exception as exc:
            logger.warning("提取参考音频声纹失败 voice=%s path=%s: %s", voice_id, ref_path, exc)
            return None

    def compute_similarity(
        self,
        wav_bytes: bytes,
        voice_id: str,
        *,
        min_duration_sec: float = MIN_QC_DURATION_SEC,
    ) -> float | None:
        """计算生成 WAV 与参考音色 voice_id 的声纹余弦相似度。

        返回 None 表示跳过质检（无参考音、音频过短 <0.8s、或模型不可用）。
        """
        if not wav_bytes or not (voice_id or "").strip():
            return None
        ref_emb = self.get_reference_embedding(voice_id)
        if ref_emb is None:
            return None
        try:
            samples, sr, dur = decode_wav_bytes_to_float_mono(wav_bytes)
            if dur < min_duration_sec:
                return None
            gen_emb = self.extract_embedding(samples, sr)
            if gen_emb is None:
                return None
            return cosine_similarity(gen_emb, ref_emb)
        except Exception as exc:
            logger.warning("计算声纹相似度失败 voice=%s: %s", voice_id, exc)
            return None

    def status_info(self) -> dict[str, Any]:
        path = self.model_path
        model_ready = path.is_file() and path.stat().st_size > 1_000_000
        try:
            import sherpa_onnx  # noqa: F401
            pkg_ready = True
        except Exception:
            pkg_ready = False
        return {
            "pkg_ready": pkg_ready,
            "model_ready": model_ready,
            "model_name": path.name,
            "model_size_mb": round(path.stat().st_size / 1e6, 1) if model_ready else 0.0,
            "init_error": self._init_error,
        }


_DEFAULT_VERIFIER: SpeakerVerifier | None = None
_DEFAULT_LOCK = threading.Lock()


def get_speaker_verifier() -> SpeakerVerifier:
    global _DEFAULT_VERIFIER
    if _DEFAULT_VERIFIER is None:
        with _DEFAULT_LOCK:
            if _DEFAULT_VERIFIER is None:
                _DEFAULT_VERIFIER = SpeakerVerifier()
    return _DEFAULT_VERIFIER
