"""测试 LLM JSON 容错提取、行内标签白名单清洗与原文覆盖率校验。"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from openai import BadRequestError

from inkvoice import db
from inkvoice.llm.analyzer import analyze_project
from inkvoice.llm.client import OpenAICompatibleClient, extract_json_payload
from inkvoice.llm.director import (
    check_verbatim_coverage,
    merge_consecutive_speaker_lines,
    sanitize_style,
    sanitize_tts_text,
)


def test_extract_json_payload_handles_think_and_fences():
    raw = """<think>
让我先分析一下这段剧情……
</think>
```json
{
  "lines": [
    {"speaker": "旁白", "source_text": "夜色如墨。", "tts_text": "夜色如墨。"},
  ]
}
```"""
    parsed = extract_json_payload(raw)
    assert parsed["lines"][0]["speaker"] == "旁白"


def test_extract_json_payload_salvages_truncated_lines():
    truncated = """{
  "lines": [
    {"speaker": "旁白", "source_text": "第一句。", "tts_text": "第一句。"},
    {"speaker": "林风", "source_text": "“走！”", "tts_text": "走！"},
    {"speaker": "苏晴", "source_text": "还没有闭合"""
    parsed = extract_json_payload(truncated)
    assert len(parsed["lines"]) == 2

    # 顶层数组被截断时也能抢救完整对象
    top_arr = """[
  {"speaker": "旁白", "source_text": "第一句。", "tts_text": "第一句。"},
  {"speaker": "林风", "source_text": "还没写完"""
    parsed_arr = extract_json_payload(top_arr)
    assert isinstance(parsed_arr, list)
    assert len(parsed_arr) == 1
    assert parsed_arr[0]["speaker"] == "旁白"

    # assignments 对象被截断时也能抢救已完整的键值对
    trunc_assign = """{
  "assignments": {
    "chr_1": "voice_a",
    "chr_2": "voice_b",
    "chr_3": "voice_trunc"""
    parsed_assign = extract_json_payload(trunc_assign)
    assert parsed_assign == {"assignments": {"chr_1": "voice_a", "chr_2": "voice_b"}}
    assert parsed["lines"][1]["speaker"] == "林风"


def test_sanitize_tts_text_keeps_whitelist_and_strips_hallucinated_sfx():
    text = "<sigh> 你真的要走吗？<footsteps> <SHORT PAUSE> 我等你回来。<door slam>"
    cleaned = sanitize_tts_text(text)
    assert "<sigh>" in cleaned
    assert "<short pause>" in cleaned
    assert "<footsteps>" not in cleaned
    assert "<door slam>" not in cleaned


def test_sanitize_style_truncates_long_blocks():
    long_style = "word " * 30
    cleaned = sanitize_style(long_style)
    assert len(cleaned) <= 80
    assert sanitize_style("daily routine") == ""
    assert sanitize_style("Ordinary Tone.") == ""
    assert sanitize_style("rushed, breathless, slightly raised pitch") == "rushed, breathless, slightly raised pitch"


def test_check_verbatim_coverage():
    raw_chunk = "“你别走！”林霜喊道，眼里满是不舍。"
    good_lines = [
        {"source_text": "“你别走！”"},
        {"source_text": "林霜喊道，眼里满是不舍。"},
    ]
    bad_lines = [{"source_text": "林霜喊道。"}]
    assert check_verbatim_coverage(raw_chunk, good_lines) >= 0.99
    assert check_verbatim_coverage(raw_chunk, bad_lines) < 0.5


@pytest.mark.asyncio
async def test_llm_client_retries_retriable_upstream_400(monkeypatch):
    calls = 0

    async def fake_sleep(_sec: float):
        return None

    class FakeCompletions:
        async def create(self, **kwargs):
            nonlocal calls
            calls += 1
            if calls == 1:
                req = httpx.Request("POST", "https://relay.example.com/v1/chat/completions")
                resp = httpx.Response(400, request=req, json={"error": {"message": "API key not valid"}})
                raise BadRequestError("Error code: 400 - API key not valid. Please pass a valid API key.", response=resp, body=None)
            if kwargs.get("stream"):
                async def _gen():
                    yield SimpleNamespace(
                        choices=[SimpleNamespace(delta=SimpleNamespace(content='{"ok": true}'))]
                    )
                return _gen()
            return SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content='{"ok": true}'))]
            )

    monkeypatch.setattr("inkvoice.llm.client.asyncio.sleep", fake_sleep)
    client = OpenAICompatibleClient(base_url="https://relay.example.com/v1", api_key="sk-test", model="gemini-4-hydrogen")
    client.client.chat.completions = FakeCompletions()  # type: ignore[assignment]

    res = await client.chat_json("sys", "user")
    assert res == {"ok": True}
    assert calls == 2


@pytest.mark.asyncio
async def test_analyzer_packs_multiple_chapters_into_single_batch(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("INKVOICE_DATA_DIR", str(tmp_path / "data"))
    db.init_db()
    db.update_settings({"llm_api_key": "sk-test", "llm_analyze_chunk_chars": "25000"})

    proj = db.create_project(title="批量喂入测试书")
    p_dir = db.project_dir(proj["id"])
    db.add_source_file_with_chapters(
        proj["id"],
        "test.txt",
        "txt",
        str(p_dir / "sources" / "test.txt"),
        [
            {"volume_title": "卷一", "title": "第一章", "raw_text": "“走！”林风说道。"},
            {"volume_title": "卷一", "title": "第二章", "raw_text": "“好。”苏晴点头。"},
            {"volume_title": "卷一", "title": "第三章", "raw_text": "夜色降临了。"},
        ],
    )
    chapters = db.list_chapters(proj["id"])
    prompts_seen: list[str] = []

    class FakeLLM:
        def __init__(self, *args, **kwargs):
            pass

        async def chat_json(self, system_prompt: str, user_prompt: str, **kwargs):
            prompts_seen.append(system_prompt)
            if "chapters" in system_prompt and "characters_seen" in system_prompt:
                return {
                    "chapters": [
                        {"chapter_id": ch["id"], "title": ch["title"], "synopsis": f"{ch['title']}梗概", "scene_mood": "紧张"}
                        for ch in chapters
                    ],
                    "pov_hint": "第三人称旁白",
                    "characters_seen": [{"name": "林风", "aliases": [], "gender": "male", "age_group": "teen", "personality": "果决", "vocal_clues": "", "dialogue_count": 2}],
                }
            return {
                "genre": "玄幻",
                "narrator_pov": "third_person",
                "characters": [
                    {"canonical_name": "旁白", "aliases": [], "role_tier": "narrator", "gender": "male", "age_group": "adult", "personality": "沉稳", "vocal_clues": "", "voice_description_zh": "沉稳旁白", "voice_prompt": "Warm male narrator.", "archetype_key": "", "estimated_lines": 10},
                    {"canonical_name": "林风", "aliases": [], "role_tier": "major", "gender": "male", "age_group": "teen", "personality": "果决", "vocal_clues": "", "voice_description_zh": "少年音", "voice_prompt": "Youthful male.", "archetype_key": "", "estimated_lines": 5},
                ],
            }

    monkeypatch.setattr("inkvoice.llm.analyzer.OpenAICompatibleClient", FakeLLM)
    res = await analyze_project(proj["id"])
    assert res["chapters_analyzed"] == 3
    # 1 次 Pass A1 批量请求 + 1 次 Pass A2 选角汇总请求 = 2 次
    assert len(prompts_seen) == 2
    refreshed = db.list_chapters(proj["id"])
    assert all(c["analysis_status"] == "done" and "梗概" in c["synopsis"] for c in refreshed)


def test_merge_consecutive_speaker_lines():
    lines = [
        {"speaker_name": "旁白", "character_id": "c1", "source_text": "第一句。", "tts_text": "第一句。", "style": "", "pause_after_ms": 300},
        {"speaker_name": "旁白", "character_id": "c1", "source_text": "第二句。", "tts_text": "第二句。", "style": "", "pause_after_ms": 500},
        {"speaker_name": "旁白", "character_id": "c1", "source_text": "第三句。", "tts_text": "第三句。", "style": "", "pause_after_ms": 300},
        {"speaker_name": "林风", "character_id": "c2", "source_text": "走吧。", "tts_text": "走吧。", "style": "firm", "pause_after_ms": 300},
    ]
    merged = merge_consecutive_speaker_lines(lines, max_chars=400)
    assert len(merged) == 2
    assert merged[0]["speaker_name"] == "旁白"
    assert "<short pause>" in merged[0]["tts_text"]
    assert merged[1]["speaker_name"] == "林风"


@pytest.mark.asyncio
async def test_llm_client_falls_back_to_next_model(monkeypatch):
    import httpx
    from openai import RateLimitError
    from inkvoice.llm.client import OpenAICompatibleClient

    async def _fast_sleep(_):
        return None

    monkeypatch.setattr("inkvoice.llm.client.asyncio.sleep", _fast_sleep)

    client = OpenAICompatibleClient(
        base_url="https://relay.example.com/v1",
        api_key="sk-test",
        model="model-primary, model-backup",
    )
    assert client.models == ["model-primary", "model-backup"]

    called_models: list[str] = []

    class FakeChunk:
        def __init__(self, text: str):
            delta = type("D", (), {"content": text})()
            choice = type("C", (), {"delta": delta})()
            self.choices = [choice]

    class FakeStream:
        def __init__(self, text: str):
            self._items = [FakeChunk(text)]

        def __aiter__(self):
            self._idx = 0
            return self

        async def __anext__(self):
            if self._idx >= len(self._items):
                raise StopAsyncIteration
            item = self._items[self._idx]
            self._idx += 1
            return item

    async def fake_create(**kwargs):
        m = kwargs["model"]
        called_models.append(m)
        if m == "model-primary":
            req = httpx.Request("POST", "https://relay.example.com/v1/chat/completions")
            resp = httpx.Response(429, request=req)
            raise RateLimitError("rate limited", response=resp, body={"error": "429"})
        return FakeStream('{"ok": true, "used": "backup"}')

    monkeypatch.setattr(client.client.chat.completions, "create", fake_create)
    res = await client.chat_json("sys", "user")
    assert res == {"ok": True, "used": "backup"}
    assert client.last_used_model == "model-backup"
    assert called_models.count("model-primary") == 4
    assert called_models[-1] == "model-backup"


@pytest.mark.asyncio
async def test_llm_client_respects_custom_retries_and_fallback_toggle(monkeypatch):
    import httpx
    from openai import RateLimitError
    from inkvoice.llm.client import OpenAICompatibleClient

    async def _fast_sleep(_):
        return None

    monkeypatch.setattr("inkvoice.llm.client.asyncio.sleep", _fast_sleep)

    # 1. 开启轮询 + 自定义重试 1 次（共尝试 2 次后切换第二模型）
    called_a: list[str] = []

    class FakeChunk:
        def __init__(self, text: str):
            self.choices = [type("C", (), {"delta": type("D", (), {"content": text})()})()]

    class FakeStream:
        def __init__(self, text: str):
            self._items = [FakeChunk(text)]

        def __aiter__(self):
            self._idx = 0
            return self

        async def __anext__(self):
            if self._idx >= len(self._items):
                raise StopAsyncIteration
            item = self._items[self._idx]
            self._idx += 1
            return item

    c1 = OpenAICompatibleClient.from_settings(
        {
            "llm_base_url": "https://relay.example.com/v1",
            "llm_api_key": "sk-test",
            "llm_model": "m1, m2",
            "llm_model_fallback": "true",
            "llm_max_retries": "1",
        }
    )

    async def fake_create_a(**kwargs):
        m = kwargs["model"]
        called_a.append(m)
        if m == "m1":
            req = httpx.Request("POST", "https://relay.example.com/v1/chat/completions")
            raise RateLimitError("429", response=httpx.Response(429, request=req), body={})
        return FakeStream('{"ok": true}')

    monkeypatch.setattr(c1.client.chat.completions, "create", fake_create_a)
    res = await c1.chat_json("sys", "user")
    assert res == {"ok": True}
    assert called_a == ["m1", "m1", "m2"]

    # 2. 关闭轮询 + 重试 0 次（仅尝试第一个模型 1 次即失败）
    called_b: list[str] = []
    c2 = OpenAICompatibleClient.from_settings(
        {
            "llm_base_url": "https://relay.example.com/v1",
            "llm_api_key": "sk-test",
            "llm_model": "m1, m2",
            "llm_model_fallback": "false",
            "llm_max_retries": "0",
        }
    )

    async def fake_create_b(**kwargs):
        called_b.append(kwargs["model"])
        req = httpx.Request("POST", "https://relay.example.com/v1/chat/completions")
        raise RateLimitError("429", response=httpx.Response(429, request=req), body={})

    monkeypatch.setattr(c2.client.chat.completions, "create", fake_create_b)
    with pytest.raises(RuntimeError):
        await c2.chat_json("sys", "user")
    assert called_b == ["m1"]

    # 3. 交替轮询模式 (round_robin) + 3 个模型 + 重试 2 次（最多 3 轮：1->2->3->1->2->3）
    called_c: list[str] = []
    c3 = OpenAICompatibleClient.from_settings(
        {
            "llm_base_url": "https://relay.example.com/v1",
            "llm_api_key": "sk-test",
            "llm_model": "m1, m2, m3",
            "llm_model_fallback": "true",
            "llm_fallback_mode": "round_robin",
            "llm_max_retries": "2",
        }
    )

    async def fake_create_c(**kwargs):
        m = kwargs["model"]
        called_c.append(m)
        if len(called_c) < 6:
            req = httpx.Request("POST", "https://relay.example.com/v1/chat/completions")
            raise RateLimitError("429", response=httpx.Response(429, request=req), body={})
        return FakeStream('{"ok": true, "round": 2}')

    monkeypatch.setattr(c3.client.chat.completions, "create", fake_create_c)
    res_c = await c3.chat_json("sys", "user")
    assert res_c == {"ok": True, "round": 2}
    assert called_c == ["m1", "m2", "m3", "m1", "m2", "m3"]


@pytest.mark.asyncio
async def test_direct_chapters_streams_chunks_when_review_disabled(tmp_path, monkeypatch):
    from inkvoice import db
    from inkvoice.llm.director import direct_chapters

    monkeypatch.setenv("INKVOICE_DATA_DIR", str(tmp_path / "data"))
    db.init_db()
    db.update_settings(
        {
            "llm_base_url": "https://relay.example.com/v1",
            "llm_api_key": "sk-test",
            "llm_model": "mock-model",
            "llm_direct_chunk_chars": "1000",
        }
    )

    p1 = "甲" * 600
    p2 = "乙" * 600
    proj = db.create_project(title="流式测试")
    p_dir = db.project_dir(proj["id"])
    db.add_source_file_with_chapters(
        proj["id"],
        "a.txt",
        "txt",
        str(p_dir / "sources" / "a.txt"),
        [{"volume_title": "", "title": "第一章 起航", "raw_text": f"{p1}\n\n{p2}"}],
    )
    ch_id = db.list_chapters(proj["id"])[0]["id"]

    call_idx = 0

    async def fake_chat_json(self, system_prompt, user_prompt, temperature=0.2, max_tokens=4096):
        nonlocal call_idx
        call_idx += 1
        txt = p1 if call_idx == 1 else p2
        return {
            "lines": [
                {
                    "speaker": "旁白",
                    "source_text": txt,
                    "tts_text": txt,
                    "emotion_zh": "平静",
                    "style": "",
                    "emotion_intensity": 0,
                    "pause_after_ms": 300,
                }
            ]
        }

    monkeypatch.setattr("inkvoice.llm.director.OpenAICompatibleClient.chat_json", fake_chat_json)

    events: list[tuple[str, int]] = []
    first_chunk_line_ids: list[str] = []

    def on_chunk_done(cid: str):
        lines = db.list_chapter_lines(cid)
        events.append(("chunk", len(lines)))
        if len(events) == 1:
            # 模拟第一段立刻被合成完成
            for ln in lines:
                first_chunk_line_ids.append(ln["id"])
                db.update_script_line(ln["id"], synth_status="done", audio_path="/tmp/fake.wav", duration_ms=1200)

    def on_chapter_done(cid: str):
        events.append(("chapter", len(db.list_chapter_lines(cid))))

    await direct_chapters(
        proj["id"],
        enable_review=False,
        on_chunk_done=on_chunk_done,
        on_chapter_done=on_chapter_done,
    )

    assert [e[0] for e in events] == ["chunk", "chunk", "chapter"]
    assert events[0][1] == 2  # 章节标题 + 第一段
    assert events[1][1] == 3  # 标题 + 第一段 + 第二段（不重复插标题）

    final_lines = db.list_chapter_lines(ch_id)
    assert len(final_lines) == 3
    by_id = {ln["id"]: ln for ln in final_lines}
    # 第一段已合成状态必须完好保留，不能被第二段覆盖
    for lid in first_chunk_line_ids:
        assert by_id[lid]["synth_status"] == "done"
        assert by_id[lid]["audio_path"] == "/tmp/fake.wav"
    assert final_lines[-1]["synth_status"] == "pending"


@pytest.mark.asyncio
async def test_bracket_detection_narrator_clamp_and_divider_filter(tmp_path, monkeypatch):
    from inkvoice import db
    from inkvoice.llm.director import detect_dialogue_brackets, direct_chapters, is_non_speech_divider

    hint = detect_dialogue_brackets(
        '旁白。\n「你好啊！」\n『电话里传来的声音』\n“补充对话”\n【系统广播】\n〈心声〉\n「再见！」\n于是我拉上纸门。'
    )
    assert "「…」" in hint
    assert "『…』" in hint
    assert "“…”" in hint
    assert "【…】" in hint
    assert "〈…〉" in hint
    assert "混用多种括号" in hint
    assert "旁白" in hint
    assert is_non_speech_divider("★O★") is True
    assert is_non_speech_divider("***") is True
    assert is_non_speech_divider("你好啊") is False

    monkeypatch.setenv("INKVOICE_DATA_DIR", str(tmp_path / "data"))
    db.init_db()
    db.update_settings({"llm_api_key": "sk-test", "llm_model": "mock-model"})
    proj = db.create_project(title="轻小说规则测试")
    p_dir = db.project_dir(proj["id"])
    db.add_source_file_with_chapters(
        proj["id"],
        "a.txt",
        "txt",
        str(p_dir / "sources" / "a.txt"),
        [{"volume_title": "", "title": "第一话", "raw_text": "「喂！」「怎么了？」\n于是我便咻砰！地拉上纸门。\n★O★"}],
    )

    prompts_seen: list[str] = []

    async def fake_chat_json(self, system_prompt, user_prompt, temperature=0.2, max_tokens=4096):
        prompts_seen.append(user_prompt)
        return {
            "lines": [
                {"speaker": "旁白", "source_text": "于是我便咻砰！地拉上纸门。", "tts_text": "于是我便咻砰！地拉上纸门。", "emotion_zh": "紧张", "style": "panicked action", "emotion_intensity": 2, "pause_after_ms": 300},
                {"speaker": "旁白", "source_text": "★O★", "tts_text": "★O★", "emotion_zh": "", "style": "", "emotion_intensity": 0, "pause_after_ms": 500},
            ]
        }

    monkeypatch.setattr("inkvoice.llm.director.OpenAICompatibleClient.chat_json", fake_chat_json)
    await direct_chapters(proj["id"], enable_review=False)

    assert any("成对括号/引号内" in p for p in prompts_seen)
    saved = db.list_chapter_lines(db.list_chapters(proj["id"])[0]["id"])
    # ★O★ 被过滤，只剩标题和旁白句；旁白最高压到 intensity=1（保留画面感但不过激），且停顿被拉长到 >=1000
    assert len(saved) == 2
    nar = saved[1]
    assert nar["speaker_name"] == "旁白"
    assert nar["emotion_intensity"] == 1
    assert nar["style"] == "panicked action"
    assert nar["pause_after_ms"] >= 1000


@pytest.mark.asyncio
async def test_next_preview_handles_mid_chunk_next_chapter_and_book_end(tmp_path, monkeypatch):
    from inkvoice import db
    from inkvoice.llm.director import direct_chapters

    monkeypatch.setenv("INKVOICE_DATA_DIR", str(tmp_path / "data"))
    db.init_db()
    db.update_settings(
        {
            "llm_api_key": "sk-test",
            "llm_model": "mock-model",
            "llm_direct_chunk_chars": "1000",
        }
    )
    proj = db.create_project(title="下文预览测试")
    p_dir = db.project_dir(proj["id"])
    p1 = "甲" * 600
    p2 = "乙" * 600
    ch2_text = "丙" * 80
    db.add_source_file_with_chapters(
        proj["id"],
        "a.txt",
        "txt",
        str(p_dir / "sources" / "a.txt"),
        [
            {"volume_title": "", "title": "第一章", "raw_text": f"{p1}\n\n{p2}"},
            {"volume_title": "", "title": "第二章", "raw_text": ch2_text},
        ],
    )

    prompts_seen: list[str] = []

    async def fake_chat_json(self, system_prompt, user_prompt, temperature=0.2, max_tokens=4096):
        prompts_seen.append(user_prompt)
        body = p1 if len(prompts_seen) == 1 else (p2 if len(prompts_seen) == 2 else ch2_text)
        return {
            "lines": [
                {
                    "speaker": "旁白",
                    "source_text": body,
                    "tts_text": body,
                    "emotion_zh": "平静",
                    "style": "",
                    "emotion_intensity": 0,
                    "pause_after_ms": 300,
                }
            ]
        }

    monkeypatch.setattr("inkvoice.llm.director.OpenAICompatibleClient.chat_json", fake_chat_json)
    await direct_chapters(proj["id"], enable_review=False)

    assert len(prompts_seen) == 3
    # 1) 第一章片段1 -> 全书起始无上文，附带片段2开头（乙）
    assert "全书起始，无上文" in prompts_seen[0]
    assert "乙乙乙" in prompts_seen[0]
    # 2) 第一章最后一片段 -> 附带第二章开头（丙）并标明本章已至结尾
    assert "本章已至结尾；以下为下一章《第二章》开头仅供参考" in prompts_seen[1]
    assert "丙丙丙" in prompts_seen[1]
    # 3) 第二章开头 -> 自动附带上一章《第一章》末尾剧本作为上文参考，且标明全书已至结尾无后续正文
    assert "上一章《第一章》末尾剧本仅供参考" in prompts_seen[2]
    assert "乙乙乙" in prompts_seen[2]
    assert "本章已至结尾，无后续正文" in prompts_seen[2]
