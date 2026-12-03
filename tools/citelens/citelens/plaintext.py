"""Fallback for numbered citations ([1], [2, 定理3.1], [3-5]) that GROBID fails to link,
which happens for Japanese text (theses, 紀要). We read the PDF with pdftotext, take the
"[n] ..." reference list, and find the markers in the body ourselves."""
from __future__ import annotations

import re
import unicodedata
import shutil
import subprocess
from pathlib import Path

from . import grobid, tei
from .labels import HEADING, LABEL_LINE

MARK = re.compile(r"\[(\d{1,3}(?:\s*[-–,，]\s*\d{1,3})*)(?:\s*[,，]\s*([^\[\]]{1,40}))?\]")
SECTION = re.compile(r"^\s*(第\s*\d+\s*章.*|\d+(?:\.\d+){0,2}\.?\s+\S.{0,40}|付録.*|はじめに|初めに|おわりに|まとめ)\s*$")
CJK = re.compile(r"[　-ヿ㐀-鿿＀-￯]")


def _pages(pdf: Path) -> list[str]:
    if not shutil.which("pdftotext"):
        return []
    try:
        out = subprocess.run(["pdftotext", "-enc", "UTF-8", str(pdf), "-"], capture_output=True,
                             text=True, timeout=180).stdout
    except (subprocess.SubprocessError, OSError):
        return []
    return out.split("\f")


def check_text(pdf: Path) -> None:
    """Raise a readable error when the PDF has no usable text layer."""
    t = "\f".join(_pages(pdf))
    if not t:
        return  # pdftotext missing: let GROBID try
    chars = [c for c in t if not c.isspace()]
    pua = sum(0xE000 <= ord(c) <= 0xF8FF for c in chars)
    if len(chars) < 200:
        raise RuntimeError("PDFに文字情報がありません（スキャン画像のPDF）。OCR済みのPDFを使ってください")
    if pua > 0.3 * len(chars):
        raise RuntimeError("PDFの文字が壊れていて読めません（フォント埋め込みの問題）。"
                           "元のWord等からPDFを書き出し直すか、OCR済みのPDFを使ってください")


def _join(lines: list[str]) -> str:
    s = ""
    for l in lines:
        l = l.strip()
        if not l:
            continue
        if s and not (CJK.search(s[-1]) or CJK.search(l[0])):
            s += " "
        s += l
    return s


def _expand(nums: str) -> list[int]:
    out = []
    for part in re.split(r"[,，]", nums):
        m = re.match(r"\s*(\d+)\s*[-–]\s*(\d+)\s*$", part)
        if m and int(m.group(2)) - int(m.group(1)) < 30:
            out += range(int(m.group(1)), int(m.group(2)) + 1)
        elif part.strip().isdigit():
            out.append(int(part))
    return out


def _sentences(text: str) -> list[tuple[int, int]]:
    """Sentence spans; split after 。．! ? or '. ' (not inside numbers like 3.1)."""
    spans, a = [], 0
    for m in re.finditer(r"[。．！？]|[.!?](?=\s+[A-Z(\[]|$)", text):
        spans.append((a, m.end()))
        a = m.end()
    if a < len(text):
        spans.append((a, len(text)))
    return spans


def _fix_japanese(r: tei.Ref, text: str) -> None:
    """GROBID misreads '著者. タイトル. 出版社, 年.' style Japanese entries; split them by rule."""
    t = unicodedata.normalize("NFKC", text)
    if not CJK.search(t):
        return
    parts = [p.strip() for p in re.split(r"(?<!\d)\.\s*(?!\d)", t) if p.strip()]
    if len(parts) >= 2:
        r.authors = parts[0]
        r.title = parts[1].strip(" 「」『』\"")
    years = re.findall(r"(?<!\d)(19\d\d|20\d\d)(?!\d)", t)
    if years:
        r.year = int(years[-1])


def apply(pdf: Path, res: tei.ParseResult) -> tei.ParseResult:
    pages = _pages(pdf)
    if not pages:
        return res
    lines_by_page = [p.splitlines() for p in pages]
    # last reference heading in the document
    ref_at = None
    for pi, lines in enumerate(lines_by_page):
        for li, l in enumerate(lines):
            if HEADING.match(l):
                ref_at = (pi, li)
    if ref_at is None:
        return res
    # numbered entries after the heading
    entries: list[list] = []
    for pi in range(ref_at[0], len(lines_by_page)):
        for li, l in enumerate(lines_by_page[pi]):
            if pi == ref_at[0] and li <= ref_at[1]:
                continue
            m = LABEL_LINE.match(l)
            if m and m.group(1).strip().isdigit():
                entries.append([int(m.group(1)), m.group(2).strip()])
            elif entries and l.strip() and not l.strip().isdigit():
                if SECTION.match(l) and not l.strip()[0].isdigit():
                    break  # 付録 etc.
                entries[-1][1] = _join([entries[-1][1], l])
        else:
            continue
        break
    if len(entries) < 1:
        return res
    # Already good enough from GROBID: keep it.
    if len(res.cites) >= len(entries) and len(res.refs) >= 0.8 * len(entries):
        return res

    # Reuse GROBID's refs when they line up 1:1 with the list, else parse entries afresh.
    if len(res.refs) == len(entries):
        refs = res.refs
    else:
        parsed = grobid.citation_list([t for _, t in entries])
        refs = [p or tei.Ref(local_id="") for p in parsed]
    for (n, text), r in zip(entries, refs):
        _fix_japanese(r, text)
    by_num = {}
    for (n, text), r in zip(entries, refs):
        r.local_id = f"N:{n}"
        r.raw = r.raw or f"[{n}] {text}"
        by_num[n] = r.local_id

    cites = []
    section = None
    for pi, lines in enumerate(lines_by_page[: ref_at[0] + 1]):
        if pi == ref_at[0]:
            lines = lines[: ref_at[1]]
        # group lines into paragraphs; track section headings
        para: list[str] = []

        def flush():
            if not para:
                return
            text = _join(para)
            para.clear()
            for a, z in _sentences(text):
                sent = text[a:z].strip()
                off = text.index(sent, a) if sent else a
                for m in MARK.finditer(sent):
                    targets = [by_num[n] for n in _expand(m.group(1)) if n in by_num]
                    if not targets:
                        continue
                    loc = tei.find_locator(m.group(0), sent[m.end():], sent[:m.start()])
                    if not loc and m.group(2):
                        loc = m.group(2).strip()
                    for t in targets:
                        cites.append(tei.Cite(target=t, sentence=sent, mark_start=m.start(), mark_end=m.end(),
                                              marker=m.group(0), locator=loc, section=section, page=pi + 1))
                del off

        for l in lines:
            if not l.strip():
                flush()
            elif SECTION.match(l) and len(l.strip()) <= 40 and not MARK.search(l):
                flush()
                section = l.strip()
            else:
                para.append(l)
        flush()

    if res.cites and len(cites) <= len(res.cites):
        return res
    return tei.ParseResult(title=res.title, refs=refs, cites=cites)


def parse(pdf: Path) -> tei.ParseResult:
    """Text-only path (no GROBID fulltext): reference list + [n] markers from pdftotext."""
    return apply(pdf, tei.ParseResult(title=None))


def is_japanese(pdf: Path) -> bool:
    t = "".join(_pages(pdf)[:30])
    chars = [c for c in t if not c.isspace()]
    return bool(chars) and sum(bool(CJK.match(c)) for c in chars) > 0.1 * len(chars)
