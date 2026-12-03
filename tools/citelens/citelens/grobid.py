"""Client for a local GROBID server. Consolidation (CrossRef lookups) is disabled so
nothing leaves the machine."""
from __future__ import annotations

import os
from pathlib import Path

import httpx

GROBID_URL = os.environ.get("GROBID_URL", "http://127.0.0.1:8070")


def alive(timeout: float = 3) -> bool:
    try:
        return httpx.get(f"{GROBID_URL}/api/isalive", timeout=timeout).text.strip() == "true"
    except httpx.HTTPError:
        return False


def wait_ready(max_wait: float = 1800) -> None:
    """Block until GROBID answers. A busy GROBID (long PDF in progress) stops answering
    isalive, so only give up if it is unreachable for a long time or refuses connections."""
    import time
    t0 = time.monotonic()
    refused = 0
    while True:
        try:
            if httpx.get(f"{GROBID_URL}/api/isalive", timeout=15).text.strip() == "true":
                return
        except httpx.ConnectError:
            refused += 1
            if refused >= 20:  # ~1 min of refused connections: really not running
                raise RuntimeError("GROBIDに接続できません（run.sh で起動しているか確認）")
        except httpx.HTTPError:
            pass  # busy: keep waiting
        if time.monotonic() - t0 > max_wait:
            raise RuntimeError("GROBIDが長時間応答しません（docker compose restart で再起動してから再試行）")
        time.sleep(3)


def fulltext(pdf: Path) -> str:
    try:
        return _fulltext(pdf)
    except httpx.TimeoutException as e:
        raise RuntimeError("解析が15分以内に終わりませんでした（ページ数の多いPDFの可能性）") from e


def _fulltext(pdf: Path) -> str:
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
            timeout=httpx.Timeout(900, connect=30),
        )
    if r.status_code == 503:
        raise RuntimeError("GROBIDが混雑しています（しばらくして再試行）")
    if r.status_code != 200:
        raise RuntimeError(f"論文解析（GROBID）でエラーが発生しました（{r.status_code}）: {r.text[:300]}")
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
