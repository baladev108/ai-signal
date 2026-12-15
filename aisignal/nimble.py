"""Nimble Extract client + page parser (cheapest settings only).

One call = one request to POST /v2/extract with driver "vx6" (plain HTTP, no JS rendering), markdown output.
That is the base tier: $1.00 per 1K URLs (free plan: 5,000 API calls/month). No search, agent, render, or max driver.
The API key is read from the NIMBLE_API_KEY environment variable only and is never logged.
"""
from __future__ import annotations

import hashlib
import os
import re
import sqlite3
from datetime import datetime, timezone
from urllib.parse import urlparse

import httpx

from aisignal.db import utcnow

API = "https://api.nimbleway.com/v2/extract"
MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}
DATE_RX = re.compile(
    r"\b(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*\.?\s+(\d{1,2})(?:st|nd|rd|th)?(?:,?\s+(20\d\d))?\b"
    r"|\b(\d{1,2})\s+(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?,?\s+(20\d\d)\b"
    r"|\b(20\d\d)-(\d\d)-(\d\d)\b")
IMG_RX = re.compile(r"!\[[^\]]*\]\([^)]*\)")
LINK_RX = re.compile(r"\[([^\]]+)\]\((https?://[^)\s]+)\)")
HEAD_RX = re.compile(r"^(#{2,4})\s+(.*)$")
SKIP_TITLES = {"resources", "availability", "rollout pace", "getting started", "summary", "overview", "who's impacted",
               "who’s impacted", "why it matters", "additional details", "products", "solutions", "company", "release notes",
               "read more", "learn more", "view all", "see all", "subscribe", "sign up", "log in", "contact us"}


class Budget:
    """Hard cap on Nimble calls per run; also tracks the remaining monthly allowance the API reports."""

    def __init__(self, max_calls: int):
        self.max_calls, self.used, self.remaining = max_calls, 0, None

    def take(self) -> bool:
        if self.used >= self.max_calls:
            return False
        self.used += 1
        return True


def available() -> bool:
    return bool(os.environ.get("NIMBLE_API_KEY"))


def extract_markdown(client: httpx.Client, url: str, budget: Budget) -> tuple[str | None, str | None]:
    """Return (markdown, error). Cheapest call: vx6 driver, markdown only, no render."""
    if not budget.take():
        return None, "call_cap"
    try:
        r = client.post(API, headers={"Authorization": "Bearer " + os.environ["NIMBLE_API_KEY"]},
                        json={"url": url, "formats": ["markdown"], "driver": "vx6"})
    except Exception as exc:  # network error; message intentionally generic
        return None, type(exc).__name__
    rem = r.headers.get("ratelimit-remaining")
    if rem and rem.isdigit():
        budget.remaining = int(rem)
    if r.status_code != 200:
        return None, f"nimble_http_{r.status_code}"
    try:
        j = r.json()
    except ValueError:
        return None, "nimble_bad_json"
    if j.get("status") != "success" or (j.get("status_code") or 200) != 200:
        return None, f"target_http_{j.get('status_code')}"
    md = (j.get("data") or {}).get("markdown") or ""
    return (md, None) if md else (None, "empty")


def _clean(s: str) -> str:
    s = LINK_RX.sub(lambda m: m.group(1), IMG_RX.sub("", s))
    return re.sub(r"\s+", " ", re.sub(r"[*_`]", "", s)).strip()


def parse_date(text: str, today: datetime | None = None) -> str | None:
    today = today or datetime.now(timezone.utc)
    m = DATE_RX.search(text or "")
    if not m:
        return None
    try:
        if m.group(1):
            mon, day, yr = MONTHS[m.group(1)[:3].lower()], int(m.group(2)), int(m.group(3) or today.year)
            if not m.group(3) and datetime(yr, mon, day, tzinfo=timezone.utc) > today:
                yr -= 1
        elif m.group(5):
            mon, day, yr = MONTHS[m.group(5)[:3].lower()], int(m.group(4)), int(m.group(6))
        else:
            yr, mon, day = int(m.group(7)), int(m.group(8)), int(m.group(9))
        d = datetime(yr, mon, day, 12, tzinfo=timezone.utc)
    except (ValueError, KeyError):
        return None
    return d.isoformat() if d <= today else None


JUNK_PREFIX = ("more from", "learning", "follow ", "learn about", "join the", "get started", "subscribe", "migration checklist",
               "copy link", "sign up", "share this", "related ")
MONTH_YEAR_RX = re.compile(r"^(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?,?\s+(20\d\d)$", re.I)


def _junk(title: str) -> bool:
    t = title.lower().strip()
    return t in SKIP_TITLES or t.startswith(JUNK_PREFIX) or "copy link" in t or bool(MONTH_YEAR_RX.match(title.strip()))


def _slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")[:80]


def _is_changelog(src: dict) -> bool:
    blob = (src["type"] + " " + src["url"]).lower()
    return any(k in blob for k in ("changelog", "release-notes", "release notes", "whats-new", "what's new", "change-log"))


def parse_changelog(md: str, page_url: str, today: datetime | None = None) -> list[dict]:
    """Heading-based entries; date comes from the heading or the nearest preceding date line."""
    lines = IMG_RX.sub("", md).splitlines()
    out, cur_date, i = [], None, 0
    while i < len(lines):
        ln = lines[i].strip()
        h = HEAD_RX.match(ln)
        if not h:
            if ln and len(ln) < 40 and (d := parse_date(ln, today)):
                cur_date = d
            i += 1
            continue
        title = _clean(h.group(2)).replace("Copy link to clipboard", "").strip()
        lk = LINK_RX.search(h.group(2))
        d = parse_date(title, today)
        if h.group(1) == "##" and d is None:   # month / section header: not an entry
            i += 1
            continue
        if len(title) < 6 or _junk(title) or h.group(1) == "##":
            if d:
                cur_date = d
            i += 1
            continue
        date_only = bool(d) and len(title) < 32
        if date_only:
            cur_date = d
        body, j = [], i + 1
        while j < len(lines) and not HEAD_RX.match(lines[j].strip()) and len(" ".join(body)) < 700:
            t = lines[j].strip()
            if t and not (len(t) < 40 and parse_date(t, today)):
                body.append(_clean(t))
            j += 1
        if date_only:   # "December 14, 2026" heading: the real titles are sub-headings; else use the first body line
            nh = HEAD_RX.match(lines[j].strip()) if j < len(lines) else None
            if not body or (nh and len(nh.group(1)) > len(h.group(1))):
                i = j
                continue
            title = body[0].lstrip("-• ")[:140]
        url = lk.group(2) if lk else page_url
        if "#" not in url and url == page_url:
            url = page_url.split("#")[0] + "#" + _slug(title)
        out.append({"title": title[:300], "url": url, "published_at": d or cur_date, "text": " ".join(body)[:2000]})
        i = j
        if len(out) >= 25:
            break
    return out


def parse_blog(md: str, page_url: str, today: datetime | None = None) -> list[dict]:
    """Link-based entries: same-site article links with a headline-like anchor text (best candidate per URL)."""
    host = urlparse(page_url).netloc.removeprefix("www.")
    base_path = urlparse(page_url).path.rstrip("/")
    best: dict[str, dict] = {}
    for m in re.finditer(r"\[((?:[^\]]|\n){15,600})\]\((https?://[^)\s]+)\)", IMG_RX.sub("", md)):
        url = m.group(2).split("#")[0]
        u = urlparse(url)
        if u.netloc.removeprefix("www.") != host or url.rstrip("/") == page_url.rstrip("/"):
            continue
        path = u.path.rstrip("/")
        if path.count("/") < 2 or (base_path and not path.startswith(base_path) and path.count("/") < 3):
            continue
        parts = [re.sub(r"^#+\s*", "", p.strip()) for p in m.group(1).split("\n") if p.strip()]
        cand = [p for p in parts if len(p) >= 15 and not p.lower().startswith(("by ", "read "))
                and not (len(p) < 30 and parse_date(p))]
        heads = [re.sub(r"^#+\s*", "", p.strip()) for p in m.group(1).split("\n") if p.strip().startswith("#")]
        title = _clean(heads[0] if heads else max(cand, key=len)) if (heads or cand) else ""
        if len(title) < 15 or _junk(title):
            continue
        d = parse_date(m.group(1), today)
        old = best.get(url)
        if old is None or (d and not old["published_at"]) or (d == old["published_at"] and len(title) > len(old["title"])):
            best[url] = {"title": title[:300], "url": url, "published_at": d or (old or {}).get("published_at"), "text": ""}
    return list(best.values())[:25]


def parse_page(src: dict, md: str, today: datetime | None = None) -> list[dict]:
    return parse_changelog(md, src["url"], today) if _is_changelog(src) else parse_blog(md, src["url"], today)


def fetch_pages(conn: sqlite3.Connection, days: int, max_calls: int = 60, only_ids: set[int] | None = None) -> dict:
    """Fetch ingest='page' sources through Nimble (one cheapest call each) and store new items.

    Undated entries from a source's first fetch are only recorded as a baseline (page_seen) so the feed
    isn't flooded with old posts stamped 'today'; later undated entries appear with the first-seen time.
    """
    from aisignal.ingest import clean_text, platform_for
    stats = {"sources": 0, "ok": 0, "failed": 0, "new": 0, "calls": 0, "remaining": None}
    if not available():
        stats["note"] = "NIMBLE_API_KEY not set"
        return stats
    srcs = [dict(r) for r in conn.execute(
        "SELECT * FROM sources WHERE enabled=1 AND ingest='page' AND status IN ('ok') ORDER BY id")]
    if only_ids:
        srcs = [s for s in srcs if s["id"] in only_ids]
    stats["sources"] = len(srcs)
    budget, now = Budget(max_calls), utcnow()
    today = datetime.now(timezone.utc)
    since = today.timestamp() - days * 86400
    with httpx.Client(timeout=60) as client:
        for src in srcs:
            md, err = extract_markdown(client, src["url"], budget)
            if err:
                stats["failed"] += 1
                conn.execute("UPDATE sources SET last_error=? WHERE id=?", ("nimble:" + err, src["id"]))
                if err == "call_cap":
                    break
                continue
            stats["ok"] += 1
            baseline = conn.execute("SELECT 1 FROM page_seen WHERE source_id=? LIMIT 1", (src["id"],)).fetchone() is None
            conn.execute("UPDATE sources SET last_ok_at=?, last_error=NULL WHERE id=?", (now, src["id"]))
            for e in parse_page(src, md, today):
                guid = hashlib.sha1((src["url"] + "|" + e["url"] + "|" + e["title"]).encode()).hexdigest()
                seen = conn.execute("SELECT 1 FROM page_seen WHERE source_id=? AND guid=?", (src["id"], guid)).fetchone()
                conn.execute("INSERT OR IGNORE INTO page_seen(source_id,guid,first_seen) VALUES(?,?,?)", (src["id"], guid, now))
                pub = e["published_at"]
                if pub is None:
                    if baseline or seen:
                        continue
                    pub = now
                if datetime.fromisoformat(pub).timestamp() < since:
                    continue
                cur = conn.execute(
                    """INSERT OR IGNORE INTO items(source_id,guid,url,title,author,published_at,fetched_at,lang,text,
                       snippet,platform,engagement_json,origin) VALUES(?,?,?,?,?,?,?,?,?,?,?,NULL,'nimble')""",
                    (src["id"], guid, e["url"], clean_text(e["title"], 300), "", pub, now, src["lang"],
                     clean_text(e["text"]), clean_text(e["text"], 600), platform_for(src)))
                stats["new"] += cur.rowcount
    stats["calls"], stats["remaining"] = budget.used, budget.remaining
    conn.commit()
    return stats
