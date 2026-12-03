"""citelens: find references shared across papers, and how each paper cites them."""
from __future__ import annotations

import csv
import io
import re
import threading
import time
import traceback
from collections import defaultdict
from pathlib import Path

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import classify, grobid, ingest, labels, match, plaintext, tei
from .db import DB, PDF_DIR

STATIC = Path(__file__).parent / "static"
db = DB()
app = FastAPI(title="共通参考文献ファインダー")
wake = threading.Event()
cwake = threading.Event()


# ---------------------------------------------------------------- workers
def parse_worker():
    while True:
        p = db.one("SELECT * FROM papers WHERE status='queued' ORDER BY id LIMIT 1")
        if not p:
            wake.wait(5)
            wake.clear()
            continue
        pid = p["id"]
        try:
            pdf = Path(p["pdf_path"]) if p["pdf_path"] else None
            if pdf is None or not pdf.exists():
                db.x("UPDATE papers SET status='fetching' WHERE id=?", (pid,))
                pdf = PDF_DIR / f"{pid}.pdf"
                ingest.fetch_pdf(p["source"], pdf)
                db.x("UPDATE papers SET pdf_path=? WHERE id=?", (str(pdf), pid))
            db.x("UPDATE papers SET status='parsing' WHERE id=?", (pid,))
            plaintext.check_text(pdf)
            grobid.wait_ready()
            res = None
            if plaintext.is_japanese(pdf):
                # GROBID's fulltext model is slow and weak on Japanese theses: read the text
                # ourselves and only let GROBID parse the reference entries (seconds).
                res = plaintext.parse(pdf)
            if res is None or not res.refs:
                xml = grobid.fulltext(pdf)
                res = plaintext.apply(pdf, labels.apply(pdf, xml, tei.parse_tei(xml)))
            if not res.refs:
                raise RuntimeError("参考文献の一覧が見つかりませんでした（参考文献のない文書か、その部分が画像になっている可能性）")
            db.save_parse(pid, res.title, res.refs, res.cites)
            cwake.set()
        except Exception as e:  # noqa: BLE001 - surface any failure in the UI
            traceback.print_exc()
            if db.one("SELECT id FROM papers WHERE id=?", (pid,)):
                db.x("UPDATE papers SET status='error', error=? WHERE id=?", (str(e)[:500], pid))


def classify_worker():
    while True:
        if db.setting("classify_enabled") != "1":
            cwake.wait(10)
            cwake.clear()
            continue
        # Only classify citations of references that are shared by 2+ papers: that is what
        # the UI shows, and it keeps local-LLM time reasonable.
        shared = shared_ref_ids()
        row = None
        if shared:
            marks = ",".join("?" * len(shared))
            row = db.one(
                f"SELECT id,sentence,mark_start,mark_end FROM cites WHERE purpose IS NULL"
                f" AND ref_id IN ({marks}) ORDER BY id LIMIT 1", tuple(shared))
        if not row:
            cwake.wait(10)
            cwake.clear()
            continue
        model = db.setting("ollama_model")
        try:
            label, reason = classify.classify(row["sentence"], row["mark_start"], row["mark_end"], model)
            db.x("UPDATE cites SET purpose=?, purpose_reason=? WHERE id=?", (label, reason, row["id"]))
        except Exception as e:  # noqa: BLE001 - ollama down / model missing: back off
            print("classify failed:", e)
            cwake.wait(30)
            cwake.clear()


_cluster_cache: dict = {"key": None, "val": None}


def clusters() -> dict[int, int]:
    key = (db.one("SELECT count(*) n, max(id) m FROM refs")["m"],
           db.one("SELECT count(*) n FROM refs")["n"],
           tuple(map(tuple, (r.values() for r in db.q("SELECT * FROM merges")))),
           tuple(r["ref_id"] for r in db.q("SELECT * FROM splits")))
    if _cluster_cache["key"] != key:
        refs = db.q("SELECT r.id,r.paper_id,r.title,r.year,r.doi,r.arxiv,r.raw FROM refs r"
                    " JOIN papers p ON p.id=r.paper_id WHERE p.status='done'")
        _cluster_cache["val"] = match.cluster(
            refs, [(m["a_ref"], m["b_ref"]) for m in db.q("SELECT * FROM merges")],
            [s["ref_id"] for s in db.q("SELECT * FROM splits")])
        _cluster_cache["key"] = key
    return _cluster_cache["val"]


def shared_ref_ids(min_papers: int = 2) -> list[int]:
    cl = clusters()
    if not cl:
        return []
    paper_of = {r["id"]: r["paper_id"] for r in db.q("SELECT id,paper_id FROM refs")}
    groups: dict[int, set] = defaultdict(set)
    for rid, root in cl.items():
        groups[root].add(paper_of.get(rid))
    return [rid for rid, root in cl.items() if len(groups[root]) >= min_papers]


@app.on_event("startup")
def _start():
    # papers interrupted by a previous shutdown go back to the queue
    db.x("UPDATE papers SET status='queued' WHERE status IN ('parsing','fetching')")
    threading.Thread(target=parse_worker, daemon=True).start()
    threading.Thread(target=classify_worker, daemon=True).start()


# ---------------------------------------------------------------- API
@app.get("/api/status")
def status():
    return {
        "grobid": grobid.alive(),
        "ollama_models": classify.models(),
        "ollama_model": db.setting("ollama_model"),
        "classify_enabled": db.setting("classify_enabled") == "1",
        "pending_classify": db.one("SELECT count(*) n FROM cites WHERE purpose IS NULL")["n"],
    }


class Settings(BaseModel):
    ollama_model: str | None = None
    classify_enabled: bool | None = None


@app.post("/api/settings")
def set_settings(s: Settings):
    if s.ollama_model is not None:
        db.set_setting("ollama_model", s.ollama_model)
    if s.classify_enabled is not None:
        db.set_setting("classify_enabled", "1" if s.classify_enabled else "0")
    cwake.set()
    return status()


@app.get("/api/papers")
def papers():
    return db.q("""SELECT p.id,p.title,p.source,p.status,p.error,p.created_at,
                   (SELECT count(*) FROM refs r WHERE r.paper_id=p.id) n_refs,
                   (SELECT count(*) FROM cites c WHERE c.paper_id=p.id) n_cites
                   FROM papers p ORDER BY p.id""")


@app.post("/api/papers/upload")
async def upload(files: list[UploadFile] = File(...)):
    ids = []
    for f in files:
        data = await f.read()
        if data[:5] != b"%PDF-":
            raise HTTPException(400, f"{f.filename} はPDFではありません")
        pid = db.x("INSERT INTO papers (source,status) VALUES (?, 'queued')", (f.filename,))
        path = PDF_DIR / f"{pid}.pdf"
        path.write_bytes(data)
        db.x("UPDATE papers SET pdf_path=?, title=? WHERE id=?", (str(path), Path(f.filename).stem, pid))
        ids.append(pid)
    wake.set()
    return {"ids": ids}


class UrlIn(BaseModel):
    urls: str


@app.post("/api/papers/url")
def add_urls(body: UrlIn):
    ids = []
    for u in re.split(r"\s+", body.urls.strip()):
        if u:
            ids.append(db.x("INSERT INTO papers (source,status) VALUES (?, 'queued')", (u,)))
    wake.set()
    return {"ids": ids}


@app.post("/api/papers/{pid}/retry")
def retry(pid: int):
    db.x("UPDATE papers SET status='queued', error=NULL WHERE id=?", (pid,))
    wake.set()
    return {"ok": True}


@app.delete("/api/papers/{pid}")
def delete(pid: int):
    p = db.one("SELECT pdf_path FROM papers WHERE id=?", (pid,))
    if not p:
        raise HTTPException(404)
    db.x("DELETE FROM papers WHERE id=?", (pid,))
    if p["pdf_path"]:
        Path(p["pdf_path"]).unlink(missing_ok=True)
    return {"ok": True}


@app.get("/api/papers/{pid}/pdf")
def pdf(pid: int):
    p = db.one("SELECT pdf_path FROM papers WHERE id=?", (pid,))
    if not p or not p["pdf_path"] or not Path(p["pdf_path"]).exists():
        raise HTTPException(404)
    return FileResponse(p["pdf_path"], media_type="application/pdf")


def build_shared(min_papers: int = 2) -> list[dict]:
    cl = clusters()
    refs = {r["id"]: r for r in db.q("SELECT * FROM refs")}
    titles = {p["id"]: p["title"] or p["source"] for p in db.q("SELECT id,title,source FROM papers")}
    cites_by_ref: dict[int, list] = defaultdict(list)
    for c in db.q("SELECT * FROM cites ORDER BY paper_id, id"):
        cites_by_ref[c["ref_id"]].append(c)
    groups: dict[int, list] = defaultdict(list)
    for rid, root in cl.items():
        if rid in refs:
            groups[root].append(refs[rid])
    out = []
    for root, members in groups.items():
        paper_ids = sorted({m["paper_id"] for m in members})
        if len(paper_ids) < min_papers:
            continue
        best = max(members, key=lambda m: (bool(m["title"]), bool(m["doi"]), len(m["authors"] or "")))
        per_paper = []
        for pid in paper_ids:
            entries = []
            for m in members:
                if m["paper_id"] != pid:
                    continue
                for c in cites_by_ref.get(m["id"], []):
                    entries.append({k: c[k] for k in ("id", "sentence", "mark_start", "mark_end", "marker",
                                                      "locator", "section", "page", "purpose", "purpose_reason")})
            per_paper.append({
                "paper_id": pid, "paper_title": titles.get(pid),
                "ref_ids": [m["id"] for m in members if m["paper_id"] == pid],
                "raw": next((m["raw"] for m in members if m["paper_id"] == pid and m["raw"]), None),
                "cites": entries,
            })
        out.append({
            "key": root, "title": best["title"] or best["raw"], "authors": best["authors"],
            "year": best["year"], "doi": best["doi"], "arxiv": best["arxiv"], "venue": best["venue"],
            "n_papers": len(paper_ids), "n_cites": sum(len(p["cites"]) for p in per_paper),
            "locators": sorted({c["locator"] for p in per_paper for c in p["cites"] if c["locator"]}),
            "papers": per_paper,
        })
    out.sort(key=lambda g: (-g["n_papers"], -g["n_cites"], (g["title"] or "").lower()))
    return out


@app.get("/api/shared")
def shared(min_papers: int = 2):
    return {"n_done": db.one("SELECT count(*) n FROM papers WHERE status='done'")["n"],
            "groups": build_shared(max(1, min_papers))}


@app.get("/api/refs/search")
def search_refs(q: str):
    like = f"%{q}%"
    return db.q("""SELECT r.id, r.paper_id, r.title, r.authors, r.year, p.title paper_title FROM refs r
                   JOIN papers p ON p.id=r.paper_id WHERE r.title LIKE ? OR r.raw LIKE ? LIMIT 30""", (like, like))


class MergeIn(BaseModel):
    a: int
    b: int


@app.post("/api/merge")
def merge(m: MergeIn):
    db.x("DELETE FROM splits WHERE ref_id IN (?,?)", (m.a, m.b))
    db.x("INSERT OR IGNORE INTO merges VALUES (?,?)", (m.a, m.b))
    cwake.set()
    return {"ok": True}


class SplitIn(BaseModel):
    ref_ids: list[int]


@app.post("/api/split")
def split(s: SplitIn):
    for rid in s.ref_ids:
        db.x("DELETE FROM merges WHERE a_ref=? OR b_ref=?", (rid, rid))
        db.x("INSERT OR IGNORE INTO splits VALUES (?)", (rid,))
    return {"ok": True}


def _rows(min_papers: int):
    for g in build_shared(min_papers):
        for p in g["papers"]:
            for c in p["cites"] or [{}]:
                yield {
                    "共通参考文献": g["title"], "著者": g["authors"], "年": g["year"],
                    "DOI": g["doi"], "引用している論文数": g["n_papers"],
                    "引用元の論文": p["paper_title"], "節": c.get("section"), "ページ": c.get("page"),
                    "参照箇所": c.get("locator"), "引用目的": c.get("purpose"),
                    "目的の理由": c.get("purpose_reason"), "引用文": c.get("sentence"),
                }


@app.get("/api/export.csv")
def export_csv(min_papers: int = 2):
    buf = io.StringIO()
    rows = list(_rows(min_papers))
    w = csv.DictWriter(buf, fieldnames=list(rows[0].keys()) if rows else ["共通参考文献"])
    w.writeheader()
    w.writerows(rows)
    return Response("﻿" + buf.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="shared-refs-{time.strftime("%Y%m%d")}.csv"'})


@app.get("/api/export.md")
def export_md(min_papers: int = 2):
    lines = [f"# 共通参考文献（{min_papers}本以上が引用）", ""]
    for g in build_shared(min_papers):
        meta = ", ".join(str(x) for x in (g["authors"], g["year"], g["doi"] and f"doi:{g['doi']}") if x)
        lines += [f"## {g['title']}  — {g['n_papers']}本が引用", "", f"_{meta}_" if meta else "", ""]
        for p in g["papers"]:
            lines.append(f"### {p['paper_title']}")
            for c in p["cites"]:
                s = c["sentence"]
                s = s[:c["mark_start"]] + "**" + s[c["mark_start"]:c["mark_end"]] + "**" + s[c["mark_end"]:]
                tags = " · ".join(x for x in (c["section"] and f"節: {c['section']}", c["page"] and f"{c['page']}ページ",
                                              c["locator"] and f"📍参照箇所: {c['locator']}", c["purpose"]) if x)
                lines.append(f"- {s}" + (f"  \n  <sub>{tags}</sub>" if tags else ""))
            lines.append("")
    return PlainTextResponse("\n".join(lines), headers={
        "Content-Disposition": f'attachment; filename="shared-refs-{time.strftime("%Y%m%d")}.md"'})


app.mount("/", StaticFiles(directory=STATIC, html=True), name="static")
