"""SQLite 数据持久化与项目目录辅助模块。"""

from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from inkvoice.config import DEFAULT_SETTINGS, get_data_dir, get_db_path, get_projects_dir


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def new_id(prefix: str = "") -> str:
    raw = uuid.uuid4().hex[:12]
    return f"{prefix}_{raw}" if prefix else raw


def ensure_dirs() -> None:
    get_data_dir().mkdir(parents=True, exist_ok=True)
    get_projects_dir().mkdir(parents=True, exist_ok=True)


def project_dir(project_id: str) -> Path:
    p = get_projects_dir() / project_id
    for sub in ("sources", "audio", "samples", "exports", "chapters"):
        (p / sub).mkdir(parents=True, exist_ok=True)
    return p


@contextmanager
def get_conn() -> Iterator[sqlite3.Connection]:
    ensure_dirs()
    conn = sqlite3.connect(get_db_path(), check_same_thread=False, timeout=30.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db() -> None:
    with get_conn() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS projects (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                author TEXT NOT NULL DEFAULT '',
                description TEXT NOT NULL DEFAULT '',
                cover_path TEXT NOT NULL DEFAULT '',
                genre TEXT NOT NULL DEFAULT '',
                narrator_pov TEXT NOT NULL DEFAULT 'third_person',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS source_files (
                id TEXT PRIMARY KEY,
                project_id TEXT NOT NULL,
                filename TEXT NOT NULL,
                file_type TEXT NOT NULL,
                file_path TEXT NOT NULL,
                sort_order INTEGER NOT NULL DEFAULT 0,
                char_count INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS chapters (
                id TEXT PRIMARY KEY,
                project_id TEXT NOT NULL,
                source_file_id TEXT NOT NULL,
                volume_title TEXT NOT NULL DEFAULT '',
                chapter_index INTEGER NOT NULL,
                title TEXT NOT NULL,
                raw_text TEXT NOT NULL,
                char_count INTEGER NOT NULL DEFAULT 0,
                synopsis TEXT NOT NULL DEFAULT '',
                scene_mood TEXT NOT NULL DEFAULT '',
                analysis_status TEXT NOT NULL DEFAULT 'pending',
                script_status TEXT NOT NULL DEFAULT 'pending',
                synth_status TEXT NOT NULL DEFAULT 'pending',
                FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE,
                FOREIGN KEY (source_file_id) REFERENCES source_files(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS characters (
                id TEXT PRIMARY KEY,
                project_id TEXT NOT NULL,
                canonical_name TEXT NOT NULL,
                aliases_json TEXT NOT NULL DEFAULT '[]',
                role_tier TEXT NOT NULL DEFAULT 'supporting',
                gender TEXT NOT NULL DEFAULT 'neutral',
                age_group TEXT NOT NULL DEFAULT 'adult',
                personality TEXT NOT NULL DEFAULT '',
                vocal_clues TEXT NOT NULL DEFAULT '',
                voice_prompt TEXT NOT NULL DEFAULT '',
                voice_description_zh TEXT NOT NULL DEFAULT '',
                voice_source TEXT NOT NULL DEFAULT 'voice_design',
                voice_id TEXT NOT NULL DEFAULT '',
                sample_audio_path TEXT NOT NULL DEFAULT '',
                line_count INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS script_lines (
                id TEXT PRIMARY KEY,
                chapter_id TEXT NOT NULL,
                project_id TEXT NOT NULL,
                line_index INTEGER NOT NULL,
                speaker_name TEXT NOT NULL,
                character_id TEXT,
                source_text TEXT NOT NULL,
                tts_text TEXT NOT NULL,
                emotion_zh TEXT NOT NULL DEFAULT '',
                style TEXT NOT NULL DEFAULT '',
                emotion_intensity INTEGER NOT NULL DEFAULT 0,
                is_thought INTEGER NOT NULL DEFAULT 0,
                pause_after_ms INTEGER NOT NULL DEFAULT 300,
                audio_path TEXT NOT NULL DEFAULT '',
                duration_ms INTEGER NOT NULL DEFAULT 0,
                synth_status TEXT NOT NULL DEFAULT 'pending',
                qc_warning TEXT NOT NULL DEFAULT '',
                updated_at TEXT NOT NULL,
                FOREIGN KEY (chapter_id) REFERENCES chapters(id) ON DELETE CASCADE,
                FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE,
                FOREIGN KEY (character_id) REFERENCES characters(id) ON DELETE SET NULL
            );

            CREATE TABLE IF NOT EXISTS jobs (
                id TEXT PRIMARY KEY,
                project_id TEXT NOT NULL,
                job_type TEXT NOT NULL,
                status TEXT NOT NULL,
                progress INTEGER NOT NULL DEFAULT 0,
                total INTEGER NOT NULL DEFAULT 0,
                message TEXT NOT NULL DEFAULT '',
                error TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_chapters_project ON chapters(project_id, chapter_index);
            CREATE INDEX IF NOT EXISTS idx_characters_project ON characters(project_id);
            CREATE INDEX IF NOT EXISTS idx_lines_chapter ON script_lines(chapter_id, line_index);
            CREATE INDEX IF NOT EXISTS idx_lines_project ON script_lines(project_id);
            """
        )
        for k, v in DEFAULT_SETTINGS.items():
            conn.execute(
                "INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)",
                (k, v),
            )
        # 兼容旧库：增量补齐 script_lines 新字段
        existing_cols = {r["name"] for r in conn.execute("PRAGMA table_info(script_lines)").fetchall()}
        if "emotion_intensity" not in existing_cols:
            conn.execute("ALTER TABLE script_lines ADD COLUMN emotion_intensity INTEGER NOT NULL DEFAULT 0")
        if "is_thought" not in existing_cols:
            conn.execute("ALTER TABLE script_lines ADD COLUMN is_thought INTEGER NOT NULL DEFAULT 0")


def _row_to_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    return dict(row)


# ---------------- Settings ----------------

def get_all_settings() -> dict[str, str]:
    with get_conn() as conn:
        rows = conn.execute("SELECT key, value FROM settings").fetchall()
    merged = dict(DEFAULT_SETTINGS)
    for r in rows:
        merged[r["key"]] = r["value"]
    return merged


def update_settings(updates: dict[str, str]) -> dict[str, str]:
    with get_conn() as conn:
        for k, v in updates.items():
            if k in DEFAULT_SETTINGS and v is not None:
                conn.execute(
                    "INSERT INTO settings (key, value) VALUES (?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (k, str(v)),
                )
    return get_all_settings()


# ---------------- Projects ----------------

def create_project(
    title: str,
    author: str = "",
    description: str = "",
    genre: str = "",
    narrator_pov: str = "third_person",
) -> dict[str, Any]:
    pid = new_id("proj")
    now = utc_now_iso()
    project_dir(pid)
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO projects (id, title, author, description, cover_path, genre, narrator_pov, created_at, updated_at)
            VALUES (?, ?, ?, ?, '', ?, ?, ?, ?)
            """,
            (pid, title, author, description, genre, narrator_pov, now, now),
        )
    return get_project(pid)  # type: ignore[return-value]


def list_projects() -> list[dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT p.*,
                (SELECT COUNT(*) FROM source_files sf WHERE sf.project_id = p.id) AS file_count,
                (SELECT COUNT(*) FROM chapters c WHERE c.project_id = p.id) AS chapter_count,
                (SELECT COALESCE(SUM(c.char_count), 0) FROM chapters c WHERE c.project_id = p.id) AS total_chars,
                (SELECT COUNT(*) FROM characters ch WHERE ch.project_id = p.id) AS character_count
            FROM projects p
            ORDER BY p.updated_at DESC
            """
        ).fetchall()
    return [dict(r) for r in rows]


def get_project(project_id: str) -> dict[str, Any] | None:
    with get_conn() as conn:
        row = conn.execute(
            """
            SELECT p.*,
                (SELECT COUNT(*) FROM source_files sf WHERE sf.project_id = p.id) AS file_count,
                (SELECT COUNT(*) FROM chapters c WHERE c.project_id = p.id) AS chapter_count,
                (SELECT COALESCE(SUM(c.char_count), 0) FROM chapters c WHERE c.project_id = p.id) AS total_chars,
                (SELECT COUNT(*) FROM characters ch WHERE ch.project_id = p.id) AS character_count
            FROM projects p
            WHERE p.id = ?
            """,
            (project_id,),
        ).fetchone()
    return _row_to_dict(row)


def update_project(project_id: str, **fields: Any) -> dict[str, Any] | None:
    allowed = {"title", "author", "description", "cover_path", "genre", "narrator_pov"}
    updates = {k: v for k, v in fields.items() if k in allowed and v is not None}
    if not updates:
        return get_project(project_id)
    updates["updated_at"] = utc_now_iso()
    sets = ", ".join(f"{k} = ?" for k in updates)
    vals = list(updates.values()) + [project_id]
    with get_conn() as conn:
        conn.execute(f"UPDATE projects SET {sets} WHERE id = ?", vals)
    return get_project(project_id)


def delete_project(project_id: str) -> bool:
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM projects WHERE id = ?", (project_id,))
    return cur.rowcount > 0


# ---------------- Source Files & Chapters ----------------

def list_source_files(project_id: str) -> list[dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT sf.*,
                (SELECT COUNT(*) FROM chapters c WHERE c.source_file_id = sf.id) AS chapter_count
            FROM source_files sf
            WHERE sf.project_id = ?
            ORDER BY sf.sort_order ASC, sf.created_at ASC
            """,
            (project_id,),
        ).fetchall()
    return [dict(r) for r in rows]


def add_source_file_with_chapters(
    project_id: str,
    filename: str,
    file_type: str,
    file_path: str,
    chapters_data: list[dict[str, Any]],
) -> dict[str, Any]:
    sf_id = new_id("src")
    now = utc_now_iso()
    total_chars = sum(len(c["raw_text"]) for c in chapters_data)
    with get_conn() as conn:
        max_order_row = conn.execute(
            "SELECT COALESCE(MAX(sort_order), -1) AS m FROM source_files WHERE project_id = ?",
            (project_id,),
        ).fetchone()
        next_order = int(max_order_row["m"]) + 1
        max_chap_row = conn.execute(
            "SELECT COALESCE(MAX(chapter_index), 0) AS m FROM chapters WHERE project_id = ?",
            (project_id,),
        ).fetchone()
        next_chap = int(max_chap_row["m"]) + 1

        conn.execute(
            """
            INSERT INTO source_files (id, project_id, filename, file_type, file_path, sort_order, char_count, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (sf_id, project_id, filename, file_type, file_path, next_order, total_chars, now),
        )
        for offset, ch in enumerate(chapters_data):
            cid = new_id("ch")
            raw = ch["raw_text"]
            conn.execute(
                """
                INSERT INTO chapters (
                    id, project_id, source_file_id, volume_title, chapter_index,
                    title, raw_text, char_count, synopsis, scene_mood,
                    analysis_status, script_status, synth_status
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, '', '', 'pending', 'pending', 'pending')
                """,
                (
                    cid,
                    project_id,
                    sf_id,
                    ch.get("volume_title", ""),
                    next_chap + offset,
                    ch["title"],
                    raw,
                    len(raw),
                ),
            )
        conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (now, project_id))
    return {"id": sf_id, "filename": filename, "chapter_count": len(chapters_data), "char_count": total_chars}


def reorder_source_files(project_id: str, file_ids: list[str]) -> None:
    with get_conn() as conn:
        for idx, fid in enumerate(file_ids):
            conn.execute(
                "UPDATE source_files SET sort_order = ? WHERE id = ? AND project_id = ?",
                (idx, fid, project_id),
            )
        # Re-index chapters according to source_file sort_order
        rows = conn.execute(
            """
            SELECT c.id FROM chapters c
            JOIN source_files sf ON sf.id = c.source_file_id
            WHERE c.project_id = ?
            ORDER BY sf.sort_order ASC, c.chapter_index ASC
            """,
            (project_id,),
        ).fetchall()
        for idx, r in enumerate(rows, start=1):
            conn.execute("UPDATE chapters SET chapter_index = ? WHERE id = ?", (idx, r["id"]))
        conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (utc_now_iso(), project_id))


def delete_source_file(project_id: str, file_id: str) -> bool:
    with get_conn() as conn:
        cur = conn.execute(
            "DELETE FROM source_files WHERE id = ? AND project_id = ?",
            (file_id, project_id),
        )
        if cur.rowcount == 0:
            return False
        rows = conn.execute(
            """
            SELECT c.id FROM chapters c
            JOIN source_files sf ON sf.id = c.source_file_id
            WHERE c.project_id = ?
            ORDER BY sf.sort_order ASC, c.chapter_index ASC
            """,
            (project_id,),
        ).fetchall()
        for idx, r in enumerate(rows, start=1):
            conn.execute("UPDATE chapters SET chapter_index = ? WHERE id = ?", (idx, r["id"]))
        conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (utc_now_iso(), project_id))
    return True


def list_chapters(project_id: str, include_raw: bool = False) -> list[dict[str, Any]]:
    cols = (
        "c.id, c.project_id, c.source_file_id, c.volume_title, c.chapter_index, "
        "c.title, c.char_count, c.synopsis, c.scene_mood, c.analysis_status, "
        "c.script_status, c.synth_status"
    )
    if include_raw:
        cols += ", c.raw_text"
    with get_conn() as conn:
        rows = conn.execute(
            f"""
            SELECT {cols},
                (SELECT COUNT(*) FROM script_lines sl WHERE sl.chapter_id = c.id) AS line_count,
                (SELECT COUNT(*) FROM script_lines sl WHERE sl.chapter_id = c.id AND sl.synth_status = 'done') AS done_line_count,
                (SELECT COUNT(*) FROM script_lines sl WHERE sl.chapter_id = c.id AND sl.qc_warning != '') AS warning_count
            FROM chapters c
            WHERE c.project_id = ?
            ORDER BY c.chapter_index ASC
            """,
            (project_id,),
        ).fetchall()
    return [dict(r) for r in rows]


def get_chapter(chapter_id: str) -> dict[str, Any] | None:
    with get_conn() as conn:
        row = conn.execute(
            """
            SELECT c.*,
                (SELECT COUNT(*) FROM script_lines sl WHERE sl.chapter_id = c.id) AS line_count,
                (SELECT COUNT(*) FROM script_lines sl WHERE sl.chapter_id = c.id AND sl.synth_status = 'done') AS done_line_count,
                (SELECT COUNT(*) FROM script_lines sl WHERE sl.chapter_id = c.id AND sl.qc_warning != '') AS warning_count
            FROM chapters c WHERE c.id = ?
            """,
            (chapter_id,),
        ).fetchone()
    return _row_to_dict(row)


def update_chapter(chapter_id: str, **fields: Any) -> None:
    allowed = {"title", "synopsis", "scene_mood", "analysis_status", "script_status", "synth_status"}
    updates = {k: v for k, v in fields.items() if k in allowed and v is not None}
    if not updates:
        return
    sets = ", ".join(f"{k} = ?" for k in updates)
    vals = list(updates.values()) + [chapter_id]
    with get_conn() as conn:
        conn.execute(f"UPDATE chapters SET {sets} WHERE id = ?", vals)


# ---------------- Characters ----------------

def _deserialize_character(row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
    d = dict(row)
    try:
        d["aliases"] = json.loads(d.pop("aliases_json", "[]") or "[]")
    except json.JSONDecodeError:
        d["aliases"] = []
    return d


def list_characters(project_id: str) -> list[dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT ch.*,
                (SELECT COUNT(*) FROM script_lines sl WHERE sl.character_id = ch.id) AS actual_line_count
            FROM characters ch
            WHERE ch.project_id = ?
            ORDER BY
                CASE ch.role_tier
                    WHEN 'narrator' THEN 0
                    WHEN 'major' THEN 1
                    WHEN 'supporting' THEN 2
                    ELSE 3
                END ASC,
                ch.line_count DESC,
                ch.created_at ASC
            """,
            (project_id,),
        ).fetchall()
    result = []
    for r in rows:
        item = _deserialize_character(r)
        if item.get("actual_line_count", 0) > 0:
            item["line_count"] = item["actual_line_count"]
        item.pop("actual_line_count", None)
        result.append(item)
    return result


def get_character(character_id: str) -> dict[str, Any] | None:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM characters WHERE id = ?", (character_id,)).fetchone()
    return _deserialize_character(row) if row else None


def upsert_character(
    project_id: str,
    canonical_name: str,
    aliases: list[str] | None = None,
    role_tier: str = "supporting",
    gender: str = "neutral",
    age_group: str = "adult",
    personality: str = "",
    vocal_clues: str = "",
    voice_prompt: str = "",
    voice_description_zh: str = "",
    voice_source: str = "voice_design",
    voice_id: str = "",
    sample_audio_path: str = "",
    line_count: int = 0,
) -> dict[str, Any]:
    now = utc_now_iso()
    aliases_json = json.dumps(aliases or [], ensure_ascii=False)
    with get_conn() as conn:
        existing = conn.execute(
            "SELECT id, voice_id, voice_source, sample_audio_path FROM characters WHERE project_id = ? AND canonical_name = ?",
            (project_id, canonical_name),
        ).fetchone()
        if existing:
            cid = existing["id"]
            keep_voice_id = existing["voice_id"] or voice_id
            keep_voice_source = existing["voice_source"] if existing["voice_id"] else voice_source
            keep_sample = existing["sample_audio_path"] or sample_audio_path
            conn.execute(
                """
                UPDATE characters SET
                    aliases_json = ?, role_tier = ?, gender = ?, age_group = ?,
                    personality = ?, vocal_clues = ?, voice_prompt = ?, voice_description_zh = ?,
                    voice_source = ?, voice_id = ?, sample_audio_path = ?, line_count = ?
                WHERE id = ?
                """,
                (
                    aliases_json, role_tier, gender, age_group,
                    personality, vocal_clues, voice_prompt, voice_description_zh,
                    keep_voice_source, keep_voice_id, keep_sample, line_count, cid,
                ),
            )
        else:
            cid = new_id("chr")
            conn.execute(
                """
                INSERT INTO characters (
                    id, project_id, canonical_name, aliases_json, role_tier,
                    gender, age_group, personality, vocal_clues, voice_prompt,
                    voice_description_zh, voice_source, voice_id, sample_audio_path,
                    line_count, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    cid, project_id, canonical_name, aliases_json, role_tier,
                    gender, age_group, personality, vocal_clues, voice_prompt,
                    voice_description_zh, voice_source, voice_id, sample_audio_path,
                    line_count, now,
                ),
            )
    return get_character(cid)  # type: ignore[return-value]


def invalidate_shared_audio_group(chapter_id: str, audio_path: str) -> int:
    """将同章内共享同一份合并音频文件的所有台词重置为 pending，避免修改/删除其中一句导致旧音频残留。"""
    if not chapter_id or not audio_path:
        return 0
    with get_conn() as conn:
        cur = conn.execute(
            """
            UPDATE script_lines
            SET audio_path = '', duration_ms = 0, synth_status = 'pending', qc_warning = ''
            WHERE chapter_id = ? AND audio_path = ?
            """,
            (chapter_id, audio_path),
        )
        return int(cur.rowcount or 0)


def update_character(character_id: str, **fields: Any) -> dict[str, Any] | None:
    old_char = get_character(character_id)
    if not old_char:
        return None
    updates: dict[str, Any] = {}
    if "aliases" in fields and fields["aliases"] is not None:
        updates["aliases_json"] = json.dumps(fields["aliases"], ensure_ascii=False)
    allowed = {
        "canonical_name", "role_tier", "gender", "age_group", "personality",
        "vocal_clues", "voice_prompt", "voice_description_zh", "voice_source",
        "voice_id", "sample_audio_path", "line_count",
    }
    for k in allowed:
        if k in fields and fields[k] is not None:
            updates[k] = fields[k]
    if not updates:
        return old_char
    sets = ", ".join(f"{k} = ?" for k in updates)
    vals = list(updates.values()) + [character_id]
    affected_chapters: set[str] = set()
    voice_changed = "voice_id" in updates and updates["voice_id"] != old_char.get("voice_id")
    with get_conn() as conn:
        conn.execute(f"UPDATE characters SET {sets} WHERE id = ?", vals)
        if "canonical_name" in updates:
            conn.execute(
                "UPDATE script_lines SET speaker_name = ? WHERE character_id = ?",
                (updates["canonical_name"], character_id),
            )
        if voice_changed:
            rows = conn.execute(
                "SELECT DISTINCT chapter_id, audio_path FROM script_lines WHERE character_id = ?",
                (character_id,),
            ).fetchall()
            shared_pairs = [(r["chapter_id"], r["audio_path"]) for r in rows if r["audio_path"]]
            affected_chapters = {r["chapter_id"] for r in rows}
            conn.execute(
                """
                UPDATE script_lines
                SET audio_path = '', duration_ms = 0, synth_status = 'pending', qc_warning = ''
                WHERE character_id = ? AND (synth_status = 'done' OR audio_path != '')
                """,
                (character_id,),
            )
            for ch_id, ap in shared_pairs:
                conn.execute(
                    """
                    UPDATE script_lines
                    SET audio_path = '', duration_ms = 0, synth_status = 'pending', qc_warning = ''
                    WHERE chapter_id = ? AND audio_path = ?
                    """,
                    (ch_id, ap),
                )
    for ch_id in affected_chapters:
        refresh_chapter_synth_status(ch_id)
    return get_character(character_id)


def delete_character(character_id: str) -> bool:
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM characters WHERE id = ?", (character_id,))
    return cur.rowcount > 0


def merge_characters(project_id: str, target_id: str, source_ids: list[str]) -> dict[str, Any] | None:
    target = get_character(target_id)
    if not target or target["project_id"] != project_id:
        return None
    merged_aliases = list(dict.fromkeys(target["aliases"]))
    with get_conn() as conn:
        for sid in source_ids:
            if sid == target_id:
                continue
            src = get_character(sid)
            if not src or src["project_id"] != project_id:
                continue
            for name in [src["canonical_name"], *src["aliases"]]:
                if name and name != target["canonical_name"] and name not in merged_aliases:
                    merged_aliases.append(name)
            conn.execute(
                "UPDATE script_lines SET character_id = ?, speaker_name = ? WHERE character_id = ?",
                (target_id, target["canonical_name"], sid),
            )
            conn.execute("DELETE FROM characters WHERE id = ?", (sid,))
        conn.execute(
            "UPDATE characters SET aliases_json = ? WHERE id = ?",
            (json.dumps(merged_aliases, ensure_ascii=False), target_id),
        )
    return get_character(target_id)


# ---------------- Script Lines ----------------

def replace_chapter_lines(chapter_id: str, project_id: str, lines: list[dict[str, Any]]) -> list[dict[str, Any]]:
    now = utc_now_iso()
    with get_conn() as conn:
        conn.execute("DELETE FROM script_lines WHERE chapter_id = ?", (chapter_id,))
        for idx, line in enumerate(lines):
            lid = line.get("id") or new_id("ln")
            conn.execute(
                """
                INSERT INTO script_lines (
                    id, chapter_id, project_id, line_index, speaker_name, character_id,
                    source_text, tts_text, emotion_zh, style, emotion_intensity, is_thought, pause_after_ms,
                    audio_path, duration_ms, synth_status, qc_warning, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '', 0, 'pending', ?, ?)
                """,
                (
                    lid, chapter_id, project_id, idx,
                    line["speaker_name"], line.get("character_id"),
                    line["source_text"], line["tts_text"],
                    line.get("emotion_zh", ""), line.get("style", ""),
                    max(0, min(2, int(line.get("emotion_intensity") or 0))),
                    1 if line.get("is_thought") else 0,
                    int(line.get("pause_after_ms", 300)),
                    line.get("qc_warning", ""), now,
                ),
            )
    return list_chapter_lines(chapter_id)


def append_chapter_lines(chapter_id: str, project_id: str, lines: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """向章节末尾追加新片段台词（保留已有台词与已合成音频），供无审校流式合成使用。"""
    if not lines:
        return []
    now = utc_now_iso()
    inserted_ids: list[str] = []
    with get_conn() as conn:
        row = conn.execute(
            "SELECT COALESCE(MAX(line_index), -1) AS max_idx FROM script_lines WHERE chapter_id = ?",
            (chapter_id,),
        ).fetchone()
        start_idx = int(row["max_idx"]) + 1 if row else 0
        for offset, line in enumerate(lines):
            lid = line.get("id") or new_id("ln")
            inserted_ids.append(lid)
            conn.execute(
                """
                INSERT INTO script_lines (
                    id, chapter_id, project_id, line_index, speaker_name, character_id,
                    source_text, tts_text, emotion_zh, style, emotion_intensity, is_thought, pause_after_ms,
                    audio_path, duration_ms, synth_status, qc_warning, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '', 0, 'pending', ?, ?)
                """,
                (
                    lid, chapter_id, project_id, start_idx + offset,
                    line["speaker_name"], line.get("character_id"),
                    line["source_text"], line["tts_text"],
                    line.get("emotion_zh", ""), line.get("style", ""),
                    max(0, min(2, int(line.get("emotion_intensity") or 0))),
                    1 if line.get("is_thought") else 0,
                    int(line.get("pause_after_ms", 300)),
                    line.get("qc_warning", ""), now,
                ),
            )
    return [ln for ln in list_chapter_lines(chapter_id) if ln["id"] in set(inserted_ids)]


def list_chapter_lines(chapter_id: str) -> list[dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT sl.*, ch.voice_id, ch.voice_source, ch.role_tier, ch.voice_prompt
            FROM script_lines sl
            LEFT JOIN characters ch ON ch.id = sl.character_id
            WHERE sl.chapter_id = ?
            ORDER BY sl.line_index ASC
            """,
            (chapter_id,),
        ).fetchall()
    return [dict(r) for r in rows]


def get_script_line(line_id: str) -> dict[str, Any] | None:
    with get_conn() as conn:
        row = conn.execute(
            """
            SELECT sl.*, ch.voice_id, ch.voice_source, ch.role_tier, ch.voice_prompt
            FROM script_lines sl
            LEFT JOIN characters ch ON ch.id = sl.character_id
            WHERE sl.id = ?
            """,
            (line_id,),
        ).fetchone()
    return _row_to_dict(row)


def update_script_line(line_id: str, **fields: Any) -> dict[str, Any] | None:
    allowed = {
        "speaker_name", "character_id", "source_text", "tts_text",
        "emotion_zh", "style", "emotion_intensity", "is_thought", "pause_after_ms", "audio_path",
        "duration_ms", "synth_status", "qc_warning", "line_index",
    }
    updates = {k: v for k, v in fields.items() if k in allowed and v is not None}
    if "emotion_intensity" in updates:
        updates["emotion_intensity"] = max(0, min(2, int(updates["emotion_intensity"])))
    if "is_thought" in updates:
        updates["is_thought"] = 1 if updates["is_thought"] else 0
    if not updates:
        return get_script_line(line_id)
    updates["updated_at"] = utc_now_iso()
    sets = ", ".join(f"{k} = ?" for k in updates)
    vals = list(updates.values()) + [line_id]
    with get_conn() as conn:
        conn.execute(f"UPDATE script_lines SET {sets} WHERE id = ?", vals)
    return get_script_line(line_id)


def clear_chapters_audio(project_id: str, chapter_ids: list[str]) -> int:
    """删除指定章节内所有已合成音频文件，并将台词与章节状态重置为 pending（保留剧本台词）。"""
    clean_ids = [cid for cid in chapter_ids if cid]
    if not clean_ids:
        return 0
    placeholders = ",".join("?" for _ in clean_ids)
    with get_conn() as conn:
        rows = conn.execute(
            f"SELECT id, audio_path, synth_status FROM script_lines WHERE project_id = ? AND chapter_id IN ({placeholders})",
            [project_id, *clean_ids],
        ).fetchall()
        paths_to_remove = {str(r["audio_path"]).strip() for r in rows if (r["audio_path"] or "").strip()}
        for ap in paths_to_remove:
            try:
                Path(ap).unlink(missing_ok=True)
            except OSError:
                pass
        cleared = sum(
            1
            for r in rows
            if (r["audio_path"] or "").strip() or (r["synth_status"] or "") != "pending"
        )
        now = utc_now_iso()
        conn.execute(
            f"""
            UPDATE script_lines
            SET audio_path = '', duration_ms = 0, synth_status = 'pending', qc_warning = '', updated_at = ?
            WHERE project_id = ? AND chapter_id IN ({placeholders})
            """,
            [now, project_id, *clean_ids],
        )
    for cid in clean_ids:
        refresh_chapter_synth_status(cid)
    return cleared


def insert_script_line_after(after_line_id: str | None, chapter_id: str, project_id: str, data: dict[str, Any]) -> dict[str, Any]:
    lines = list_chapter_lines(chapter_id)
    insert_idx = len(lines)
    if after_line_id:
        for i, ln in enumerate(lines):
            if ln["id"] == after_line_id:
                insert_idx = i + 1
                break
    lid = new_id("ln")
    now = utc_now_iso()
    with get_conn() as conn:
        conn.execute(
            "UPDATE script_lines SET line_index = line_index + 1 WHERE chapter_id = ? AND line_index >= ?",
            (chapter_id, insert_idx),
        )
        conn.execute(
            """
            INSERT INTO script_lines (
                id, chapter_id, project_id, line_index, speaker_name, character_id,
                source_text, tts_text, emotion_zh, style, emotion_intensity, is_thought, pause_after_ms,
                audio_path, duration_ms, synth_status, qc_warning, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '', 0, 'pending', '', ?)
            """,
            (
                lid, chapter_id, project_id, insert_idx,
                data.get("speaker_name", "旁白"), data.get("character_id"),
                data.get("source_text", ""), data.get("tts_text", ""),
                data.get("emotion_zh", ""), data.get("style", ""),
                max(0, min(2, int(data.get("emotion_intensity") or 0))),
                1 if data.get("is_thought") else 0,
                int(data.get("pause_after_ms", 300)), now,
            ),
        )
    return get_script_line(lid)  # type: ignore[return-value]


def delete_script_line(line_id: str) -> bool:
    line = get_script_line(line_id)
    if not line:
        return False
    chapter_id = line["chapter_id"]
    shared_audio = line.get("audio_path") or ""
    with get_conn() as conn:
        if shared_audio:
            conn.execute(
                """
                UPDATE script_lines
                SET audio_path = '', duration_ms = 0, synth_status = 'pending', qc_warning = ''
                WHERE chapter_id = ? AND audio_path = ? AND id != ?
                """,
                (chapter_id, shared_audio, line_id),
            )
        cur = conn.execute("DELETE FROM script_lines WHERE id = ?", (line_id,))
        if cur.rowcount == 0:
            return False
        rows = conn.execute(
            "SELECT id FROM script_lines WHERE chapter_id = ? ORDER BY line_index ASC",
            (chapter_id,),
        ).fetchall()
        for idx, r in enumerate(rows):
            conn.execute("UPDATE script_lines SET line_index = ? WHERE id = ?", (idx, r["id"]))
    return True


def refresh_chapter_synth_status(chapter_id: str) -> str:
    with get_conn() as conn:
        row = conn.execute(
            """
            SELECT
                COUNT(*) AS total,
                SUM(CASE WHEN synth_status = 'done' THEN 1 ELSE 0 END) AS done_cnt,
                SUM(CASE WHEN synth_status = 'error' THEN 1 ELSE 0 END) AS err_cnt
            FROM script_lines WHERE chapter_id = ?
            """,
            (chapter_id,),
        ).fetchone()
        total = int(row["total"] or 0)
        done_cnt = int(row["done_cnt"] or 0)
        err_cnt = int(row["err_cnt"] or 0)
        if total == 0:
            status = "pending"
            conn.execute(
                "UPDATE chapters SET synth_status = ?, script_status = 'pending' WHERE id = ?",
                (status, chapter_id),
            )
            return status
        elif done_cnt == total:
            status = "done"
        elif err_cnt > 0 and done_cnt == 0:
            status = "error"
        elif done_cnt > 0:
            status = "partial"
        else:
            status = "pending"
        conn.execute("UPDATE chapters SET synth_status = ? WHERE id = ?", (status, chapter_id))
    return status


# ---------------- Jobs ----------------

def create_job(project_id: str, job_type: str, total: int = 0, message: str = "") -> dict[str, Any]:
    jid = new_id("job")
    now = utc_now_iso()
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO jobs (id, project_id, job_type, status, progress, total, message, error, created_at, updated_at)
            VALUES (?, ?, ?, 'running', 0, ?, ?, '', ?, ?)
            """,
            (jid, project_id, job_type, total, message, now, now),
        )
    return get_job(jid)  # type: ignore[return-value]


def update_job(
    job_id: str,
    *,
    status: str | None = None,
    progress: int | None = None,
    total: int | None = None,
    message: str | None = None,
    error: str | None = None,
) -> dict[str, Any] | None:
    updates: dict[str, Any] = {"updated_at": utc_now_iso()}
    if status is not None:
        updates["status"] = status
    if progress is not None:
        updates["progress"] = progress
    if total is not None:
        updates["total"] = total
    if message is not None:
        updates["message"] = message
    if error is not None:
        updates["error"] = error
    sets = ", ".join(f"{k} = ?" for k in updates)
    vals = list(updates.values()) + [job_id]
    with get_conn() as conn:
        conn.execute(f"UPDATE jobs SET {sets} WHERE id = ?", vals)
    return get_job(job_id)


def get_job(job_id: str) -> dict[str, Any] | None:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
    return _row_to_dict(row)


def list_jobs(project_id: str | None = None, limit: int = 20) -> list[dict[str, Any]]:
    with get_conn() as conn:
        if project_id:
            rows = conn.execute(
                "SELECT * FROM jobs WHERE project_id = ? ORDER BY created_at DESC LIMIT ?",
                (project_id, limit),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM jobs ORDER BY created_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
    return [dict(r) for r in rows]
