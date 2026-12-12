"""Ingest: seed from a legacy SQLite archive (read-only) and fetch RSS/Atom/GitHub-release feeds."""
from __future__ import annotations

import concurrent.futures as cf
import hashlib
import html
import re
import sqlite3
from datetime import datetime, timedelta, timezone

import feedparser
import httpx

from aisignal.db import utcnow
from aisignal.registry import UA

TAG_RX = re.compile(r"<[^>]+>")
WS_RX = re.compile(r"\s+")


def clean_text(raw: str | None, limit: int = 4000) -> str:
    text = html.unescape(TAG_RX.sub(" ", raw or ""))
    return WS_RX.sub(" ", text).strip()[:limit]


def platform_for(src: dict) -> str:
    t = src["type"]
    return {
        "official blog": "official", "official changelog": "official", "API": "official", "GitHub releases": "github",
        "subreddit": "reddit", "HN": "hn", "forum": "forum", "X account": "x", "YouTube": "youtube",
        "podcast": "podcast", "newsletter": "newsletter", "aggregator": "aggregator",
    }.get(t, "blog")


def seed_from_legacy(conn: sqlite3.Connection, legacy_db: str, days: int = 30) -> int:
    """Copy recent items for registry sources from a legacy aifeed.db opened strictly read-only."""
    src = sqlite3.connect(f"file:{legacy_db}?mode=ro", uri=True)
    src.row_factory = sqlite3.Row
    ids = [r[0] for r in conn.execute("SELECT id FROM sources WHERE enabled=1")]
    since = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    marks = ",".join("?" * len(ids))
    rows = src.execute(
        f"""SELECT source_id, guid, canonical_url, title, author, published_at, fetched_at, lang, text, snippet,
                   platform, engagement_json
            FROM items WHERE source_id IN ({marks}) AND published_at >= ? AND canonical_url IS NOT NULL""",
        (*ids, since),
    ).fetchall()
    src.close()
    added = 0
    for r in rows:
        cur = conn.execute(
            """INSERT OR IGNORE INTO items(source_id,guid,url,title,author,published_at,fetched_at,lang,text,snippet,
               platform,engagement_json,origin) VALUES(?,?,?,?,?,?,?,?,?,?,?,?, 'archive')""",
            (r["source_id"], r["guid"] or r["canonical_url"], r["canonical_url"], clean_text(r["title"], 300),
             r["author"], r["published_at"], r["fetched_at"], r["lang"], clean_text(r["text"]),
             clean_text(r["snippet"], 600), r["platform"], r["engagement_json"]),
        )
        added += cur.rowcount
    conn.commit()
    return added


def _iso(entry) -> str | None:
    for key in ("published_parsed", "updated_parsed"):
        t = entry.get(key)
        if t:
            return datetime(*t[:6], tzinfo=timezone.utc).isoformat()
    return None


def _fetch_one(src: dict) -> tuple[dict, list[dict], str | None]:
    try:
        with httpx.Client(timeout=25, follow_redirects=True, headers=UA) as c:
            resp = c.get(src["feed_url"])
        if resp.status_code != 200:
            return src, [], f"http_{resp.status_code}"
        parsed = feedparser.parse(resp.content)
    except Exception as exc:
        return src, [], type(exc).__name__
    out = []
    for e in parsed.entries[:40]:
        link = e.get("link") or ""
        if not link:
            continue
        body = ""
        if e.get("content"):
            body = e["content"][0].get("value", "")
        body = body or e.get("summary", "")
        guid = e.get("id") or link
        out.append({
            "guid": guid, "url": link, "title": clean_text(e.get("title"), 300) or link,
            "author": clean_text(e.get("author"), 120), "published_at": _iso(e), "text": clean_text(body),
            "snippet": clean_text(body, 600),
        })
    return src, out, None


def fetch_feeds(conn: sqlite3.Connection, days: int = 30, only_ids: set[int] | None = None) -> dict:
    srcs = [dict(r) for r in conn.execute("SELECT * FROM sources WHERE enabled=1 AND ingest='feed' AND feed_url<>''")]
    if only_ids:
        srcs = [s for s in srcs if s["id"] in only_ids]
    since = datetime.now(timezone.utc) - timedelta(days=days)
    stats = {"sources": len(srcs), "ok": 0, "failed": 0, "new": 0}
    now = utcnow()
    with cf.ThreadPoolExecutor(max_workers=12) as ex:
        for src, entries, err in ex.map(_fetch_one, srcs):
            if err:
                stats["failed"] += 1
                conn.execute("UPDATE sources SET last_error=? WHERE id=?", (err, src["id"]))
                continue
            stats["ok"] += 1
            conn.execute("UPDATE sources SET last_ok_at=?, last_error=NULL WHERE id=?", (now, src["id"]))
            for e in entries:
                pub = e["published_at"] or now
                if datetime.fromisoformat(pub) < since:
                    continue
                guid = hashlib.sha1(e["guid"].encode()).hexdigest()
                cur = conn.execute(
                    """INSERT OR IGNORE INTO items(source_id,guid,url,title,author,published_at,fetched_at,lang,text,
                       snippet,platform,engagement_json,origin) VALUES(?,?,?,?,?,?,?,?,?,?,?,NULL,'feed')""",
                    (src["id"], guid, e["url"], e["title"], e["author"], pub, now, src["lang"], e["text"],
                     e["snippet"], platform_for(src)),
                )
                stats["new"] += cur.rowcount
    conn.commit()
    return stats
