"""EPUB 电子书解析器（读取目录、Spine 正文、封面与章节结构）。"""

from __future__ import annotations

import warnings
from pathlib import Path
from typing import TYPE_CHECKING, Any

import ebooklib
from bs4 import BeautifulSoup
from ebooklib import epub

from inkvoice.parsers.txt_parser import normalize_novel_text

if TYPE_CHECKING:
    from inkvoice.parsers import ParsedBook, ParsedChapter


def _flatten_toc(toc_items: Any, mapping: dict[str, str]) -> None:
    if not toc_items:
        return
    if isinstance(toc_items, (list, tuple)):
        for item in toc_items:
            if isinstance(item, epub.Link):
                href = item.href.split("#")[0]
                if href and item.title and href not in mapping:
                    mapping[href] = item.title.strip()
            elif isinstance(item, (list, tuple)) and len(item) >= 2:
                head, children = item[0], item[1]
                if isinstance(head, epub.Section) and getattr(head, "href", None):
                    href = head.href.split("#")[0]
                    if href and head.title and href not in mapping:
                        mapping[href] = head.title.strip()
                elif isinstance(head, epub.Link):
                    href = head.href.split("#")[0]
                    if href and head.title and href not in mapping:
                        mapping[href] = head.title.strip()
                _flatten_toc(children, mapping)
            else:
                _flatten_toc(item, mapping)


def _extract_cover(book: epub.EpubBook, cover_out_dir: Path | None) -> str:
    if cover_out_dir is None:
        return ""
    cover_item = None
    for item in book.get_items_of_type(ebooklib.ITEM_COVER):
        cover_item = item
        break
    if cover_item is None:
        for item in book.get_items_of_type(ebooklib.ITEM_IMAGE):
            name = (item.get_name() or "").lower()
            iid = (item.get_id() or "").lower()
            if "cover" in name or "cover" in iid:
                cover_item = item
                break
    if cover_item is None:
        return ""

    cover_out_dir.mkdir(parents=True, exist_ok=True)
    ext = Path(cover_item.get_name() or "cover.jpg").suffix or ".jpg"
    out_path = cover_out_dir / f"cover{ext}"
    out_path.write_bytes(cover_item.get_content())
    return str(out_path)


def _extract_html_text_and_title(html_bytes: bytes) -> tuple[str, str]:
    soup = BeautifulSoup(html_bytes, "lxml")
    for tag in soup(["script", "style", "nav"]):
        tag.decompose()

    heading = ""
    for h_tag in ("h1", "h2", "h3", "title"):
        el = soup.find(h_tag)
        if el:
            t = el.get_text(" ", strip=True)
            if t and len(t) <= 60:
                heading = t
                break

    paragraphs: list[str] = []
    body = soup.body or soup
    block_tags = body.find_all(["p", "h1", "h2", "h3", "h4", "blockquote", "li"])
    if block_tags:
        for el in block_tags:
            # 跳过包含子块级元素的容器，避免文本重复
            if el.find(["p", "blockquote", "li"]):
                continue
            txt = el.get_text("", strip=True)
            if txt:
                paragraphs.append(txt)
    else:
        raw = body.get_text("\n")
        paragraphs = [line.strip() for line in raw.splitlines() if line.strip()]

    text = normalize_novel_text("\n\n".join(paragraphs))
    return heading, text


def _is_noise_page(title: str, text: str) -> bool:
    clean_len = len(text.replace("\n", "").replace(" ", ""))
    if clean_len < 15:
        return True
    lower_t = title.strip().lower()
    noise_titles = ("cover", "封面", "版权", "copyright", "目录", "table of contents", "扉页")
    if any(lower_t == n or lower_t.startswith(n) for n in noise_titles) and clean_len < 350:
        return True
    return False


def parse_epub_book(path: Path, cover_out_dir: Path | None = None) -> ParsedBook:
    from inkvoice.parsers import ParsedBook, ParsedChapter

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        book = epub.read_epub(str(path), options={"ignore_ncx": False})

    titles = book.get_metadata("DC", "title")
    book_title = titles[0][0].strip() if titles and titles[0][0] else path.stem
    creators = book.get_metadata("DC", "creator")
    author = creators[0][0].strip() if creators and creators[0][0] else ""

    cover_path = _extract_cover(book, cover_out_dir)

    toc_map: dict[str, str] = {}
    _flatten_toc(book.toc, toc_map)

    items_by_id = {item.get_id(): item for item in book.get_items()}
    chapters: list[ParsedChapter] = []

    spine_ids = [entry[0] if isinstance(entry, tuple) else entry for entry in book.spine]
    seen_hrefs: set[str] = set()

    for sid in spine_ids:
        item = items_by_id.get(sid)
        if item is None or item.get_type() != ebooklib.ITEM_DOCUMENT:
            continue
        href = (item.get_name() or "").split("#")[0]
        if href in seen_hrefs:
            continue
        seen_hrefs.add(href)

        heading, text = _extract_html_text_and_title(item.get_content())
        toc_title = toc_map.get(href) or toc_map.get(Path(href).name) or ""
        chap_title = toc_title or heading or f"章节 {len(chapters) + 1}"

        if _is_noise_page(chap_title, text):
            continue

        # 去掉正文开头与章节标题完全重复的第一行，避免双遍朗读标题
        lines = text.split("\n")
        if lines and lines[0].strip() == chap_title.strip() and len(lines) > 1:
            body_text = "\n".join(lines[1:]).strip()
            if body_text:
                text = body_text

        chapters.append(
            ParsedChapter(
                volume_title=book_title,
                title=chap_title,
                raw_text=text,
            )
        )

    return ParsedBook(
        title=book_title,
        author=author,
        cover_path=cover_path,
        chapters=chapters,
    )
