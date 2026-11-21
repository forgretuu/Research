"""SQLite storage. One shared connection guarded by a lock (the app is single-user)."""
from __future__ import annotations

import sqlite3
import threading
from pathlib import Path

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
PDF_DIR = DATA_DIR / "pdfs"
DB_PATH = DATA_DIR / "citelens.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS papers (
  id INTEGER PRIMARY KEY,
  title TEXT,
  source TEXT,              -- original file name or URL
  pdf_path TEXT,
  status TEXT NOT NULL,     -- queued | fetching | parsing | done | error
  error TEXT,
  created_at TEXT DEFAULT (datetime('now','localtime'))
);
CREATE TABLE IF NOT EXISTS refs (
  id INTEGER PRIMARY KEY,
  paper_id INTEGER NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
  local_id TEXT,            -- GROBID xml:id, e.g. b12
  title TEXT,
  authors TEXT,
  year INTEGER,
  doi TEXT,
  arxiv TEXT,
  venue TEXT,
  raw TEXT
);
CREATE TABLE IF NOT EXISTS cites (
  id INTEGER PRIMARY KEY,
  paper_id INTEGER NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
  ref_id INTEGER NOT NULL REFERENCES refs(id) ON DELETE CASCADE,
  sentence TEXT,
  mark_start INTEGER,
  mark_end INTEGER,
  marker TEXT,
  locator TEXT,
  section TEXT,
  page INTEGER,
  purpose TEXT,
  purpose_reason TEXT
);
CREATE TABLE IF NOT EXISTS merges (a_ref INTEGER, b_ref INTEGER, PRIMARY KEY (a_ref, b_ref));
CREATE TABLE IF NOT EXISTS splits (ref_id INTEGER PRIMARY KEY);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT);
CREATE INDEX IF NOT EXISTS idx_refs_paper ON refs(paper_id);
CREATE INDEX IF NOT EXISTS idx_cites_ref ON cites(ref_id);
"""

DEFAULT_SETTINGS = {
    "ollama_model": "gemma3:12b",
    "classify_enabled": "1",
}


class DB:
    def __init__(self, path: Path = DB_PATH):
        path.parent.mkdir(parents=True, exist_ok=True)
        PDF_DIR.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys=ON")
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.executescript(SCHEMA)
        self.lock = threading.RLock()
        for k, v in DEFAULT_SETTINGS.items():
            self.conn.execute("INSERT OR IGNORE INTO settings VALUES (?,?)", (k, v))
        # Anything interrupted mid-run gets re-queued on startup.
        self.conn.execute(
            "UPDATE papers SET status='queued' WHERE status IN ('fetching','parsing')"
        )
        self.conn.commit()

    def q(self, sql: str, args=()) -> list[dict]:
        with self.lock:
            return [dict(r) for r in self.conn.execute(sql, args).fetchall()]

    def one(self, sql: str, args=()) -> dict | None:
        rows = self.q(sql, args)
        return rows[0] if rows else None

    def x(self, sql: str, args=()) -> int:
        with self.lock:
            cur = self.conn.execute(sql, args)
            self.conn.commit()
            return cur.lastrowid

    def setting(self, key: str) -> str:
        row = self.one("SELECT value FROM settings WHERE key=?", (key,))
        return row["value"] if row else DEFAULT_SETTINGS.get(key, "")

    def set_setting(self, key: str, value: str) -> None:
        self.x("INSERT OR REPLACE INTO settings VALUES (?,?)", (key, value))

    def save_parse(self, paper_id: int, title: str | None, refs: list, cites: list) -> None:
        """Replace a paper's refs/cites with a fresh parse result (tei.ParseResult parts)."""
        with self.lock:
            c = self.conn
            c.execute("DELETE FROM cites WHERE paper_id=?", (paper_id,))
            c.execute("DELETE FROM refs WHERE paper_id=?", (paper_id,))
            idmap: dict[str, int] = {}
            for r in refs:
                cur = c.execute(
                    "INSERT INTO refs (paper_id,local_id,title,authors,year,doi,arxiv,venue,raw)"
                    " VALUES (?,?,?,?,?,?,?,?,?)",
                    (paper_id, r.local_id, r.title, r.authors, r.year, r.doi, r.arxiv, r.venue, r.raw),
                )
                idmap[r.local_id] = cur.lastrowid
            for ct in cites:
                rid = idmap.get(ct.target)
                if rid is None:
                    continue
                c.execute(
                    "INSERT INTO cites (paper_id,ref_id,sentence,mark_start,mark_end,marker,locator,section,page)"
                    " VALUES (?,?,?,?,?,?,?,?,?)",
                    (paper_id, rid, ct.sentence, ct.mark_start, ct.mark_end, ct.marker,
                     ct.locator, ct.section, ct.page),
                )
            if title:
                c.execute("UPDATE papers SET title=? WHERE id=?", (title, paper_id))
            c.execute("UPDATE papers SET status='done', error=NULL WHERE id=?", (paper_id,))
            c.commit()
