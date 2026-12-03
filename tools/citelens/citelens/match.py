"""Group references from different papers that point to the same work."""
from __future__ import annotations

import re
import unicodedata
from collections import defaultdict

from rapidfuzz import fuzz

TITLE_THRESHOLD = 92
RAW_THRESHOLD = 88


def norm_title(t: str | None) -> str:
    if not t:
        return ""
    t = unicodedata.normalize("NFKC", t).lower()
    # drop accents on Latin letters, keep Japanese/Chinese characters as they are
    d = unicodedata.normalize("NFKD", t)
    t = unicodedata.normalize("NFKC", "".join(
        c for i, c in enumerate(d) if not (unicodedata.combining(c) and i and d[i - 1] < "\u0250")))
    t = re.sub(r"[^\w ]+|_", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    # spaces between CJK characters are layout noise
    return re.sub(r"(?<=[\u3040-\u9fff]) (?=[\u3040-\u9fff])", "", t)


def weight(t: str) -> int:
    """Rough information length: a CJK character counts like ~3 Latin letters."""
    return sum(3 if "\u3040" <= c <= "\u9fff" else 1 for c in t)


class UF:
    def __init__(self):
        self.p: dict[int, int] = {}

    def find(self, x: int) -> int:
        self.p.setdefault(x, x)
        while self.p[x] != x:
            self.p[x] = self.p[self.p[x]]
            x = self.p[x]
        return x

    def union(self, a: int, b: int) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.p[max(ra, rb)] = min(ra, rb)


def _years_ok(a, b) -> bool:
    return a is None or b is None or abs(a - b) <= 1


def title_variants(t: str | None) -> list[str]:
    """Normalized title, plus the part after the last '. ' when GROBID glued author
    names onto the front (e.g. 'Raquel Urtasun, and Sanja Fidler. Skip-thought vectors')."""
    out = [norm_title(t)]
    if t and ". " in t:
        tail = norm_title(t.rsplit(". ", 1)[1])
        if weight(tail) >= 12 and tail not in out:
            out.append(tail)
    return [x for x in out if weight(x) >= 12]


def cluster(refs: list[dict], merges=(), splits=()) -> dict[int, int]:
    """refs: dicts with id, paper_id, title, year, doi, arxiv, raw.
    Returns ref id -> cluster root id. `splits` are ref ids forced into their own cluster;
    `merges` are (a, b) pairs forced together."""
    uf = UF()
    split_set = set(splits)
    for r in refs:
        uf.find(r["id"])
    active = [r for r in refs if r["id"] not in split_set]

    for key in ("doi", "arxiv"):
        by: dict[str, int] = {}
        for r in active:
            v = (r.get(key) or "").lower().strip()
            if v:
                if v in by:
                    uf.union(by[v], r["id"])
                else:
                    by[v] = r["id"]

    # Fuzzy title match, blocked by the first 2 significant words to keep it fast.
    titled = [(r, t) for r in active for t in title_variants(r.get("title"))]
    blocks: dict[str, list] = defaultdict(list)
    for r, t in titled:
        words = [w for w in t.split() if len(w) > 3][:3]
        if re.search(r"[\u3040-\u9fff]", t):  # Japanese titles have few spaces: block on prefix
            words.append("^" + t.replace(" ", "")[:3])
        for w in words:
            blocks[w].append((r, t))
    seen_pairs = set()
    for items in blocks.values():
        for i in range(len(items)):
            ri, ti = items[i]
            for j in range(i + 1, len(items)):
                rj, tj = items[j]
                pair = (ri["id"], rj["id"], ti, tj)
                if pair in seen_pairs or ri["paper_id"] == rj["paper_id"]:
                    continue
                seen_pairs.add(pair)
                score = fuzz.token_sort_ratio(ti, tj)
                # A long, identical title wins even when GROBID mis-read the year.
                if score == 100 and weight(ti) >= 30 or \
                        score >= TITLE_THRESHOLD and _years_ok(ri.get("year"), rj.get("year")):
                    uf.union(ri["id"], rj["id"])

    # Refs whose title GROBID failed to extract: compare raw strings.
    untitled = [r for r in active if weight(norm_title(r.get("title"))) < 12 and r.get("raw")]
    if untitled:
        others = [r for r in active if r.get("raw")]
        for u in untitled:
            nu = norm_title(u["raw"])
            for o in others:
                if o["id"] == u["id"] or o["paper_id"] == u["paper_id"]:
                    continue
                if not _years_ok(u.get("year"), o.get("year")):
                    continue
                if fuzz.token_set_ratio(nu, norm_title(o["raw"])) >= RAW_THRESHOLD and \
                        fuzz.token_sort_ratio(nu, norm_title(o["raw"])) >= 70:
                    uf.union(u["id"], o["id"])

    for a, b in merges:
        uf.union(a, b)
    return {r["id"]: uf.find(r["id"]) for r in refs}
