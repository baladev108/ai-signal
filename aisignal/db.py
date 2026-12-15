"""Independent SQLite store for the public edition (data/public.db)."""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone

from aisignal.config import db_path

SCHEMA = """
CREATE TABLE IF NOT EXISTS sources(
  id INTEGER PRIMARY KEY, name TEXT, url TEXT, type TEXT, lang TEXT, ingest TEXT, feed_url TEXT,
  lanes TEXT, official INTEGER, translated INTEGER, quality INTEGER, status TEXT, enabled INTEGER DEFAULT 1,
  last_ok_at TEXT, last_error TEXT
);
CREATE TABLE IF NOT EXISTS items(
  id INTEGER PRIMARY KEY AUTOINCREMENT, source_id INTEGER, guid TEXT, url TEXT UNIQUE, title TEXT, author TEXT,
  published_at TEXT, fetched_at TEXT, lang TEXT, text TEXT, snippet TEXT, platform TEXT, engagement_json TEXT,
  origin TEXT, UNIQUE(source_id, guid)
);
CREATE INDEX IF NOT EXISTS items_pub ON items(published_at);
CREATE TABLE IF NOT EXISTS item_lanes(
  item_id INTEGER, lane TEXT, topic TEXT, score REAL, PRIMARY KEY(item_id, lane)
);
CREATE TABLE IF NOT EXISTS en_cards(
  item_id INTEGER PRIMARY KEY, title_en TEXT, summary_en TEXT, takeaway_en TEXT, practical INTEGER,
  model TEXT, cost_usd REAL, created_at TEXT
);
CREATE TABLE IF NOT EXISTS page_seen(
  source_id INTEGER, guid TEXT, first_seen TEXT, PRIMARY KEY(source_id, guid)
);
CREATE TABLE IF NOT EXISTS runs(
  id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT, started_at TEXT, finished_at TEXT,
  items_new INTEGER DEFAULT 0, cards INTEGER DEFAULT 0, cost_usd REAL DEFAULT 0, note TEXT
);
"""


def utcnow() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def connect(path=None) -> sqlite3.Connection:
    p = path or db_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(p)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.executescript(SCHEMA)
    return conn


@contextmanager
def session(path=None):
    conn = connect(path)
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def sync_sources(conn: sqlite3.Connection, rows: list[dict]) -> None:
    for r in rows:
        conn.execute(
            """INSERT INTO sources(id,name,url,type,lang,ingest,feed_url,lanes,official,translated,quality,status)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(id) DO UPDATE SET name=excluded.name,url=excluded.url,type=excluded.type,lang=excluded.lang,
               ingest=excluded.ingest,feed_url=excluded.feed_url,lanes=excluded.lanes,official=excluded.official,
               translated=excluded.translated,quality=excluded.quality,status=excluded.status""",
            (int(r["id"]), r["name"], r["url"], r["type"], r["lang"], r["ingest"], r["feed_url"], r["lanes"],
             int(r["official"]), int(r["translated"]), int(r["quality"] or 3), r["status"]),
        )
    ids = {int(r["id"]) for r in rows}
    for (sid,) in conn.execute("SELECT id FROM sources").fetchall():
        if sid not in ids:
            conn.execute("UPDATE sources SET enabled=0 WHERE id=?", (sid,))


def start_run(conn, kind: str) -> int:
    cur = conn.execute("INSERT INTO runs(kind, started_at) VALUES(?,?)", (kind, utcnow()))
    conn.commit()
    return cur.lastrowid


def finish_run(conn, run_id: int, **fields) -> None:
    fields["finished_at"] = utcnow()
    sets = ",".join(f"{k}=?" for k in fields)
    conn.execute(f"UPDATE runs SET {sets} WHERE id=?", (*fields.values(), run_id))
    conn.commit()
