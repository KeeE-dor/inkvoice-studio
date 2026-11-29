"""测试 OpenAI 兼容 TTS 客户端（/audio/speech、instructions 降级、MP3 转 WAV、chat_audio 及端到端路由）。"""

from __future__ import annotations

import base64
import io
import math
import struct
import subprocess
import tempfile
import wave
from pathlib import Path

import httpx
import imageio_ffmpeg
import pytest
from fastapi.testclient import TestClient

from inkvoice import db
from inkvoice.main import app
from inkvoice.tts.gemini_relay_tts import GeminiRelayTTSClient, normalize_gemini_host_root
from inkvoice.tts.openai_tts import OpenAICompatibleTTSClient, ensure_wav_bytes, strip_inline_tags


def _make_wav_bytes(duration_ms: int = 600, rate: int = 24000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        n = int(rate * duration_ms / 1000)
        frames = bytearray()
        for i in range(n):
            frames.extend(struct.pack("<h", int(6000 * math.sin(2 * math.pi * 440 * i / rate))))
        wf.writeframes(bytes(frames))
    return buf.getvalue()


def _make_mp3_bytes_from_wav(wav_bytes: bytes) -> bytes:
    ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
    with tempfile.TemporaryDirectory() as tmpdir:
        in_p = Path(tmpdir) / "in.wav"
        out_p = Path(tmpdir) / "out.mp3"
        in_p.write_bytes(wav_bytes)
        res = subprocess.run(
            [ffmpeg_exe, "-y", "-hide_banner", "-loglevel", "error", "-i", str(in_p), "-codec:a", "libmp3lame", str(out_p)],
            shell=False,
            capture_output=True,
        )
        assert res.returncode == 0
        return out_p.read_bytes()


def test_strip_inline_tags_and_ensure_wav_from_mp3_and_pcm():
    assert strip_inline_tags("<sigh> 你终于来了 <short pause>。") == "你终于来了 。"

    wav_orig = _make_wav_bytes(500)
    mp3_bytes = _make_mp3_bytes_from_wav(wav_orig)
    assert not mp3_bytes.startswith(b"RIFF")

    converted_wav = ensure_wav_bytes(mp3_bytes, response_format="mp3")
    assert converted_wav[:4] == b"RIFF"
    with wave.open(io.BytesIO(converted_wav), "rb") as wf:
        assert wf.getframerate() == 24000
        assert wf.getnchannels() == 1
        assert wf.getsampwidth() == 2
        assert wf.getnframes() > 0

    pcm_raw = b"\x00\x10" * 2400
    wrapped_wav = ensure_wav_bytes(pcm_raw, response_format="pcm", sample_rate=24000)
    assert wrapped_wav[:4] == b"RIFF"


@pytest.mark.asyncio
async def test_openai_speech_instructions_fallback_and_chat_audio(monkeypatch):
    wav_bytes = _make_wav_bytes(500)
    calls: list[dict] = []

    class FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def post(self, url: str, headers: dict, json: dict):
            calls.append({"url": url, "json": dict(json)})
            req = httpx.Request("POST", url)
            if url.endswith("/audio/speech"):
                if "instructions" in json:
                    return httpx.Response(
                        400,
                        request=req,
                        text='{"error": {"message": "Unknown field: instructions"}}',
                    )
                return httpx.Response(200, request=req, content=wav_bytes)
            if url.endswith("/chat/completions"):
                b64 = base64.b64encode(wav_bytes).decode("ascii")
                return httpx.Response(
                    200,
                    request=req,
                    json={"choices": [{"message": {"audio": {"data": b64}}}]},
                )
            raise AssertionError(f"Unexpected url: {url}")

    monkeypatch.setattr("inkvoice.tts.openai_tts.httpx.AsyncClient", FakeAsyncClient)

    speech_client = OpenAICompatibleTTSClient(
        base_url="https://relay.example.com/v1",
        api_key="sk-test",
        model="gemini-3.8-flash-tts",
        endpoint="speech",
        response_format="wav",
        send_instructions=True,
        keep_inline_tags=False,
    )
    out1 = await speech_client.synthesize_line(
        text="<sigh> 怎么会这样？",
        voice_id="Charon",
        style="shocked",
        voice_prompt="Deep male voice",
    )
    assert out1[:4] == b"RIFF"
    assert len(calls) == 2
    assert "instructions" in calls[0]["json"]
    assert "instructions" not in calls[1]["json"]
    assert calls[1]["json"]["input"] == "怎么会这样？"

    chat_client = OpenAICompatibleTTSClient(
        base_url="https://relay.example.com/v1",
        api_key="sk-test",
        model="gpt-audio-mini",
        endpoint="chat_audio",
        response_format="wav",
        send_instructions=True,
        keep_inline_tags=True,
    )
    out2 = await chat_client.synthesize_line(
        text="<chuckle> 原来如此。",
        voice_id="alloy",
        style="amused",
    )
    assert out2[:4] == b"RIFF"
    assert calls[2]["url"].endswith("/chat/completions")
    assert calls[2]["json"]["audio"]["voice"] == "alloy"


def test_api_openai_tts_mode_end_to_end(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("INKVOICE_DATA_DIR", str(tmp_path / "data"))
    db.init_db()
    wav_bytes = _make_wav_bytes(600)

    class FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def post(self, url: str, headers: dict, json: dict):
            return httpx.Response(200, request=httpx.Request("POST", url), content=wav_bytes)

    monkeypatch.setattr("inkvoice.tts.openai_tts.httpx.AsyncClient", FakeAsyncClient)

    with TestClient(app) as client:
        r = client.put(
            "/api/settings",
            json={
                "tts_provider": "openai_compatible",
                "tts_openai_base_url": "https://relay.example.com/v1",
                "tts_openai_api_key": "sk-relay",
                "tts_openai_model": "gemini-3.8-flash-tts",
            },
        )
        assert r.status_code == 200

        r = client.post("/api/settings/test-tts", json={})
        assert r.status_code == 200
        assert r.json()["provider"] == "openai_compatible"

        p = client.post("/api/projects", json={"title": "中转测试书"}).json()["project"]
        ch_files = [("files", ("b.txt", "第一章 开始\n“走吧。”\n".encode("utf-8"), "text/plain"))]
        up = client.post(f"/api/projects/{p['id']}/files", files=ch_files).json()
        chap_id = up["chapters"][0]["id"]

        char = client.post(
            f"/api/projects/{p['id']}/characters",
            json={"canonical_name": "主角", "voice_id": "alloy", "voice_prompt": "Calm male voice"},
        ).json()["character"]

        # 非 Gemini 官方原生模式不支持 Voice Design，应给出清晰提示
        bad_design = client.post(f"/api/characters/{char['id']}/design-voice", json={})
        assert bad_design.status_code == 400
        assert "Voice Design" in bad_design.json()["detail"]

        # 角色试音应走 OpenAI 兼容 TTS
        aud = client.post(f"/api/characters/{char['id']}/audition", json={"text": "走吧。"})
        assert aud.status_code == 200

        # 单句合成应走 OpenAI 兼容 TTS
        ln = client.post(
            f"/api/chapters/{chap_id}/lines",
            json={"speaker_name": "主角", "character_id": char["id"], "source_text": "“走吧。”", "tts_text": "走吧。", "style": "firm"},
        ).json()["line"]
        syn = client.post(f"/api/lines/{ln['id']}/synthesize")
        assert syn.status_code == 200
        assert syn.json()["line"]["synth_status"] == "done"


@pytest.mark.asyncio
async def test_gemini_relay_client_and_new_api_chat_audio_markdown(monkeypatch):
    assert normalize_gemini_host_root("https://api.huang-api.tech/v1/") == "https://api.huang-api.tech"
    assert normalize_gemini_host_root("https://api.huang-api.tech/v1beta") == "https://api.huang-api.tech"

    wav_bytes = _make_wav_bytes(500)
    wav_b64 = base64.b64encode(wav_bytes).decode("ascii")
    pcm_raw = b"\x00\x10" * 2400
    pcm_b64 = base64.b64encode(pcm_raw).decode("ascii")
    captured: list[dict] = []

    class FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def post(self, url: str, headers: dict, json: dict):
            captured.append({"url": url, "headers": dict(headers), "json": dict(json)})
            req = httpx.Request("POST", url)
            if ":generateContent" in url:
                use_pcm = "PCM" in json["contents"][0]["parts"][0]["text"]
                return httpx.Response(
                    200,
                    request=req,
                    json={
                        "candidates": [
                            {
                                "content": {
                                    "parts": [
                                        {
                                            "inlineData": {
                                                "mimeType": "audio/L16;rate=24000" if use_pcm else "audio/wav",
                                                "data": pcm_b64 if use_pcm else wav_b64,
                                            }
                                        }
                                    ]
                                }
                            }
                        ]
                    },
                )
            if url.endswith("/chat/completions"):
                return httpx.Response(
                    200,
                    request=req,
                    json={
                        "choices": [
                            {
                                "message": {
                                    "role": "assistant",
                                    "content": f"[media](data:audio/wav;base64,{wav_b64})",
                                }
                            }
                        ]
                    },
                )
            raise AssertionError(f"Unexpected url: {url}")

    monkeypatch.setattr("inkvoice.tts.gemini_relay_tts.httpx.AsyncClient", FakeAsyncClient)
    monkeypatch.setattr("inkvoice.tts.openai_tts.httpx.AsyncClient", FakeAsyncClient)

    relay = GeminiRelayTTSClient(
        base_url="https://api.huang-api.tech/v1",
        api_key="sk-relay",
        model="gemini-3.8-flash-tts",
    )
    out_wav = await relay.synthesize_line(text="<sigh> 你好。", voice_id="voice_abc123")
    assert out_wav[:4] == b"RIFF"
    assert captured[0]["url"] == "https://api.huang-api.tech/v1beta/models/gemini-3.8-flash-tts:generateContent"
    assert captured[0]["json"]["generationConfig"]["speechConfig"]["voiceConfig"]["prebuiltVoiceConfig"]["voiceName"] == "Charon"

    out_pcm_wrapped = await relay.synthesize_line(text="PCM test", voice_id="Kore")
    assert out_pcm_wrapped[:4] == b"RIFF"

    chat_client = OpenAICompatibleTTSClient(
        base_url="https://api.huang-api.tech/v1",
        api_key="sk-relay",
        model="gemini-3.8-flash-tts",
        endpoint="chat_audio",
    )
    out2 = await chat_client.synthesize_line(
        text="<chuckle> 原来如此。",
        voice_id="alloy",
        style="amused",
    )
    assert out2[:4] == b"RIFF"


@pytest.mark.asyncio
async def test_gemini_relay_falls_back_to_next_model(monkeypatch):
    wav_bytes = _make_wav_bytes(400)
    wav_b64 = base64.b64encode(wav_bytes).decode("ascii")
    called_urls: list[str] = []

    async def _fast_sleep(_):
        return None

    monkeypatch.setattr("inkvoice.tts.gemini_relay_tts.asyncio.sleep", _fast_sleep)

    class FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def post(self, url: str, headers: dict, json: dict):
            called_urls.append(url)
            req = httpx.Request("POST", url)
            if "primary-tts" in url:
                return httpx.Response(429, request=req, text="quota exceeded")
            return httpx.Response(
                200,
                request=req,
                json={
                    "candidates": [
                        {
                            "content": {
                                "parts": [
                                    {"inlineData": {"mimeType": "audio/wav", "data": wav_b64}}
                                ]
                            }
                        }
                    ]
                },
            )

    monkeypatch.setattr("inkvoice.tts.gemini_relay_tts.httpx.AsyncClient", FakeAsyncClient)

    relay = GeminiRelayTTSClient(
        base_url="https://api.huang-api.tech/v1",
        api_key="sk-relay",
        model="primary-tts, backup-tts",
    )
    assert relay.models == ["primary-tts", "backup-tts"]
    out = await relay.synthesize_line(text="测试多模型切换。", voice_id="Charon")
    assert out[:4] == b"RIFF"
    assert relay.last_used_model == "backup-tts"
    assert sum(1 for u in called_urls if "primary-tts" in u) == 6
    assert "backup-tts" in called_urls[-1]


@pytest.mark.asyncio
async def test_multi_speaker_batching_and_dedup_export(tmp_path: Path, monkeypatch):
    from inkvoice.audio.processor import assemble_chapter_wav
    from inkvoice.tts.synthesizer import synthesize_project_chapters

    monkeypatch.setenv("INKVOICE_DATA_DIR", str(tmp_path / "data"))
    db.init_db()
    wav_bytes = _make_wav_bytes(500)
    wav_b64 = base64.b64encode(wav_bytes).decode("ascii")
    requests_made: list[dict] = []

    class FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def post(self, url: str, headers: dict, json: dict):
            requests_made.append(json)
            req = httpx.Request("POST", url)
            return httpx.Response(
                200,
                request=req,
                json={
                    "candidates": [
                        {
                            "content": {
                                "parts": [{"inlineData": {"mimeType": "audio/wav", "data": wav_b64}}]
                            }
                        }
                    ]
                },
            )

    monkeypatch.setattr("inkvoice.tts.gemini_relay_tts.httpx.AsyncClient", FakeAsyncClient)

    db.update_settings(
        {
            "tts_provider": "gemini_relay",
            "gemini_base_url": "https://relay.example.com",
            "gemini_api_key": "sk-relay",
            "gemini_tts_model": "gemini-3.8-flash-tts",
            "tts_multi_speaker": "true",
        }
    )
    proj = db.create_project("多角色打包测试")
    p_dir = db.project_dir(proj["id"])
    db.add_source_file_with_chapters(
        proj["id"],
        "book.txt",
        "txt",
        str(p_dir / "sources" / "book.txt"),
        [{"volume_title": "", "title": "第一章", "raw_text": "内容"}],
    )
    ch = db.list_chapters(proj["id"])[0]
    c1 = db.upsert_character(proj["id"], "旁白", voice_id="Charon")
    c2 = db.upsert_character(proj["id"], "林风", voice_id="Puck")
    db.replace_chapter_lines(
        ch["id"],
        proj["id"],
        [
            {"speaker_name": "旁白", "character_id": c1["id"], "source_text": "夜色渐深。", "tts_text": "夜色渐深。", "style": ""},
            {"speaker_name": "林风", "character_id": c2["id"], "source_text": "“谁在那里？”", "tts_text": "谁在那里？", "style": ""},
            {"speaker_name": "旁白", "character_id": c1["id"], "source_text": "风声穿过竹林。", "tts_text": "风声穿过竹林。", "style": ""},
            {"speaker_name": "林风", "character_id": c2["id"], "source_text": "“出来吧。”", "tts_text": "出来吧。", "style": ""},
        ],
    )

    res = await synthesize_project_chapters(proj["id"], chapter_ids=[ch["id"]])
    assert res["total_lines"] == 4
    assert res["done"] == 4
    assert res["errors"] == 0
    # 4 句双角色交替对话合并为 1 次 multiSpeakerVoiceConfig 请求
    assert len(requests_made) == 1
    sc = requests_made[0]["generationConfig"]["speechConfig"]
    assert "multiSpeakerVoiceConfig" in sc
    assert len(sc["multiSpeakerVoiceConfig"]["speakerVoiceConfigs"]) == 2

    lines = db.list_chapter_lines(ch["id"])
    assert all(ln["synth_status"] == "done" for ln in lines)
    # 导出拼装时应自动去重共享音频，不会重复播放 4 次
    out_wav = tmp_path / "chapter.wav"
    dur_ms, timeline = assemble_chapter_wav(lines, out_wav)
    assert out_wav.exists()
    assert 400 <= dur_ms <= 2000
    assert len(timeline) == 1
    assert "出来吧" in timeline[0]["text"]


@pytest.mark.asyncio
async def test_drama3_tts_client_end_to_end(tmp_path: Path, monkeypatch):
    from inkvoice.tts.drama3_tts import Drama3TTSClient

    wav_bytes = _make_wav_bytes(350)
    out_wav = tmp_path / "drama3_out.wav"
    out_wav.write_bytes(wav_bytes)
    seen_jobs: list[dict] = []

    class FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def get(self, url: str):
            req = httpx.Request("GET", f"http://127.0.0.1:8879{url}")
            if url == "/api/instance":
                return httpx.Response(200, request=req, json={"app": "drama3-studio"})
            if url == "/api/model":
                return httpx.Response(200, request=req, json={"selected_ready": True, "selected_directory": "checkpoints/drama-3-int4"})
            if url == "/api/voices":
                return httpx.Response(200, request=req, json={"voices": [{"id": "narrator_1", "name": "旁白"}]})
            if url == "/api/jobs/job_1":
                return httpx.Response(200, request=req, json={"status": "complete", "output": str(out_wav)})
            return httpx.Response(404, request=req)

        async def post(self, url: str, json: dict | None = None, files=None, data=None):
            req = httpx.Request("POST", f"http://127.0.0.1:8879{url}")
            if url == "/api/jobs":
                seen_jobs.append(json or {})
                return httpx.Response(202, request=req, json={"id": "job_1"})
            if url == "/api/voices":
                return httpx.Response(201, request=req, json={"id": "custom_d3_1", "name": "AI定制"})
            return httpx.Response(404, request=req)

    monkeypatch.setattr("inkvoice.tts.drama3_tts.httpx.AsyncClient", FakeAsyncClient)

    client = Drama3TTSClient(base_url="http://127.0.0.1:8879")
    conn = await client.test_connection()
    assert conn["ok"] is True
    assert conn["provider"] == "drama3"

    audio = await client.synthesize_line(text="风声鹤唳。", voice_id="narrator_1", style="tense")
    assert audio[:4] == b"RIFF"
    assert seen_jobs[0]["mode"] == "tts"
    assert seen_jobs[0]["voice_bindings"] == [{"speaker": 0, "voice_id": "narrator_1"}]

    scene_audio = await client.synthesize_multi_speaker(
        turns=[("S1", "你好。"), ("S2", "你好啊。")],
        speaker_voices={"S1": "narrator_1", "S2": "narrator_1"},
    )
    assert scene_audio[:4] == b"RIFF"
    assert seen_jobs[1]["mode"] == "scene"
    assert len(seen_jobs[1]["lines"]) == 2

    vid, d_audio = await client.design_voice(display_name="老船长", prompt="沙哑低沉的中老年男声")
    assert vid == "custom_d3_1"
    assert d_audio[:4] == b"RIFF"
    assert seen_jobs[2]["mode"] == "design"
    assert client.max_multi_speaker_voices == 3


@pytest.mark.asyncio
async def test_drama3_timeout_cancels_remote_job(monkeypatch):
    from inkvoice.tts.drama3_tts import Drama3TTSClient

    cancelled_urls: list[str] = []

    class SlowAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def get(self, url: str):
            req = httpx.Request("GET", f"http://127.0.0.1:8879{url}")
            if url == "/api/instance":
                return httpx.Response(200, request=req, json={"app": "drama3-studio"})
            if url == "/api/model":
                return httpx.Response(200, request=req, json={"selected_ready": True, "selected_directory": "checkpoints/drama-3"})
            if url == "/api/voices":
                return httpx.Response(200, request=req, json={"voices": [{"id": "narrator_1"}]})
            if url == "/api/jobs/job_slow":
                return httpx.Response(200, request=req, json={"status": "running"})
            return httpx.Response(404, request=req)

        async def post(self, url: str, json: dict | None = None, files=None, data=None):
            req = httpx.Request("POST", f"http://127.0.0.1:8879{url}")
            if url == "/api/jobs":
                return httpx.Response(202, request=req, json={"id": "job_slow"})
            if url.endswith("/cancel"):
                cancelled_urls.append(url)
                return httpx.Response(200, request=req, json={"ok": True})
            return httpx.Response(404, request=req)

    monkeypatch.setattr("inkvoice.tts.drama3_tts.httpx.AsyncClient", SlowAsyncClient)
    client = Drama3TTSClient(base_url="http://127.0.0.1:8879", timeout=0.05)

    with pytest.raises(RuntimeError, match="超时"):
        await client.synthesize_line(text="测试超时取消。", voice_id="narrator_1")

    assert cancelled_urls == ["/api/jobs/job_slow/cancel"]


def test_group_lines_for_same_speaker_respects_contiguity_and_limits():
    from inkvoice.tts.synthesizer import group_lines_for_same_speaker

    lines = [
        {"id": "l1", "chapter_id": "ch1", "line_index": 1, "voice_id": "v1", "style": "calm", "tts_text": "第一句短句。"},
        {"id": "l2", "chapter_id": "ch1", "line_index": 2, "voice_id": "v1", "style": "calm", "tts_text": "第二句短句。"},
        # line_index 跳号（中间有已完成句被跳过），不能合并
        {"id": "l4", "chapter_id": "ch1", "line_index": 4, "voice_id": "v1", "style": "calm", "tts_text": "第四句短句。"},
        # 同编号连续但情绪不同，不能合并
        {"id": "l5", "chapter_id": "ch1", "line_index": 5, "voice_id": "v1", "style": "angry", "tts_text": "第五句情绪变了。"},
        # 不同音色，不能合并
        {"id": "l6", "chapter_id": "ch1", "line_index": 6, "voice_id": "v2", "style": "angry", "tts_text": "第六句换人。"},
    ]
    groups = group_lines_for_same_speaker(lines, max_chars=160, max_lines=4)
    assert [[x["id"] for x in g] for g in groups] == [
        ["l1", "l2"],
        ["l4"],
        ["l5"],
        ["l6"],
    ]

    # 连续旁白即使 style 不同也应合并，保证整段旁白声线连贯
    narr_lines = [
        {"id": "n1", "chapter_id": "ch1", "line_index": 1, "speaker_name": "旁白", "voice_id": "v1", "style": "calm", "tts_text": "夜色渐深。"},
        {"id": "n2", "chapter_id": "ch1", "line_index": 2, "speaker_name": "旁白", "voice_id": "v1", "style": "tense", "tts_text": "风吹过窗棂。"},
    ]
    narr_groups = group_lines_for_same_speaker(narr_lines, max_chars=160, max_lines=4)
    assert [[x["id"] for x in g] for g in narr_groups] == [["n1", "n2"]]


def test_drama3_stable_voice_seed():
    from inkvoice.tts.drama3_tts import _stable_voice_seed

    s1 = _stable_voice_seed("voice_a")
    s2 = _stable_voice_seed("voice_a")
    s3 = _stable_voice_seed("voice_a", seed_offset=1)
    s4 = _stable_voice_seed("voice_b")
    assert s1 == s2
    assert s3 == s1 + 1
    assert s1 != s4


def test_chinese_tts_normalization_and_long_text_split():
    from inkvoice.tts.text_norm import normalize_tts_for_speech, split_long_tts_text

    src = "2026年第128章，甲VS乙胜率35.5%，<short pause> 共1000人。"
    norm = normalize_tts_for_speech(src)
    assert "二零二六年" in norm
    assert "第一百二十八章" in norm
    assert "甲对阵乙" in norm
    assert "百分之三十五点五" in norm
    assert "一千人" in norm
    assert "<short pause>" in norm

    long_txt = "第一句很长的描写，包含很多细节。" * 15
    segs = split_long_tts_text(long_txt, max_chars=90)
    assert len(segs) >= 3
    assert all(len(s) <= 90 for s in segs)


@pytest.mark.asyncio
async def test_drama3_skips_redundant_silence_retry(monkeypatch):
    from inkvoice.tts.drama3_tts import Drama3TTSClient
    from inkvoice.tts.synthesizer import _should_retry_qc

    client = Drama3TTSClient(base_url="http://127.0.0.1:8879", timeout=120.0)
    assert client.handles_silence_retry is True
    assert _should_retry_qc(client, "音频几乎静音（RMS 过低）") is False
    assert _should_retry_qc(client, "语速异常过快或疑似漏读（30ms/字）") is True

    seen_timeouts: list[float | None] = []

    async def fake_poll(self, http_client, job_id, *, timeout=None):
        seen_timeouts.append(timeout)
        return _make_wav_bytes(300)

    class StubClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def get(self, url: str):
            req = httpx.Request("GET", f"http://127.0.0.1:8879{url}")
            if url == "/api/instance":
                return httpx.Response(200, request=req, json={"app": "drama3-studio"})
            if url == "/api/model":
                return httpx.Response(200, request=req, json={"selected_ready": True, "selected_directory": "checkpoints/drama-3"})
            if url == "/api/voices":
                return httpx.Response(200, request=req, json={"voices": [{"id": "narrator_1"}]})
            return httpx.Response(404, request=req)

        async def post(self, url: str, json: dict | None = None, files=None, data=None):
            req = httpx.Request("POST", f"http://127.0.0.1:8879{url}")
            if url == "/api/jobs":
                return httpx.Response(202, request=req, json={"id": "job_scene"})
            return httpx.Response(404, request=req)

    monkeypatch.setattr("inkvoice.tts.drama3_tts.httpx.AsyncClient", lambda *a, **kw: StubClient())
    monkeypatch.setattr(Drama3TTSClient, "_poll_job_wav", fake_poll)

    await client.synthesize_multi_speaker(
        turns=[("S1", "你好。"), ("S2", "你好呀。")],
        speaker_voices={"S1": "narrator_1", "S2": "narrator_1"},
    )
    assert len(seen_timeouts) == 1
    assert seen_timeouts[0] is not None and seen_timeouts[0] >= 600.0
