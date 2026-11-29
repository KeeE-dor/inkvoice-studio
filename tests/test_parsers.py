"""测试中文 TXT（UTF-8 / GB18030）与 EPUB 解析及分章逻辑。"""

from __future__ import annotations

from pathlib import Path

from ebooklib import epub

from inkvoice.parsers import parse_ebook_file
from inkvoice.parsers.txt_parser import parse_txt_book


def test_parse_gb18030_chinese_txt(tmp_path: Path):
    novel = (
        "第一卷 启程\n\n"
        "楔子\n"
        "山雨欲来风满楼。\n\n"
        "第一章 初入青云\n"
        "“你是何人？”少年冷声问道。\n"
        "老者笑了笑，没有说话。\n\n"
        "第2章 风波再起\n"
        "夜色渐深，客栈外脚步声杂沓而来。\n"
    )
    txt_file = tmp_path / "卷一.txt"
    txt_file.write_bytes(novel.encode("gb18030"))

    chapters = parse_txt_book(txt_file, volume_title="卷一")
    assert len(chapters) == 3
    assert chapters[0]["title"] == "楔子"
    assert chapters[1]["title"] == "第一章 初入青云"
    assert "“你是何人？”" in chapters[1]["raw_text"]
    assert chapters[2]["title"] == "第2章 风波再起"
    assert chapters[1]["volume_title"] == "第一卷 启程"


def test_parse_light_novel_inline_volume_and_chapter(tmp_path: Path):
    novel = (
        "第一卷 黄昏之星龙咆哮 序章\n"
        "序章正文内容。\n\n"
        "第一卷 黄昏之星龙咆哮 一章 铁与血\n"
        "一章正文内容。\n\n"
        "第二卷 阴谋之都龙驰骋 二章 帝都日常\n"
        "二章正文内容。\n"
    )
    txt_file = tmp_path / "轻小说.txt"
    txt_file.write_text(novel, encoding="utf-8")

    chapters = parse_txt_book(txt_file)
    assert [c["title"] for c in chapters] == ["序章", "一章 铁与血", "二章 帝都日常"]
    assert chapters[0]["volume_title"] == "第一卷 黄昏之星龙咆哮"
    assert chapters[1]["volume_title"] == "第一卷 黄昏之星龙咆哮"
    assert chapters[2]["volume_title"] == "第二卷 阴谋之都龙驰骋"


def test_parse_txt_without_headings_splits_by_length(tmp_path: Path):
    paras = [f"这是第{i}段测试正文内容。" * 40 for i in range(15)]
    txt_file = tmp_path / "无标题小说.txt"
    txt_file.write_text("\n\n".join(paras), encoding="utf-8")

    chapters = parse_txt_book(txt_file)
    assert len(chapters) >= 2
    assert chapters[0]["title"] == "第1节"


def test_parse_epub_book_with_chapters_and_cover(tmp_path: Path):
    book = epub.EpubBook()
    book.set_identifier("id-001")
    book.set_title("青云剑录")
    book.set_language("zh")
    book.add_author("墨客")

    # 1x1 valid PNG bytes
    tiny_png = (
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
        b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0"
        b"\x00\x00\x03\x01\x01\x00\xc9\xfe\x92\xef\x00\x00\x00\x00IEND\xaeB`\x82"
    )
    book.set_cover("cover.png", tiny_png)

    c1 = epub.EpubHtml(title="第一章 剑起", file_name="chap_01.xhtml", lang="zh")
    c1.content = (
        "<html><body><h1>第一章 剑起</h1>"
        "<p>“拔剑吧！”林风喝道。</p>"
        "<p>四周鸦雀无声。</p></body></html>"
    )
    c2 = epub.EpubHtml(title="第二章 破局", file_name="chap_02.xhtml", lang="zh")
    c2.content = (
        "<html><body><h1>第二章 破局</h1>"
        "<p>一道剑光划破长空，落入深渊之中。</p></body></html>"
    )
    book.add_item(c1)
    book.add_item(c2)
    book.toc = (epub.Link("chap_01.xhtml", "第一章 剑起", "c1"), epub.Link("chap_02.xhtml", "第二章 破局", "c2"))
    book.add_item(epub.EpubNcx())
    book.add_item(epub.EpubNav())
    book.spine = ["nav", c1, c2]

    epub_path = tmp_path / "test_book.epub"
    epub.write_epub(str(epub_path), book)

    cover_dir = tmp_path / "covers"
    parsed = parse_ebook_file(epub_path, cover_out_dir=cover_dir)
    assert parsed.title == "青云剑录"
    assert parsed.author == "墨客"
    assert parsed.cover_path and Path(parsed.cover_path).exists()
    assert len(parsed.chapters) == 2
    assert parsed.chapters[0].title == "第一章 剑起"
    assert "“拔剑吧！”林风喝道。" in parsed.chapters[0].raw_text
    assert not parsed.chapters[0].raw_text.startswith("第一章 剑起")


def test_parse_single_spine_div_br_light_novel_epub(tmp_path: Path):
    book = epub.EpubBook()
    book.set_identifier("id-002")
    book.set_title("第一卷 轻小说测试")
    book.set_language("zh")

    vol = epub.EpubHtml(title="第一卷", file_name="Volume_0.xhtml", lang="zh")
    vol.content = (
        "<html><body>"
        '<div class="volumetitle"><h2>第一卷 轻小说测试</h2></div>'
        '<div class="chaptertitle"><div id="chapter_1"><h3>序章</h3></div></div>'
        '<div class="chaptercontent">清晨的阳光照进教室，少女站在窗边看着操场上奔跑的同学。<br/><br/>“你终于来了啊，今天可不能再迟到了，社团活动马上就要开始了。”她笑着说道，随后转身递过便当盒。</div>'
        '<div class="chaptertitle"><div id="chapter_2"><h3>第一章 新的开始</h3></div></div>'
        '<div class="chaptercontent">放学后的社团活动室里一片吵闹，大家正围在长桌旁边讨论周末的安排。<br/><br/>“谁把我放在桌上的草莓蛋糕吃掉了！明明贴了名字的！”她气鼓鼓地拍着桌子质问大家。</div>'
        "</body></html>"
    )
    book.add_item(vol)
    book.toc = (epub.Link("Volume_0.xhtml#chapter_1", "序章", "c1"), epub.Link("Volume_0.xhtml#chapter_2", "第一章 新的开始", "c2"))
    book.add_item(epub.EpubNcx())
    book.add_item(epub.EpubNav())
    book.spine = ["nav", vol]

    epub_path = tmp_path / "ln_book.epub"
    epub.write_epub(str(epub_path), book)

    parsed = parse_ebook_file(epub_path)
    assert len(parsed.chapters) == 2
    assert parsed.chapters[0].title == "序章"
    assert "“你终于来了啊，今天可不能再迟到了，社团活动马上就要开始了。”" in parsed.chapters[0].raw_text
    assert parsed.chapters[1].title == "第一章 新的开始"
    assert "“谁把我放在桌上的草莓蛋糕吃掉了！明明贴了名字的！”" in parsed.chapters[1].raw_text
