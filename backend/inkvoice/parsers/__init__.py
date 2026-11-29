"""电子书解析模块（支持多本 EPUB 与 TXT）。"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from inkvoice.parsers.epub_parser import parse_epub_book
from inkvoice.parsers.txt_parser import parse_txt_book


@dataclass
class ParsedChapter:
    title: str
    raw_text: str
    volume_title: str = ""


@dataclass
class ParsedBook:
    title: str
    author: str = ""
    cover_path: str = ""
    chapters: list[ParsedChapter] = field(default_factory=list)


def parse_ebook_file(path: Path, cover_out_dir: Path | None = None) -> ParsedBook:
    ext = path.suffix.lower()
    if ext == ".txt":
        chapters = parse_txt_book(path, volume_title=path.stem)
        return ParsedBook(
            title=path.stem,
            chapters=[ParsedChapter(title=c["title"], raw_text=c["raw_text"], volume_title=c["volume_title"]) for c in chapters],
        )
    if ext == ".epub":
        return parse_epub_book(path, cover_out_dir=cover_out_dir)
    raise ValueError(f"不支持的文件格式: {ext}，仅支持 .epub 和 .txt")
