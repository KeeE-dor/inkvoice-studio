"""Drama 3 Studio (Fish Audio Drama 3) 本地 HTTP API 客户端封装。"""

from __future__ import annotations

import asyncio
import csv
import hashlib
import logging
import re
import time
from pathlib import Path
from typing import Any

import httpx

from inkvoice.config import BASE_DIR

logger = logging.getLogger("inkvoice.drama3")

_EXTREME_STYLE_WORDS_RE = re.compile(
    r"\b(?:furious|screaming|shouting|yelling|hysterical|overly|dramatic|crying|sobbing|fake|extreme|wildly|maniacal)\b",
    re.IGNORECASE,
)


def _drama3_delivery_params(
    style: str,
    emotion_intensity: int = 0,
    is_narrator: bool = False,
    drift_retry_level: int = 0,
) -> tuple[str, float, float]:
    """根据每句情绪强度、是否旁白与漂移补录档位，返回 (direction, temperature, top_p)。

    Drama 3 GGUF 默认 temperature=1.0, top_p=0.9，容易导致同角色音色漂移与用力过猛；
    这里按 0(自然) / 1(适度) / 2(激烈) 分级压低采样随机性并克制 direction。
    drift_retry_level:
      - 0: 正常合成
      - 1: 轻度回拉（情绪降 1 档、降温收紧 top_p、强化音色锁定指令）
      - >=2: 强锁音色兜底（清空 style、低温 0.45 / top_p 0.65）
    """
    retry_lvl = max(0, int(drift_retry_level or 0))
    if retry_lvl >= 2:
        return "strictly preserve reference voice identity, steady natural tone", 0.45, 0.65

    level = max(0, min(2, int(emotion_intensity or 0)))
    if retry_lvl == 1:
        level = max(0, level - 1)
    clean_style = (style or "").strip()

    if level <= 0:
        soft = _EXTREME_STYLE_WORDS_RE.sub("", clean_style)
        soft = re.sub(r"[,;]+", ",", soft)
        soft = re.sub(r"\s{2,}", " ", soft).strip(" ,;-")
        if is_narrator:
            base = "natural storytelling, lively rhythm and clear phrasing, keep reference voice consistent"
            temp, tp = 0.65, 0.78
        else:
            base = "natural, calm, keep reference voice consistent"
            temp, tp = 0.62, 0.75
        direction = f"{base}: {soft}" if soft else base
    elif level == 1:
        soft = _EXTREME_STYLE_WORDS_RE.sub("", clean_style)
        soft = re.sub(r"[,;]+", ",", soft)
        soft = re.sub(r"\s{2,}", " ", soft).strip(" ,;-")
        if is_narrator:
            base = "engaging storytelling, natural inflection, keep reference voice consistent"
            direction = f"{base}: {soft}" if soft else base
            temp, tp = 0.70, 0.80
        else:
            direction = f"subtle, natural, keep reference voice consistent: {soft}" if soft else "subtle, natural, keep reference voice consistent"
            temp, tp = 0.66, 0.77
    else:
        direction = (
            f"keep reference voice consistent, {clean_style}"
            if clean_style
            else "expressive, keep reference voice consistent"
        )
        temp, tp = 0.74, 0.82

    if retry_lvl == 1:
        temp = max(0.50, round(temp - 0.12, 2))
        tp = max(0.68, round(tp - 0.08, 2))
        direction = f"strictly match reference speaker timbre and pitch, {direction}"
    return direction, temp, tp


def _load_voice_transcripts() -> dict[str, str]:
    csv_path = BASE_DIR / "voices" / "音色对照表.csv"
    out: dict[str, str] = {}
    if not csv_path.exists():
        return out
    try:
        with csv_path.open("r", encoding="utf-8-sig") as f:
            for row in csv.DictReader(f):
                fn = (row.get("文件名") or "").strip()
                txt = (row.get("参考台词文本") or "").strip()
                if fn and txt:
                    out[fn.rsplit(".", 1)[0]] = txt
    except Exception:
        pass
    return out


def _stable_voice_seed(voice_id: str, seed_offset: int = 0) -> int:
    """基于音色 ID 生成稳定正整数 seed，降低同一角色跨句合成时的起调/语速漂移。"""
    key = (voice_id or "default").strip().encode("utf-8")
    digest = hashlib.sha256(key).digest()
    base = 1000 + (int.from_bytes(digest[:4], "big") % 2_000_000_000)
    return base + max(0, int(seed_offset))


class Drama3TTSClient:
    """对接 nkxx188/Drama3-Studio 本地服务（默认 http://127.0.0.1:8879）。"""

    supports_voice_design = True
    handles_silence_retry = True
    supports_seed_offset = True
    supports_emotion_intensity = True
    supports_drift_retry = True
    max_multi_speaker_voices = 3

    def __init__(
        self,
        *,
        base_url: str = "http://127.0.0.1:8879",
        timeout: float = 300.0,
    ) -> None:
        self.base_url = (base_url or "http://127.0.0.1:8879").strip().rstrip("/")
        self.timeout = timeout
        self._is_local = "127.0.0.1" in self.base_url or "localhost" in self.base_url
        self._model_dir: str | None = None
        self._saved_voice_ids: set[str] | None = None
        self._uploaded_refs: dict[str, tuple[str, str]] = {}
        self._transcripts = _load_voice_transcripts()

    def _client(self, timeout: float | None = None) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            base_url=self.base_url,
            timeout=timeout or self.timeout,
            trust_env=not self._is_local,
        )

    async def _ensure_ready_model(self, client: httpx.AsyncClient) -> str:
        if self._model_dir:
            return self._model_dir
        inst = await client.get("/api/instance")
        if inst.status_code >= 400 or inst.json().get("app") != "drama3-studio":
            raise RuntimeError(f"未在 {self.base_url} 检测到 Drama 3 Studio，请先启动 Drama 3 Studio。")
        m_resp = await client.get("/api/model")
        m_resp.raise_for_status()
        m_data = m_resp.json()
        if m_data.get("selected_ready") is not True or not m_data.get("selected_directory"):
            raise RuntimeError(
                f"Drama 3 Studio 已启动，但尚未下载并启用模型权重，请先打开 {self.base_url} 在 Settings 中下载并选中模型。"
            )
        self._model_dir = str(m_data["selected_directory"])
        return self._model_dir

    async def test_connection(self) -> dict[str, Any]:
        t0 = time.perf_counter()
        async with self._client(timeout=15.0) as client:
            model_dir = await self._ensure_ready_model(client)
            v_resp = await client.get("/api/voices")
            voices = v_resp.json().get("voices", []) if v_resp.status_code == 200 else []
        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        return {
            "ok": True,
            "provider": "drama3",
            "model": Path(model_dir).name or model_dir,
            "latency_ms": elapsed_ms,
            "voice_count": len(voices),
        }

    async def _resolve_binding(self, client: httpx.AsyncClient, voice_id: str) -> dict[str, Any] | None:
        vid = (voice_id or "").strip()
        if not vid:
            return None
        if self._saved_voice_ids is None:
            try:
                v_resp = await client.get("/api/voices")
                if v_resp.status_code == 200:
                    self._saved_voice_ids = {
                        str(v["id"]) for v in (v_resp.json().get("voices") or []) if isinstance(v, dict) and v.get("id")
                    }
                else:
                    self._saved_voice_ids = set()
            except Exception:
                self._saved_voice_ids = set()

        if vid in self._saved_voice_ids:
            return {"speaker": 0, "voice_id": vid}

        if vid in self._uploaded_refs:
            up_id, trans = self._uploaded_refs[vid]
            return {"speaker": 0, "upload_id": up_id, "transcript": trans}

        voices_dir = BASE_DIR / "voices"
        if voices_dir.exists():
            for ext in (".wav", ".mp3", ".flac", ".ogg", ".m4a"):
                cand = voices_dir / f"{vid}{ext}"
                if cand.is_file():
                    with cand.open("rb") as fp:
                        up_resp = await client.post("/api/reference-audio", files={"audio": (cand.name, fp)})
                    up_resp.raise_for_status()
                    up_id = up_resp.json()["id"]
                    trans = self._transcripts.get(vid, "")
                    self._uploaded_refs[vid] = (up_id, trans)
                    return {"speaker": 0, "upload_id": up_id, "transcript": trans}
        return None

    async def synthesize_line(
        self,
        *,
        text: str,
        voice_id: str,
        style: str = "",
        voice_prompt: str = "",
        model: str | None = None,
        seed_offset: int = 0,
        emotion_intensity: int = 0,
        emotion_zh: str = "",
        is_narrator: bool = False,
        drift_retry_level: int = 0,
    ) -> bytes:
        clean_text = (text or "").strip()
        if not clean_text:
            raise ValueError("待合成文本为空。")

        async with self._client() as client:
            model_dir = await self._ensure_ready_model(client)
            binding = await self._resolve_binding(client, voice_id)
            seed = _stable_voice_seed(voice_id or voice_prompt, seed_offset)
            direction, temperature, top_p = _drama3_delivery_params(
                style,
                emotion_intensity=emotion_intensity,
                is_narrator=is_narrator,
                drift_retry_level=drift_retry_level,
            )

            if binding is not None:
                payload: dict[str, Any] = {
                    "mode": "tts",
                    "text": clean_text,
                    "direction": direction,
                    "model": model_dir,
                    "seed": seed,
                    "temperature": temperature,
                    "top_p": top_p,
                    "automatic_length": True,
                    "silence_retry": True,
                    "voice_bindings": [binding],
                }
            elif (voice_prompt or "").strip():
                payload = {
                    "mode": "design",
                    "voice_description": voice_prompt.strip(),
                    "text": clean_text,
                    "direction": direction,
                    "model": model_dir,
                    "seed": seed,
                    "temperature": temperature,
                    "top_p": top_p,
                    "automatic_length": True,
                    "silence_retry": True,
                }
            else:
                payload = {
                    "mode": "tts",
                    "text": clean_text,
                    "direction": direction,
                    "model": model_dir,
                    "seed": seed,
                    "temperature": temperature,
                    "top_p": top_p,
                    "automatic_length": True,
                    "silence_retry": True,
                }

            sub = await client.post("/api/jobs", json=payload)
            if sub.status_code >= 400:
                raise RuntimeError(f"Drama 3 提交任务失败 HTTP {sub.status_code}: {sub.text[:250]}")
            job_id = sub.json()["id"]
            t0 = time.monotonic()
            logger.info(
                "Drama3 提交 job=%s voice=%s intensity=%d temp=%.2f top_p=%.2f dir=%r text=%r",
                job_id,
                voice_id,
                emotion_intensity,
                temperature,
                top_p,
                direction,
                clean_text,
            )
            wav_bytes = await self._poll_job_wav(client, job_id)
            logger.info("Drama3 完成 job=%s 耗时=%.1fs bytes=%d", job_id, time.monotonic() - t0, len(wav_bytes))
            return wav_bytes

    async def _cancel_job_best_effort(self, client: httpx.AsyncClient, job_id: str) -> None:
        try:
            await asyncio.wait_for(client.post(f"/api/jobs/{job_id}/cancel"), timeout=5.0)
            logger.info("已通知 Drama3 取消超时/中断任务 job=%s", job_id)
        except Exception:
            pass

    async def _poll_job_wav(
        self,
        client: httpx.AsyncClient,
        job_id: str,
        *,
        timeout: float | None = None,
    ) -> bytes:
        deadline = time.monotonic() + (timeout if timeout is not None else self.timeout)
        try:
            while time.monotonic() < deadline:
                await asyncio.sleep(0.5)
                st_resp = await client.get(f"/api/jobs/{job_id}")
                st_resp.raise_for_status()
                job = st_resp.json()
                status = job.get("status")
                if status == "complete":
                    out_path = job.get("output") or (job.get("result") or {}).get("output")
                    if not out_path or not Path(out_path).is_file():
                        raise RuntimeError("Drama 3 任务完成但未生成 WAV 文件。")
                    return await asyncio.to_thread(Path(out_path).read_bytes)
                if status in ("failed", "error", "cancelled", "incomplete"):
                    raise RuntimeError(f"Drama 3 合成失败: {job.get('error') or status}")
        except asyncio.CancelledError:
            await self._cancel_job_best_effort(client, job_id)
            raise

        await self._cancel_job_best_effort(client, job_id)
        raise RuntimeError("Drama 3 合成超时。")

    async def synthesize_multi_speaker(
        self,
        *,
        turns: list[tuple[str, str]],
        speaker_voices: dict[str, str],
        model: str | None = None,
    ) -> bytes:
        """使用 Drama 3 原生 mode='scene' 在单次请求中合成多角色对话。"""
        if not turns or len(speaker_voices) < 2:
            raise ValueError("多角色场景合成至少需要 2 个说话人。")

        async with self._client() as client:
            model_dir = await self._ensure_ready_model(client)
            characters: list[dict[str, Any]] = []
            bindings: list[dict[str, Any]] = []
            for idx, (label, vid) in enumerate(speaker_voices.items()):
                binding = await self._resolve_binding(client, vid)
                if binding is None:
                    raise RuntimeError(f"Drama 3 场景打包缺少参考音色绑定: {vid}")
                characters.append({
                    "name": label,
                    "speaker": idx,
                    "description": "Natural expressive voice.",
                })
                bindings.append({**binding, "speaker": idx})

            lines = [{"character": spk, "text": txt.strip()} for spk, txt in turns if txt.strip()]
            payload: dict[str, Any] = {
                "mode": "scene",
                "scene": "Audiobook multi-speaker dialogue.",
                "scene_strategy": "joint",
                "characters": characters,
                "lines": lines,
                "voice_bindings": bindings,
                "model": model_dir,
                "automatic_length": True,
                "silence_retry": True,
            }
            sub = await client.post("/api/jobs", json=payload)
            if sub.status_code >= 400:
                raise RuntimeError(f"Drama 3 场景任务提交失败 HTTP {sub.status_code}: {sub.text[:250]}")
            job_id = sub.json()["id"]
            logger.info("Drama3 场景打包任务已提交 job=%s speakers=%d lines=%d", job_id, len(characters), len(lines))
            return await self._poll_job_wav(client, job_id, timeout=max(self.timeout, 600.0))

    async def design_voice(
        self,
        *,
        display_name: str,
        prompt: str,
        gender: str = "neutral",
        language_code: str = "zh-CN",
        sample_out_path: Path | None = None,
    ) -> tuple[str, bytes]:
        """利用 Drama 3 的 Voice Design 生成定制音色并自动存入 Drama 3 音色库。"""
        audition_text = "你好，这是一段角色专属音色试听，请听听我的声音和语气是否合适。"
        async with self._client() as client:
            model_dir = await self._ensure_ready_model(client)
            payload = {
                "mode": "design",
                "voice_description": (prompt or display_name).strip(),
                "text": audition_text,
                "direction": "",
                "model": model_dir,
                "automatic_length": True,
                "silence_retry": True,
            }
            sub = await client.post("/api/jobs", json=payload)
            if sub.status_code >= 400:
                raise RuntimeError(f"Drama 3 Voice Design 提交失败 HTTP {sub.status_code}: {sub.text[:250]}")
            wav_bytes = await self._poll_job_wav(client, sub.json()["id"])

            save_resp = await client.post(
                "/api/voices",
                data={"name": f"[AI定制] {display_name}", "transcript": audition_text, "speaker": "0"},
                files={"audio": (f"{display_name}.wav", wav_bytes, "audio/wav")},
            )
            save_resp.raise_for_status()
            voice_id = str(save_resp.json()["id"])
            if self._saved_voice_ids is not None:
                self._saved_voice_ids.add(voice_id)

        if sample_out_path is not None:
            sample_out_path.parent.mkdir(parents=True, exist_ok=True)
            sample_out_path.write_bytes(wav_bytes)
        return voice_id, wav_bytes
