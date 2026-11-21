"""Client for a local GROBID server. Consolidation (CrossRef lookups) is disabled so
nothing leaves the machine."""
from __future__ import annotations

import os
from pathlib import Path

import httpx

GROBID_URL = os.environ.get("GROBID_URL", "http://127.0.0.1:8070")


def alive() -> bool:
    try:
        return httpx.get(f"{GROBID_URL}/api/isalive", timeout=3).text.strip() == "true"
    except httpx.HTTPError:
        return False


def fulltext(pdf: Path) -> str:
    with open(pdf, "rb") as f:
        r = httpx.post(
            f"{GROBID_URL}/api/processFulltextDocument",
            files={"input": (pdf.name, f, "application/pdf")},
            data={
                "consolidateHeader": "0",
                "consolidateCitations": "0",
                "consolidateFunders": "0",
                "includeRawCitations": "1",
                "segmentSentences": "1",
                "teiCoordinates": ["ref", "biblStruct", "s", "head", "p"],
            },
            timeout=600,
        )
    if r.status_code != 200:
        raise RuntimeError(f"GROBID error {r.status_code}: {r.text[:300]}")
    return r.text


def citation_list(citations: list[str]) -> list:
    """Parse raw reference strings with local GROBID; returns tei.Ref (or None) per input."""
    from lxml import etree

    from . import tei
    out = []
    for i in range(0, len(citations), 50):
        chunk = citations[i:i + 50]
        r = httpx.post(f"{GROBID_URL}/api/processCitationList",
                       data={"citations": chunk, "consolidateCitations": "0", "includeRawCitations": "1"},
                       headers={"Accept": "application/xml"}, timeout=300)
        if r.status_code != 200:
            out += [None] * len(chunk)
            continue
        root = etree.fromstring(r.content, parser=etree.XMLParser(recover=True))
        bibls = root.xpath("//t:biblStruct", namespaces=tei.NS)
        parsed = [tei.parse_bibl(b) for b in bibls]
        out += (parsed + [None] * len(chunk))[:len(chunk)]
    return out
