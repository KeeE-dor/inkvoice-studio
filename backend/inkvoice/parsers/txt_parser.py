"""中文 TXT 小说编码自动识别与智能分章解析器。"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from charset_normalizer import from_bytes

# 匹配中文小说常见章节标题（单行且长度受限，避免误伤正文对白）
CHAPTER_TITLE_RE = re.compile(
    r"^(?:"
    r"第[零一二三四五六七八九十百千万两〇0-9]+[章回节部集篇](?:[\s　:：\-—·].*)?"
    r"|[零一二三四五六七八九十百千万两〇0-9]+[章回节][\s　:：\-—·].*"
    r"|序[章幕言曲]?(?:[\s　:：\-—].*)?"
    r"|楔子(?:[\s　:：\-—].*)?"
    r"|引子(?:[\s　:：\-—].*)?"
    r"|尾声(?:[\s　:：\-—].*)?"
    r"|终章(?:[\s　:：\-—].*)?"
    r"|后记(?:[\s　:：\-—].*)?"
    r"|番外(?:[\s　:：\-—].*)?"
    r"|(?:Chapter|CHAPTER)\s+\d+(?:[\s:：\-—].*)?"
    r")$"
)

# 匹配“第一卷 卷名 一章 章节名”这种卷章写在同一行的轻小说格式
VOL_AND_CHAPTER_RE = re.compile(
    r"^(第[零一二三四五六七八九十百千万两〇0-9]+卷(?:[\s　]+.+?)?)[\s　]+"
    r"((?:第?[零一二三四五六七八九十百千万两〇0-9]+[章回节部集篇]|序[章幕言曲]?|楔子|引子|尾声|终章|后记|番外|插图)(?:[\s　:：\-—·].*)?)$"
)

VOLUME_TITLE_RE = re.compile(
    r"^第[零一二三四五六七八九十百千万两〇0-9]+卷(?:[\s　:：\-—·].*)?$"
)


def detect_and_read_text(path: Path) -> str:
    raw = path.read_bytes()
    if not raw:
        return ""
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw.decode("utf-8-sig")

    # 优先试严格 UTF-8
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        pass

    best = from_bytes(raw).best()
    if best is not None:
        text = str(best)
        if text:
            return text

    for enc in ("gb18030", "gbk", "big5", "utf-16"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue

    return raw.decode("utf-8", errors="replace")


def normalize_novel_text(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = [line.strip().lstrip("\u3000") for line in text.split("\n")]
    # 合并多余空行，保留段落分隔
    cleaned_lines: list[str] = []
    blank_run = 0
    for line in lines:
        if not line:
            blank_run += 1
            if blank_run <= 1 and cleaned_lines:
                cleaned_lines.append("")
        else:
            blank_run = 0
            cleaned_lines.append(line)
    return "\n".join(cleaned_lines).strip()


def _is_heading(line: str) -> bool:
    s = line.strip()
    if not s or len(s) > 48:
        return False
    # 排除引号内对白和明显结尾带句号的长句
    if s[0] in ("“", "「", "『", '"', "'") or s.endswith(("。", "，", "；")):
        return False
    return bool(CHAPTER_TITLE_RE.match(s))


def _split_by_length(text: str, volume_title: str, max_chars: int = 5000) -> list[dict[str, Any]]:
    paras = [p.strip() for p in text.split("\n") if p.strip()]
    chunks: list[dict[str, Any]] = []
    buf: list[str] = []
    buf_len = 0
    for p in paras:
        if buf and buf_len + len(p) > max_chars:
            idx = len(chunks) + 1
            chunks.append(
                {
                    "volume_title": volume_title,
                    "title": f"第{idx}节",
                    "raw_text": "\n\n".join(buf),
                }
            )
            buf = [p]
            buf_len = len(p)
        else:
            buf.append(p)
            buf_len += len(p)
    if buf:
        idx = len(chunks) + 1
        chunks.append(
            {
                "volume_title": volume_title,
                "title": f"第{idx}节" if len(chunks) > 0 else "正文",
                "raw_text": "\n\n".join(buf),
            }
        )
    return chunks


def parse_txt_book(path: Path, volume_title: str = "") -> list[dict[str, Any]]:
    vol_name = volume_title or path.stem
    raw = detect_and_read_text(path)
    normalized = normalize_novel_text(raw)
    if not normalized:
        return []

    lines = normalized.split("\n")
    chapters: list[dict[str, Any]] = []
    current_volume = vol_name
    current_title: str | None = None
    preface_lines: list[str] = []
    buf: list[str] = []

    for line in lines:
        stripped = line.strip()
        if stripped and len(stripped) <= 55 and stripped[0] not in ("“", "「", "『", '"', "'") and not stripped.endswith(("。", "，", "；")):
            vc_match = VOL_AND_CHAPTER_RE.match(stripped)
            if vc_match:
                if current_title is None:
                    pre_txt = "\n".join(preface_lines).strip()
                    if len(pre_txt) >= 80:
                        chapters.append({"volume_title": current_volume, "title": "序言/简介", "raw_text": pre_txt})
                    preface_lines = []
                else:
                    body = "\n".join(buf).strip()
                    if body:
                        chapters.append({"volume_title": current_volume, "title": current_title, "raw_text": body})
                current_volume = vc_match.group(1).strip()
                current_title = vc_match.group(2).strip()
                buf = []
                continue

        if stripped and len(stripped) <= 45 and VOLUME_TITLE_RE.match(stripped) and not _is_heading(stripped):
            # 独立卷名行
            if current_title is None and preface_lines:
                pre_txt = "\n".join(preface_lines).strip()
                if len(pre_txt) >= 80:
                    chapters.append({"volume_title": current_volume, "title": "序言/简介", "raw_text": pre_txt})
                preface_lines = []
            elif current_title is not None and buf:
                body = "\n".join(buf).strip()
                if body:
                    chapters.append({"volume_title": current_volume, "title": current_title, "raw_text": body})
                buf = []
                current_title = None
            current_volume = stripped
            continue

        if _is_heading(stripped):
            if current_title is None:
                pre_txt = "\n".join(preface_lines).strip()
                if len(pre_txt) >= 80:
                    chapters.append({"volume_title": current_volume, "title": "楔子/简介", "raw_text": pre_txt})
                preface_lines = []
            else:
                body = "\n".join(buf).strip()
                if body:
                    chapters.append({"volume_title": current_volume, "title": current_title, "raw_text": body})
            current_title = stripped
            buf = []
        else:
            if current_title is None:
                preface_lines.append(line)
            else:
                buf.append(line)

    if current_title is not None:
        body = "\n".join(buf).strip()
        if body:
            chapters.append({"volume_title": current_volume, "title": current_title, "raw_text": body})

    if not chapters:
        return _split_by_length(normalized, current_volume)

    # 如果某些超级长章超过 15000 字，温和按段落二次切分为 (上)/(中)/(下) 便于 LLM 与 TTS 处理
    final_chapters: list[dict[str, Any]] = []
    for ch in chapters:
        txt = ch["raw_text"]
        if len(txt) <= 15000:
            final_chapters.append(ch)
        else:
            sub_chunks = _split_by_length(txt, ch["volume_title"], max_chars=8000)
            for i, sub in enumerate(sub_chunks, start=1):
                final_chapters.append(
                    {
                        "volume_title": ch["volume_title"],
                        "title": f"{ch['title']}（{i}）",
                        "raw_text": sub["raw_text"],
                    }
                )
    return final_chapters
