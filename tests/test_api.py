"""FastAPI 端到端接口与 Gemini 3.8 TTS SDK 调用协议集成测试。"""

from __future__ import annotations

import base64
import io
import math
import struct
import wave
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient

from inkvoice import db
from inkvoice.main import app


def _dummy_wav_bytes() -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(24000)
        frames = bytearray()
        for i in range(6000):
            frames.extend(struct.pack("<h", int(5000 * math.sin(2 * math.pi * 330 * i / 24000))))
        wf.writeframes(bytes(frames))
    return buf.getvalue()


def test_api_end_to_end_with_mocked_gemini(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("INKVOICE_DATA_DIR", str(tmp_path / "data"))
    db.init_db()

    captured_calls: list[dict] = []
    wav_b64 = base64.b64encode(_dummy_wav_bytes()).decode("ascii")

    class FakeVoices:
        def list(self, **kwargs):
            return SimpleNamespace(voices=[])

        def create(self, **kwargs):
            captured_calls.append({"fn": "voices.create", "kwargs": kwargs})
            return SimpleNamespace(
                id="voice_mock_12345",
                sample_audio=SimpleNamespace(data=wav_b64, mime_type="audio/wav"),
            )

    class FakeInteractions:
        def create(self, **kwargs):
            captured_calls.append({"fn": "interactions.create", "kwargs": kwargs})
            return SimpleNamespace(
                output_audio=SimpleNamespace(data=wav_b64, mime_type="audio/wav"),
                steps=[],
            )

    class FakeGenaiClient:
        def __init__(self, **kwargs):
            self.voices = FakeVoices()
            self.interactions = FakeInteractions()

    monkeypatch.setattr("inkvoice.tts.gemini_tts.genai.Client", FakeGenaiClient)

    with TestClient(app) as client:
        # 1. 更新配置
        r = client.put(
            "/api/settings",
            json={"tts_provider": "gemini_native", "gemini_api_key": "fake-gemini-key", "llm_api_key": "fake-llm-key"},
        )
        assert r.status_code == 200

        # 2. 创建项目并一次上传多本 TXT
        r = client.post("/api/projects", json={"title": "多卷测试小说", "author": "测试君"})
        assert r.status_code == 200
        pid = r.json()["project"]["id"]

        files = [
            ("files", ("第一卷.txt", "第一章 初遇\n“你好！”少年笑道。\n".encode("utf-8"), "text/plain")),
            ("files", ("第二卷.txt", "第二章 离别\n秋风萧瑟，众人挥手作别。\n".encode("utf-8"), "text/plain")),
        ]
        r = client.post(f"/api/projects/{pid}/files", files=files)
        assert r.status_code == 200
        data = r.json()
        assert len(data["source_files"]) == 2
        assert len(data["chapters"]) == 2

        # 3. 创建角色并触发 Voice Design
        r = client.post(
            f"/api/projects/{pid}/characters",
            json={
                "canonical_name": "少年",
                "role_tier": "major",
                "gender": "male",
                "voice_prompt": "A bright youthful Mandarin-speaking male in his late teens.",
                "voice_description_zh": "清亮少年音",
            },
        )
        assert r.status_code == 200
        char_id = r.json()["character"]["id"]

        r = client.post(f"/api/characters/{char_id}/design-voice", json={})
        assert r.status_code == 200
        assert r.json()["character"]["voice_id"] == "voice_mock_12345"

        # 验证 voices.create 协议
        vc = [c for c in captured_calls if c["fn"] == "voices.create"][0]["kwargs"]
        assert vc["store"] is True
        assert vc["voice"]["model"] == "gemini-3.8-flash-tts"
        assert vc["voice"]["type"] == "prompted"
        assert vc["voice"]["language_code"] == "zh-CN"

        # 4. 插入台词并单句合成，验证 speech_metadata 协议
        chap_id = data["chapters"][0]["id"]
        r = client.post(
            f"/api/chapters/{chap_id}/lines",
            json={
                "speaker_name": "少年",
                "character_id": char_id,
                "source_text": "“你好！”",
                "tts_text": "<chuckle> 你好！",
                "emotion_zh": "开朗微笑",
                "style": "warm and cheerful",
            },
        )
        assert r.status_code == 200
        line_id = r.json()["line"]["id"]

        r = client.post(f"/api/lines/{line_id}/synthesize")
        assert r.status_code == 200
        assert r.json()["line"]["synth_status"] == "done"

        ic = [c for c in captured_calls if c["fn"] == "interactions.create"][0]["kwargs"]
        assert ic["model"] == "gemini-3.8-flash-tts"
        assert ic["response_format"] == {"type": "audio", "mime_type": "audio/wav"}
        assert ic["generation_config"]["speech_config"] == [{"voice": "voice_mock_12345"}]
        ann = ic["input"][0]["content"][0]["annotations"][0]
        assert ann == {"type": "speech_metadata", "style": "warm and cheerful"}

        # 5. 获取音频流
        r = client.get(f"/api/audio/line/{line_id}")
        assert r.status_code == 200
        assert r.content[:4] == b"RIFF"


def test_async_job_routes_create_tasks_cleanly(tmp_path: Path, monkeypatch):
    """确保后台任务启动路由均运行在异步事件循环内，不再触发 RuntimeError: no running event loop。"""
    import time

    monkeypatch.setenv("INKVOICE_DATA_DIR", str(tmp_path / "data"))
    db.init_db()

    class FakeLLM:
        def __init__(self, *args, **kwargs):
            pass

        async def chat_json(self, system_prompt: str, user_prompt: str, **kwargs):
            if "characters_seen" in system_prompt:
                return {
                    "synopsis": "少年初入青云门。",
                    "scene_mood": "紧张期待",
                    "pov_hint": "第三人称旁白",
                    "characters_seen": [{"name": "林风", "aliases": [], "gender": "male", "age_group": "teen", "personality": "坚毅", "vocal_clues": "", "dialogue_count": 1}],
                }
            if "archetype_key" in system_prompt:
                return {
                    "genre": "仙侠",
                    "narrator_pov": "third_person",
                    "characters": [
                        {"canonical_name": "旁白", "aliases": [], "role_tier": "narrator", "gender": "male", "age_group": "adult", "personality": "沉稳", "vocal_clues": "", "voice_description_zh": "沉稳旁白", "voice_prompt": "Warm male narrator.", "archetype_key": "", "estimated_lines": 5},
                        {"canonical_name": "林风", "aliases": [], "role_tier": "major", "gender": "male", "age_group": "teen", "personality": "坚毅", "vocal_clues": "", "voice_description_zh": "少年音", "voice_prompt": "Youthful male.", "archetype_key": "", "estimated_lines": 5},
                    ],
                }
            return {
                "lines": [
                    {"speaker": "林风", "source_text": "“我来了。”", "tts_text": "我来了。", "emotion_zh": "坚定", "style": "firm", "pause_after_ms": 300},
                ]
            }

    class FakeTTS:
        async def synthesize_line(self, **kwargs):
            return _dummy_wav_bytes()

    monkeypatch.setattr("inkvoice.llm.analyzer.OpenAICompatibleClient", FakeLLM)
    monkeypatch.setattr("inkvoice.llm.director.OpenAICompatibleClient", FakeLLM)
    monkeypatch.setattr("inkvoice.tts.synthesizer.build_tts_client_from_settings", lambda: (FakeTTS(), 2))

    with TestClient(app) as client:
        client.put("/api/settings", json={"tts_provider": "gemini_native", "llm_api_key": "sk-test", "gemini_api_key": "sk-test"})
        pid = client.post("/api/projects", json={"title": "异步任务回归测试"}).json()["project"]["id"]
        up = client.post(
            f"/api/projects/{pid}/files",
            files=[("files", ("ch1.txt", "第一章 初遇\n“我来了。”\n".encode("utf-8"), "text/plain"))],
        ).json()
        chap_id = up["chapters"][0]["id"]

        for endpoint, payload in [
            (f"/api/projects/{pid}/analyze", {"force": False, "chapter_ids": [chap_id]}),
            (f"/api/projects/{pid}/direct", {"chapter_ids": [chap_id], "force": True, "enable_review": False}),
            (f"/api/projects/{pid}/synthesize", {"chapter_ids": [chap_id]}),
        ]:
            resp = client.post(endpoint, json=payload)
            assert resp.status_code == 200, resp.text
            jid = resp.json()["job"]["id"]
            for _ in range(30):
                st = client.get(f"/api/jobs/{jid}").json()["job"]
                if st["status"] in ("completed", "failed", "cancelled"):
                    break
                time.sleep(0.05)
            assert st["status"] == "completed", st


def test_list_available_models_endpoint(tmp_path: Path, monkeypatch):
    import httpx

    monkeypatch.setenv("INKVOICE_DATA_DIR", str(tmp_path / "data"))
    db.init_db()

    class FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def get(self, url: str, headers: dict | None = None, params: dict | None = None):
            req = httpx.Request("GET", url)
            if url.endswith("/models"):
                return httpx.Response(
                    200,
                    request=req,
                    json={"data": [{"id": "gemini-3.8-flash"}, {"id": "gemini-3.8-flash-tts"}, {"id": "gpt-4o"}]},
                )
            return httpx.Response(404, request=req, text="not found")

    monkeypatch.setattr("inkvoice.routers.settings.httpx.AsyncClient", FakeAsyncClient)

    with TestClient(app) as client:
        r_llm = client.post(
            "/api/settings/list-models?target=llm",
            json={"llm_base_url": "https://relay.example.com/v1", "llm_api_key": "sk-test"},
        )
        assert r_llm.status_code == 200
        assert r_llm.json()["models"] == ["gemini-3.8-flash", "gemini-3.8-flash-tts", "gpt-4o"]

        r_tts = client.post(
            "/api/settings/list-models?target=tts",
            json={
                "tts_provider": "gemini_relay",
                "gemini_base_url": "https://relay.example.com",
                "gemini_api_key": "sk-test",
            },
        )
        assert r_tts.status_code == 200
        assert r_tts.json()["count"] == 3


def test_auto_assign_voices_endpoint(tmp_path: Path):
    monkeypatch_dir = tmp_path / "data"
    import os
    os.environ["INKVOICE_DATA_DIR"] = str(monkeypatch_dir)
    db.init_db()

    with TestClient(app) as client:
        client.put(
            "/api/settings",
            json={
                "tts_provider": "openai_compatible",
                "tts_openai_voices": "真人_男_中年_01,真人_女_少年_02,真人_男_少年_03",
                "llm_api_key": "",
            },
        )
        pid = client.post("/api/projects", json={"title": "智能选角测试"}).json()["project"]["id"]
        c_narr = client.post(
            f"/api/projects/{pid}/characters",
            json={"canonical_name": "旁白", "role_tier": "narrator", "gender": "male", "age_group": "adult"},
        ).json()["character"]
        c_girl = client.post(
            f"/api/projects/{pid}/characters",
            json={"canonical_name": "少女", "role_tier": "major", "gender": "female", "age_group": "teen"},
        ).json()["character"]

        r = client.post(f"/api/projects/{pid}/auto-assign-voices")
        assert r.status_code == 200
        by_id = {c["id"]: c["voice_id"] for c in r.json()["characters"]}
        assert by_id[c_narr["id"]] == "真人_男_中年_01"
        assert by_id[c_girl["id"]] == "真人_女_少年_02"

        # 当男声已被占用、仍有未用过的女声时，新增男性龙套（警备士兵）也必须复用男声，绝不能被分配未用过的女声
        c_soldier1 = client.post(
            f"/api/projects/{pid}/characters",
            json={"canonical_name": "警备士兵甲", "role_tier": "minor", "gender": "male", "age_group": "adult"},
        ).json()["character"]
        c_soldier2 = client.post(
            f"/api/projects/{pid}/characters",
            json={"canonical_name": "警备士兵乙", "role_tier": "minor", "gender": "male", "age_group": "adult"},
        ).json()["character"]
        r2 = client.post(f"/api/projects/{pid}/auto-assign-voices")
        assert r2.status_code == 200
        by_id2 = {c["id"]: c["voice_id"] for c in r2.json()["characters"]}
        assert "男" in by_id2[c_soldier1["id"]]
        assert "男" in by_id2[c_soldier2["id"]]

        # only_unassigned=true 应保留真实定制音色与有效音色，但会替换掉分析阶段留下的占位 prebuilt 音色（如 Puck）
        db.update_character(c_narr["id"], voice_id="custom_design_01", voice_source="voice_design")
        c_new = client.post(
            f"/api/projects/{pid}/characters",
            json={"canonical_name": "新配角", "role_tier": "supporting", "gender": "female", "age_group": "teen"},
        ).json()["character"]
        db.update_character(c_new["id"], voice_id="Puck", voice_source="voice_design")
        r3 = client.post(f"/api/projects/{pid}/auto-assign-voices?only_unassigned=true")
        assert r3.status_code == 200
        assert r3.json()["updated"] == 1
        assert r3.json()["skipped"] >= 4
        by_id3 = {c["id"]: c["voice_id"] for c in r3.json()["characters"]}
        assert by_id3[c_narr["id"]] == "custom_design_01"
        assert by_id3[c_new["id"]] == "真人_女_少年_02"

        # 龙套在发生音色复用时，应避开主角已占用的音色，优先复用其他配角/龙套音色
        from inkvoice.routers.cast import _heuristic_match_voice

        chosen = _heuristic_match_voice(
            {"role_tier": "minor", "gender": "male", "age_group": "adult"},
            ["真人_男_主角", "真人_男_路人甲"],
            used={"真人_男_主角", "真人_男_路人甲"},
            avoid_voices={"真人_男_主角"},
        )
        assert chosen == "真人_男_路人甲"


def test_one_click_generate_end_to_end(tmp_path: Path, monkeypatch):
    import time

    monkeypatch.setenv("INKVOICE_DATA_DIR", str(tmp_path / "data"))
    db.init_db()

    class FakeLLM:
        def __init__(self, *args, **kwargs):
            pass

        async def chat_json(self, system_prompt: str, user_prompt: str, **kwargs):
            if "characters_seen" in system_prompt:
                return {
                    "synopsis": "少年出发。",
                    "scene_mood": "平静",
                    "pov_hint": "第三人称旁白",
                    "characters_seen": [{"name": "林风", "aliases": [], "gender": "male", "age_group": "teen", "personality": "沉稳", "vocal_clues": "", "dialogue_count": 1}],
                }
            if "archetype_key" in system_prompt:
                return {
                    "genre": "玄幻",
                    "narrator_pov": "third_person",
                    "characters": [
                        {"canonical_name": "旁白", "aliases": [], "role_tier": "narrator", "gender": "male", "age_group": "adult", "personality": "沉稳", "vocal_clues": "", "voice_description_zh": "沉稳旁白", "voice_prompt": "Warm male.", "archetype_key": "", "estimated_lines": 5},
                        {"canonical_name": "林风", "aliases": [], "role_tier": "major", "gender": "male", "age_group": "teen", "personality": "沉稳", "vocal_clues": "", "voice_description_zh": "少年音", "voice_prompt": "Youthful male.", "archetype_key": "", "estimated_lines": 5},
                    ],
                }
            return {
                "lines": [
                    {"speaker": "林风", "source_text": "“我来了。”", "tts_text": "我来了。", "emotion_zh": "坚定", "style": "firm", "pause_after_ms": 300},
                ]
            }

    class FakeTTS:
        async def synthesize_line(self, **kwargs):
            return _dummy_wav_bytes()

    monkeypatch.setattr("inkvoice.llm.analyzer.OpenAICompatibleClient", FakeLLM)
    monkeypatch.setattr("inkvoice.llm.director.OpenAICompatibleClient", FakeLLM)
    monkeypatch.setattr("inkvoice.tts.synthesizer.build_tts_client_from_settings", lambda: (FakeTTS(), 2))

    with TestClient(app) as client:
        client.put("/api/settings", json={"tts_provider": "gemini_native", "llm_api_key": "sk-test", "gemini_api_key": "sk-test"})
        pid = client.post("/api/projects", json={"title": "一键生成测试书"}).json()["project"]["id"]
        client.post(
            f"/api/projects/{pid}/files",
            files=[("files", ("ch1.txt", "第一章 初遇\n“我来了。”\n".encode("utf-8"), "text/plain"))],
        )
        r = client.post(f"/api/projects/{pid}/one-click-generate", json={"formats": ["mp3", "lrc"], "enable_review": False})
        assert r.status_code == 200, r.text
        jid = r.json()["job"]["id"]
        for _ in range(40):
            st = client.get(f"/api/jobs/{jid}").json()["job"]
            if st["status"] in ("completed", "failed", "cancelled"):
                break
            time.sleep(0.05)
        assert st["status"] == "completed", st
        exports = client.get(f"/api/projects/{pid}/exports").json()["files"]
        assert any(f["filename"].endswith(".mp3") for f in exports)


def test_batch_delete_lines(tmp_path: Path):
    import os
    os.environ["INKVOICE_DATA_DIR"] = str(tmp_path / "data")
    db.init_db()

    with TestClient(app) as client:
        pid = client.post("/api/projects", json={"title": "批量删除测试"}).json()["project"]["id"]
        up = client.post(
            f"/api/projects/{pid}/files",
            files=[("files", ("c1.txt", "第一章\n第一句。\n".encode("utf-8"), "text/plain"))],
        ).json()
        cid = up["chapters"][0]["id"]
        l1 = client.post(f"/api/chapters/{cid}/lines", json={"speaker_name": "旁白", "source_text": "1", "tts_text": "1"}).json()["line"]["id"]
        l2 = client.post(f"/api/chapters/{cid}/lines", json={"speaker_name": "旁白", "source_text": "2", "tts_text": "2"}).json()["line"]["id"]
        l3 = client.post(f"/api/chapters/{cid}/lines", json={"speaker_name": "旁白", "source_text": "3", "tts_text": "3"}).json()["line"]["id"]

        r = client.post("/api/lines/batch-delete", json={"line_ids": [l1, l2]})
        assert r.status_code == 200
        assert r.json()["deleted"] == 2
        left = client.get(f"/api/chapters/{cid}/lines").json()["lines"]
        assert [x["id"] for x in left] == [l3]


def test_bugfixes_preserve_voice_and_invalidate_shared_audio(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("INKVOICE_DATA_DIR", str(tmp_path / "data"))
    db.init_db()

    with TestClient(app) as client:
        pid = client.post("/api/projects", json={"title": "回归测试"}).json()["project"]["id"]
        up = client.post(
            f"/api/projects/{pid}/files",
            files=[("files", ("c1.txt", "第一章\n内容。\n".encode("utf-8"), "text/plain"))],
        ).json()
        cid = up["chapters"][0]["id"]

        # 1. upsert_character 不覆盖已有有效音色与定制来源
        ch = db.upsert_character(pid, "林风", voice_id="d3_voice_1", voice_source="prebuilt")
        ch_after = db.upsert_character(pid, "林风", voice_id="Puck", voice_source="voice_design")
        assert ch_after["voice_id"] == "d3_voice_1"
        assert ch_after["voice_source"] == "prebuilt"

        # 2. 修改或删除共享合并音频的其中一句，应同步将同组关联句重置为 pending
        l1 = client.post(
            f"/api/chapters/{cid}/lines",
            json={"speaker_name": "林风", "character_id": ch["id"], "source_text": "第一句", "tts_text": "第一句"},
        ).json()["line"]["id"]
        l2 = client.post(
            f"/api/chapters/{cid}/lines",
            json={"speaker_name": "林风", "character_id": ch["id"], "source_text": "第二句", "tts_text": "第二句"},
        ).json()["line"]["id"]
        shared = str(tmp_path / "shared.wav")
        db.update_script_line(l1, audio_path=shared, duration_ms=1000, synth_status="done")
        db.update_script_line(l2, audio_path=shared, duration_ms=0, synth_status="done")

        r_upd = client.put(f"/api/lines/{l2}", json={"tts_text": "第二句改了"})
        assert r_upd.status_code == 200
        lines_now = {x["id"]: x for x in client.get(f"/api/chapters/{cid}/lines").json()["lines"]}
        assert lines_now[l1]["synth_status"] == "pending"
        assert lines_now[l1]["audio_path"] == ""
        assert lines_now[l2]["synth_status"] == "pending"
        assert lines_now[l2]["audio_path"] == ""

        # 3. 角色更换音色后，其已合成台词应自动标为 pending
        db.update_script_line(l1, audio_path=shared, duration_ms=1000, synth_status="done")
        r_ch = client.put(f"/api/characters/{ch['id']}", json={"voice_id": "d3_voice_2"})
        assert r_ch.status_code == 200
        l1_after = db.get_script_line(l1)
        assert l1_after is not None
        assert l1_after["synth_status"] == "pending"
        assert l1_after["audio_path"] == ""

        # 4. 清空指定章节已合成语音：删除磁盘文件并重置为 pending，保留台词内容
        wav_file = tmp_path / "line_audio.wav"
        wav_file.write_bytes(b"RIFFtest")
        db.update_script_line(l1, audio_path=str(wav_file), duration_ms=1200, synth_status="done")
        r_clear = client.post(f"/api/projects/{pid}/audio/clear", json={"chapter_ids": [cid]})
        assert r_clear.status_code == 200
        assert r_clear.json()["cleared"] >= 1
        assert not wav_file.exists()
        l1_cleared = db.get_script_line(l1)
        assert l1_cleared is not None
        assert l1_cleared["tts_text"] == "第一句"
        assert l1_cleared["synth_status"] == "pending"
        assert l1_cleared["audio_path"] == ""

