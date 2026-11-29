"""中文有声书 TTS 朗读前文本归一化（Text Normalization）与超长单句安全切分。"""

from __future__ import annotations

import re

_DIGITS = "零一二三四五六七八九"
_TAG_SPLIT_RE = re.compile(r"(<[^<>]+>)")
_YEAR_RE = re.compile(r"(?<!\d)((?:19|20)\d{2})年")
_ORDINAL_CHAPTER_RE = re.compile(r"第\s*(\d{1,5})\s*([章卷回节集季部天次名步层排])")
_PERCENT_RE = re.compile(r"(?<!\d)(\d+(?:\.\d+)?)\s*%")
_NUMBER_RE = re.compile(r"(?<!\d)(\d{1,6})(?:\.(\d+))?")
_VS_RE = re.compile(r"(?<![A-Za-z])vs\.?(?![A-Za-z])", re.IGNORECASE)
_CLAUSE_SPLIT_RE = re.compile(r"(?<=[。！？；\n])")
_SUBCLAUSE_SPLIT_RE = re.compile(r"(?<=[，、：])")


def _int_to_zh(num_str: str) -> str:
    n = int(num_str)
    if n == 0:
        return "零"
    if n < 10:
        return _DIGITS[n]
    if n < 20:
        return "十" + (_DIGITS[n % 10] if n % 10 else "")
    if n < 100:
        tens, ones = divmod(n, 10)
        return _DIGITS[tens] + "十" + (_DIGITS[ones] if ones else "")

    def _under_10000(v: int) -> str:
        units = ["", "十", "百", "千"]
        s = str(v)
        out: list[str] = []
        zero_pending = False
        for idx, ch in enumerate(s):
            d = int(ch)
            pos = len(s) - 1 - idx
            if d == 0:
                zero_pending = True
            else:
                if zero_pending and out:
                    out.append("零")
                out.append(_DIGITS[d] + units[pos])
                zero_pending = False
        res = "".join(out)
        if 10 <= v < 20 and res.startswith("一十"):
            res = res[1:]
        return res or "零"

    if n < 10000:
        return _under_10000(n)

    wan, rem = divmod(n, 10000)
    prefix = _under_10000(wan) + "万"
    if rem == 0:
        return prefix
    if rem < 1000:
        return prefix + "零" + _under_10000(rem)
    return prefix + _under_10000(rem)


def _decimal_to_zh(int_part: str, frac_part: str | None) -> str:
    base = _int_to_zh(int_part)
    if not frac_part:
        return base
    return base + "点" + "".join(_DIGITS[int(c)] for c in frac_part)


def _normalize_plain_segment(seg: str) -> str:
    if not seg:
        return seg
    seg = _YEAR_RE.sub(lambda m: "".join(_DIGITS[int(c)] for c in m.group(1)) + "年", seg)
    seg = _ORDINAL_CHAPTER_RE.sub(lambda m: f"第{_int_to_zh(m.group(1))}{m.group(2)}", seg)
    seg = _PERCENT_RE.sub(
        lambda m: "百分之" + _decimal_to_zh(*m.group(1).split(".", 1))
        if "." in m.group(1)
        else "百分之" + _int_to_zh(m.group(1)),
        seg,
    )
    seg = _VS_RE.sub("对阵", seg)
    seg = _NUMBER_RE.sub(lambda m: _decimal_to_zh(m.group(1), m.group(2)), seg)
    return seg


def normalize_tts_for_speech(text: str) -> str:
    """将常见阿拉伯数字、年份、百分比、第N章及 vs 等转为中文口语读法，保留行内 <...> 标签不动。"""
    if not text:
        return ""
    parts = _TAG_SPLIT_RE.split(text)
    out: list[str] = []
    for part in parts:
        if part.startswith("<") and part.endswith(">"):
            out.append(part)
        else:
            out.append(_normalize_plain_segment(part))
    return "".join(out)


def split_long_tts_text(text: str, *, max_chars: int = 180) -> list[str]:
    """将超过 max_chars 的超长台词按句末/句中标点安全拆分为多段，避免单次推理过长导致吞字或飘音。"""
    clean = (text or "").strip()
    if not clean or len(clean) <= max_chars:
        return [clean] if clean else []

    raw_sentences = [s.strip() for s in _CLAUSE_SPLIT_RE.split(clean) if s.strip()]
    pieces: list[str] = []
    for sent in raw_sentences:
        if len(sent) <= max_chars:
            pieces.append(sent)
            continue
        sub_parts = [p.strip() for p in _SUBCLAUSE_SPLIT_RE.split(sent) if p.strip()]
        for sp in sub_parts:
            if len(sp) <= max_chars:
                pieces.append(sp)
            else:
                # 兜底硬切，尽量不在 <...> 标签中间切断
                cur = sp
                while len(cur) > max_chars:
                    cut = max_chars
                    open_idx = cur.rfind("<", 0, cut)
                    close_idx = cur.rfind(">", 0, cut)
                    if open_idx > close_idx:
                        cut = open_idx if open_idx > 0 else cut
                    pieces.append(cur[:cut].strip())
                    cur = cur[cut:].strip()
                if cur:
                    pieces.append(cur)

    grouped: list[str] = []
    buf = ""
    for p in pieces:
        if not buf:
            buf = p
        elif len(buf) + len(p) + 1 <= max_chars:
            buf = f"{buf} {p}"
        else:
            grouped.append(buf)
            buf = p
    if buf:
        grouped.append(buf)
    return grouped
