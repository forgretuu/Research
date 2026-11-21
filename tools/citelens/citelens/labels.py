"""Fallback for bibliographies with alphabetic labels ([H 4], [C-Chu 1], [Lott]), common in
math papers. GROBID often mis-segments such lists and leaves in-text citations unlinked.
We re-read the list with pdftotext, let local GROBID parse each entry, and resolve
citations by label."""
from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

from . import grobid, tei

LABEL_LINE = re.compile(r"^\s*\[([^\[\]]{1,20})\]\s+(\S.*)$")
HEADING = re.compile(r"^\s*(?:\d+\.?\s*)?(References|Bibliography|REFERENCES|BIBLIOGRAPHY|参考文献)\s*$")


def labeled_entries(pdf: Path) -> list[tuple[str, str]]:
    """[(label, entry text)] from the paper's reference list, or [] if not label-style."""
    if not shutil.which("pdftotext"):
        return []
    try:
        text = subprocess.run(["pdftotext", "-enc", "UTF-8", str(pdf), "-"], capture_output=True,
                              text=True, timeout=120).stdout
    except (subprocess.SubprocessError, OSError):
        return []
    lines = text.splitlines()
    start = max((i for i, l in enumerate(lines) if HEADING.match(l)), default=None)
    if start is None:  # no heading: take the last run of labeled lines
        idx = [i for i, l in enumerate(lines) if LABEL_LINE.match(l)]
        if not idx:
            return []
        start = idx[0] if len(idx) < 5 else idx[-min(len(idx), 400)]
    entries: list[list[str]] = []
    for l in lines[start:]:
        m = LABEL_LINE.match(l)
        if m:
            entries.append([m.group(1).strip(), m.group(2).strip()])
        elif entries and l.strip() and not l.strip().isdigit():
            entries[-1][1] += " " + l.strip()
    entries = [(lab, re.sub(r"-\s+(?=[a-z])", "", txt)) for lab, txt in entries]
    # numeric labels ([12]) are handled well by GROBID itself
    alpha = [e for e in entries if re.search(r"[A-Za-z]", e[0])]
    return alpha if len(alpha) >= 5 and len(alpha) >= 0.7 * len(entries) else []


def _bracket(sentence: str, a: int, z: int) -> tuple[int, int]:
    """Widen [a, z) to the whole '[...]' that contains it (GROBID often splits one bracket)."""
    left = sentence.rfind("[", 0, z)
    if left == -1 or "]" in sentence[left:a]:
        return a, z
    right = sentence.find("]", max(a, left))
    return left, (right + 1 if right != -1 and right - left < 120 else z)


def _key(p: str) -> str:
    return p.lower().replace(" ", "")


def _resolve(marker: str, lower: dict) -> tuple[list[str], list[str]]:
    """'[H 7,8]' -> H 7, H 8 ; '[H 4, §16 -22, 25]' -> H 4 + locator '§16 -22, 25'."""
    targets, rest = [], []
    prefix = None
    in_locator = False
    for p in _split_marker(marker):
        k = _key(p)
        if not in_locator and k in lower:
            targets.append(lower[k])
            m = re.match(r"^(.*?)\s*\d+$", p)
            prefix = m.group(1) if m and m.group(1) else None
        elif not in_locator and prefix and re.fullmatch(r"\d+", p) and _key(prefix + p) in lower:
            targets.append(lower[_key(prefix + p)])
        else:
            in_locator = True
            rest.append(p)
    return list(dict.fromkeys(targets)), rest


def _split_marker(marker: str) -> list[str]:
    inner = marker[marker.rfind("[") + 1:] if "[" in marker else marker
    inner = inner.split("]")[0]
    return [p.strip() for p in re.split(r"[;,]", inner) if p.strip()]


def needs_fallback(res: tei.ParseResult, n_labeled: int, n_unlinked: int) -> bool:
    linked = len(res.cites)
    return n_labeled > 0 and (n_labeled > 1.3 * len(res.refs) or n_unlinked > linked)


def apply(pdf: Path, tei_xml: str, res: tei.ParseResult) -> tei.ParseResult:
    entries = labeled_entries(pdf)
    unlinked = [c for c in res.unlinked]
    if not needs_fallback(res, len(entries), len(unlinked)):
        return res
    parsed = grobid.citation_list([t for _, t in entries])
    refs = []
    for (label, text), b in zip(entries, parsed):
        r = b or tei.Ref(local_id="")
        r.local_id = "L:" + label
        r.raw = f"[{label}] {text}"
        refs.append(r)
    labels = {r.local_id[2:]: r.local_id for r in refs}
    lower = {k.lower().replace(" ", ""): v for k, v in labels.items()}
    cites = []
    seen = set()
    for c in res.cites + unlinked:
        a, z = _bracket(c.sentence, c.mark_start, c.mark_end)
        if (c.sentence, a) in seen:
            continue
        seen.add((c.sentence, a))
        targets, rest = _resolve(c.sentence[a:z], lower)
        if not targets:
            continue
        loc = tei.find_locator(", ".join(rest), c.sentence[z:], c.sentence[:a]) or ("; ".join(rest) or None)
        for t in targets:
            cites.append(tei.Cite(target=t, sentence=c.sentence, mark_start=a, mark_end=z,
                                  marker=c.sentence[a:z], locator=loc, section=c.section, page=c.page))
    return tei.ParseResult(title=res.title, refs=refs, cites=cites)
