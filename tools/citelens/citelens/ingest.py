"""Turn a user-supplied URL into a local PDF. The only network traffic in the app
besides localhost: fetching the URL the user pasted (and a PDF link on that page)."""
from __future__ import annotations

import re
from pathlib import Path
from urllib.parse import urljoin

import httpx

UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126 Safari/537.36"


class FetchError(Exception):
    pass


def normalize_url(url: str) -> str:
    url = url.strip()
    if re.fullmatch(r"10\.\d{4,9}/\S+", url):
        url = "https://doi.org/" + url
    if re.fullmatch(r"\d{4}\.\d{4,5}(v\d+)?", url):
        url = "https://arxiv.org/pdf/" + url
    m = re.match(r"https?://(?:www\.)?arxiv\.org/(?:abs|html)/([^?#]+?)/?$", url)
    if m:
        url = f"https://arxiv.org/pdf/{m.group(1)}"
    m = re.match(r"https?://openreview\.net/forum\?id=([^&]+)", url)
    if m:
        url = f"https://openreview.net/pdf?id={m.group(1)}"
    m = re.match(r"https?://(?:www\.)?aclanthology\.org/([^/]+?)/?$", url)
    if m and not url.endswith(".pdf"):
        url = f"https://aclanthology.org/{m.group(1)}.pdf"
    return url


def _pdf_link_in_html(html: str, base: str) -> str | None:
    pats = [
        r'<meta[^>]+name=["\']citation_pdf_url["\'][^>]+content=["\']([^"\']+)',
        r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+name=["\']citation_pdf_url',
        r'<link[^>]+type=["\']application/pdf["\'][^>]+href=["\']([^"\']+)',
        r'href=["\']([^"\']+\.pdf(?:\?[^"\']*)?)["\']',
    ]
    for p in pats:
        m = re.search(p, html, re.IGNORECASE)
        if m:
            return urljoin(base, m.group(1).replace("&amp;", "&"))
    return None


def fetch_pdf(url: str, dest: Path) -> str:
    """Download url (or the PDF it links to) to dest. Returns the final URL."""
    url = normalize_url(url)
    with httpx.Client(follow_redirects=True, timeout=60, headers={"User-Agent": UA}) as c:
        for _ in range(2):
            try:
                r = c.get(url)
            except httpx.HTTPError as e:
                raise FetchError(f"URLに接続できませんでした（ネット接続・URLを確認）: {url}") from e
            if r.status_code >= 400:
                raise FetchError(f"URLにアクセスできませんでした（HTTP {r.status_code}）: {url}")
            if r.content[:5] == b"%PDF-":
                dest.write_bytes(r.content)
                return str(r.url)
            ctype = r.headers.get("content-type", "")
            if "html" not in ctype:
                raise FetchError(f"PDFでもHTMLでもない応答でした ({ctype})")
            nxt = _pdf_link_in_html(r.text, str(r.url))
            if not nxt or nxt == url:
                break
            url = nxt
    raise FetchError("このURLからPDFを取得できませんでした（有料・ログイン必須の可能性）。PDFを直接アップロードしてください。")
