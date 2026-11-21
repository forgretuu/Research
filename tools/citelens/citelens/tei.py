"""Parse GROBID TEI XML into references and in-text citations."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from lxml import etree

NS = {"t": "http://www.tei-c.org/ns/1.0"}
XML_ID = "{http://www.w3.org/XML/1998/namespace}id"


@dataclass
class Ref:
    local_id: str
    title: str | None = None
    authors: str | None = None
    year: int | None = None
    doi: str | None = None
    arxiv: str | None = None
    venue: str | None = None
    raw: str | None = None


@dataclass
class Cite:
    target: str  # Ref.local_id
    sentence: str
    mark_start: int
    mark_end: int
    marker: str
    locator: str | None = None
    section: str | None = None
    page: int | None = None


@dataclass
class ParseResult:
    title: str | None
    refs: list[Ref] = field(default_factory=list)
    cites: list[Cite] = field(default_factory=list)
    unlinked: list[Cite] = field(default_factory=list)  # bibr refs GROBID could not resolve


# ---------------------------------------------------------------- locators
_NUM = r"(?:\(\d+(?:\.\d+)*[a-z]?\)|[A-Z]?\d+(?:\s*[.\-–:]\s*\d+)*[a-z]?)"
_EN_KW = (
    r"Theorems?|Thms?\.?|Lemmas?|Lem\.?|Propositions?|Props?\.?|Corollary|Corollaries|Cor\.?|"
    r"Definitions?|Defs?\.?|Remarks?|Rem\.?|Examples?|Exs?\.?|Conjecture|Conj\.?|Claim|"
    r"Sections?|Sects?\.?|Secs?\.?|Chapters?|Chaps?\.?|Ch\.?|Appendix|App\.?|Part|"
    r"Equations?|Eqs?\.?|Figures?|Figs?\.?|Tables?|Tabs?\.?|Algorithms?|Algs?\.?|"
    r"Pages?|pp?\.|Lines?|Problem|Exercise|Step|Assumption|Hypothesis|Axiom|Rule"
)
_EN = rf"(?:\b(?:{_EN_KW})|§§?)\s*{_NUM}(?:\s*(?:,|and|&|–|-)\s*{_NUM})*"
_JA = rf"(?:定理|補題|命題|系|定義|注意|例題?|予想|仮定|公理|アルゴリズム|式|図|表)\s*{_NUM}|第\s*\d+\s*[章節部]|\d+\s*(?:ページ|頁)|p\.\s*\d+"
LOCATOR_RE = re.compile(rf"(?:{_EN}|{_JA})", re.IGNORECASE)
# "Theorem 3.1 of [12]" / "Lemma 2 in [5]" : locator just *before* the marker.
BEFORE_RE = re.compile(rf"({_EN}|{_JA})\s*(?:of|in|from|from the|in the|of the|の)?\s*[(\[]?\s*$", re.IGNORECASE)


def find_locator(marker: str, after: str, before: str) -> str | None:
    """Pick out e.g. 'Thm 3.1', 'p. 45', '§2' that pins down where in the cited work."""
    found: list[str] = []
    # inside the marker itself: "[12, Thm 3.1]" or "(Smith 2020, p. 45)"
    for m in LOCATOR_RE.finditer(marker):
        found.append(m.group(0))
    # right after the marker, up to the closing bracket: "[12" ", Thm 3.1]"
    tail = after[:60]
    close = re.search(r"[\])]", tail)
    if close and re.match(r"^\s*[,;:]", tail):
        for m in LOCATOR_RE.finditer(tail[: close.start()]):
            found.append(m.group(0))
    # "Theorem 3.1 of [12]"
    m = BEFORE_RE.search(before[-60:])
    if m:
        found.append(m.group(1))
    found = [re.sub(r"\s+", " ", f).strip(" ,;") for f in found]
    seen: list[str] = []
    for f in found:
        if f and f not in seen:
            seen.append(f)
    return "; ".join(seen) or None


# ---------------------------------------------------------------- helpers
def _text(el) -> str:
    return re.sub(r"\s+", " ", "".join(el.itertext())).strip() if el is not None else ""


def _first(el, path: str):
    r = el.xpath(path, namespaces=NS)
    return r[0] if r else None


def _page(el) -> int | None:
    coords = el.get("coords")
    if not coords:
        return None
    try:
        return int(coords.split(",")[0])
    except ValueError:
        return None


def _walk(el, buf: list[str], spans: dict):
    """Flatten el into text, recording (start, end) of every descendant element."""
    if el.text:
        buf.append(el.text)
    for child in el:
        if not isinstance(child.tag, str):  # comments / PIs
            if child.tail:
                buf.append(child.tail)
            continue
        start = sum(map(len, buf))
        _walk(child, buf, spans)
        spans[child] = (start, sum(map(len, buf)))
        if child.tail:
            buf.append(child.tail)


def _normalize_ws(text: str, spans: dict) -> tuple[str, dict]:
    """Collapse whitespace while keeping span offsets consistent."""
    out: list[str] = []
    mapping = [0] * (len(text) + 1)
    prev_space = True
    for i, ch in enumerate(text):
        mapping[i] = len(out)
        if ch.isspace():
            if not prev_space:
                out.append(" ")
            prev_space = True
        else:
            out.append(ch)
            prev_space = False
    mapping[len(text)] = len(out)
    s = "".join(out).rstrip()
    n = len(s)
    return s, {k: (min(mapping[a], n), min(mapping[b], n)) for k, (a, b) in spans.items()}


# ---------------------------------------------------------------- main
def parse_bibl(b) -> Ref:
    ref = Ref(local_id=b.get(XML_ID) or "")
    title = _first(b, "t:analytic/t:title[@level='a']")
    if title is None:
        title = _first(b, "t:analytic/t:title")
    if title is None or not _text(title):
        title = _first(b, "t:monogr/t:title")
    ref.title = _text(title) or None
    authors = []
    for p in b.xpath("(t:analytic|t:monogr)[1]/t:author/t:persName", namespaces=NS):
        sur = _text(_first(p, "t:surname"))
        fore = " ".join(_text(f) for f in p.xpath("t:forename", namespaces=NS))
        if sur:
            authors.append(f"{fore} {sur}".strip())
    ref.authors = ", ".join(authors) or None
    date = _first(b, ".//t:imprint/t:date")
    if date is not None:
        y = re.search(r"\d{4}", date.get("when") or _text(date))
        ref.year = int(y.group(0)) if y else None
    doi = _first(b, ".//t:idno[@type='DOI']")
    ref.doi = _text(doi).lower() or None if doi is not None else None
    ax = _first(b, ".//t:idno[@type='arXiv']")
    if ax is not None:
        m = re.search(r"(\d{4}\.\d{4,5}|[a-z\-]+(?:\.[A-Z]{2})?/\d{7})", _text(ax))
        ref.arxiv = m.group(1) if m else None
    if _first(b, "t:analytic/t:title") is not None:
        venue = _first(b, "t:monogr/t:title")
        ref.venue = _text(venue) or None
    raw = _first(b, "t:note[@type='raw_reference']")
    ref.raw = _text(raw) or None
    if not ref.arxiv and ref.raw:
        m = re.search(r"arXiv[:\s]*(\d{4}\.\d{4,5})", ref.raw, re.IGNORECASE)
        ref.arxiv = m.group(1) if m else None
    if not ref.doi and ref.raw:
        m = re.search(r"\b(10\.\d{4,9}/[^\s,;]+[^\s,;.])", ref.raw)
        ref.doi = m.group(1).lower() if m else None
    return ref


def parse_tei(xml: bytes | str) -> ParseResult:
    if isinstance(xml, str):
        xml = xml.encode()
    root = etree.fromstring(xml, parser=etree.XMLParser(huge_tree=True, recover=True))
    title = _text(_first(root, "//t:teiHeader//t:titleStmt/t:title")) or None
    res = ParseResult(title=title)
    for b in root.xpath("//t:back//t:listBibl/t:biblStruct", namespaces=NS):
        res.refs.append(parse_bibl(b))

    text_el = _first(root, "//t:text")
    if text_el is None:
        return res
    done_containers = set()
    for ref in text_el.xpath(".//t:ref[@type='bibr']", namespaces=NS):
        container = _first(ref, "ancestor::t:s[1]")
        if container is None:
            container = _first(ref, "ancestor::*[self::t:p or self::t:note or self::t:figDesc or self::t:head or self::t:item][1]")
        if container is None or container in done_containers:
            continue
        done_containers.add(container)
        buf: list[str] = []
        spans: dict = {}
        _walk(container, buf, spans)
        sentence, spans = _normalize_ws("".join(buf), spans)
        head = _first(container, "ancestor::t:div[t:head][1]/t:head")
        section = _text(head) or None
        if head is not None and head.get("n"):
            section = f"{head.get('n')} {section}"
        page_default = _page(container)
        for r in container.xpath(".//t:ref[@type='bibr']", namespaces=NS):
            if r not in spans:
                continue
            a, z = spans[r]
            marker = sentence[a:z]
            loc = find_locator(marker, sentence[z:], sentence[:a])
            if not r.get("target"):
                res.unlinked.append(Cite(target="", sentence=sentence, mark_start=a, mark_end=z, marker=marker,
                                         locator=loc, section=section, page=_page(r) or page_default))
                continue
            for target in r.get("target").split():
                res.cites.append(Cite(
                    target=target.lstrip("#"), sentence=sentence, mark_start=a, mark_end=z,
                    marker=marker, locator=loc, section=section,
                    page=_page(r) or page_default,
                ))
    return res
