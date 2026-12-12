"""Source registry: build the English-first sources.csv from a legacy registry and verify it over HTTP.

    python -m aisignal.registry build --legacy path/to/old_sources.csv
    python -m aisignal.registry verify
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import csv
import re
from datetime import datetime, timezone

import httpx

from aisignal.config import path_of

FIELDS = ["id", "name", "url", "type", "lang", "tags", "ingest", "feed_url", "lanes", "official",
          "translated", "quality", "status", "verified_at", "note"]

# Top ZH/JA sources kept (marked translated); other non-English sources are out of scope for v1.
KEEP_ASIAN = {164, 165, 169, 189, 190, 197}
DROP_IDS = {198}  # meta-source (discovery job, not a publication)
RENAME = {105: "AI Ranch (YouTube)"}

OFFICIAL_TYPES = {"official blog", "official changelog", "GitHub releases", "API"}
GTM_RX = re.compile(
    r"(clay|instantly|smartlead|apollo|lemlist|sales|outbound|cold|outreach|gtm|retell|vapi|bland|elevenlabs|hubspot|"
    r"close|woodpecker|reply\.io|saleshandy|mailshake|lusha|cognism|hunter|common room|zapier|twilio|growth|monday|"
    r"zoho|crm|leadgen|gohighlevel|emailmarketing|linkedin|revops|heyreach|attio|pipedrive|amplemarket|relevance|"
    r"salesloft|snov|telnyx|dealfront|jasonlk|nickabraham|raulkaevand|florintatulea|kareemamin|saastr|president|sdr|"
    r"voice agent|seekout|workable|recruit|whitespark|local search|maps|search central|b2b)", re.I)
BUILDERS_RX = re.compile(
    r"(cursor|claude|codex|gemini-cli|antigravity|model ?context|mcp|opencode|ollama|browser-use|agents|github|cloudflare|"
    r"netlify|n8n|firecrawl|lovable|simon|latent|hugging|localllama|coding|vibecod|ai_agents|webscraping|show hn|"
    r"indydevdan|cole medin|fireship|witteveen|qiita|zenn|smol|bcherny|alexalbert|karpathy|developer|apify|exa |groq|"
    r"replicate|fal\.ai|openrouter|langgraph|langchain|crewai|pydantic|cline|roo|aider|windsurf|continue|vercel|v0|"
    r"bolt|supabase|hamel|huyen|swyx|eugene|lilian|pragmatic|addy|goose|adk|xai-sdk|skills|make\.com|automation|linux\.do)", re.I)
COMMUNITY_TYPES = {"subreddit", "HN", "forum", "X account", "YouTube", "podcast", "newsletter", "blog", "aggregator", "Telegram"}


def ingest_of(method: str, type_: str, feed: str) -> str:
    m = method.lower()
    if type_ == "X account" or "x_search" in m:
        return "x"
    if m.startswith("inbox"):
        return "external"
    if "json api" in m:
        return "api"
    if feed and ("rss" in m or "atom" in m or "github" in m or "youtube" in m):
        return "feed"
    return "page"


def lanes_for(row: dict) -> list[str]:
    hay = f"{row['name']} {row['url']} {row.get('tags', '')}"
    lanes = []
    official = row["type"] in OFFICIAL_TYPES
    if official:
        lanes.append("radar")
    if BUILDERS_RX.search(hay):
        lanes.append("builders")
    if GTM_RX.search(hay):
        lanes.append("gtm")
    if row["type"] in COMMUNITY_TYPES:
        lanes.append("community")
    if not lanes:
        lanes.append("radar")
    return lanes


def build(legacy: str) -> list[dict]:
    out = []
    with open(legacy, encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            sid = int(r["id"])
            lang = r["language"]
            if sid in DROP_IDS:
                continue
            if lang != "en" and sid not in KEEP_ASIAN:
                continue
            row = {
                "id": sid, "name": RENAME.get(sid, r["name"]), "url": r["url"], "type": r["type"], "lang": lang,
                "tags": r["topic_tags"], "feed_url": r["feed_or_api_url"].strip(),
                "quality": r["signal_quality_1_5"] or "3",
            }
            row["ingest"] = ingest_of(r["ingest_method"], r["type"], row["feed_url"])
            row["official"] = "1" if r["type"] in OFFICIAL_TYPES else "0"
            row["translated"] = "1" if lang in {"zh", "ja"} else "0"
            row["lanes"] = ",".join(lanes_for(row))
            row["status"], row["verified_at"], row["note"] = "", "", ""
            out.append(row)
    return out


def read() -> list[dict]:
    with open(path_of("sources"), encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def write(rows: list[dict]) -> None:
    rows = sorted(rows, key=lambda r: int(r["id"]))
    with open(path_of("sources"), "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=FIELDS, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


UA = {"User-Agent": "Mozilla/5.0 (compatible; AISignalBot/1.0; +https://ai-signal-feed.pages.dev/methodology/)"}


def check(row: dict) -> tuple[str, str]:
    """Return (status, note). Feeds must answer 200 with XML/JSON; pages must answer 200."""
    if row["ingest"] in {"x", "external"}:
        return "external", "collected by an external collector (X / Reddit / forum archive)"
    url = row["feed_url"] or row["url"]
    try:
        with httpx.Client(timeout=20, follow_redirects=True, headers=UA) as c:
            resp = c.get(url)
    except Exception as exc:  # network errors are data, not crashes
        return "error", type(exc).__name__
    body = resp.text[:3000].lower()
    if resp.status_code != 200:
        return f"http_{resp.status_code}", ""
    if row["ingest"] == "feed" and not ("<rss" in body or "<feed" in body or "<rdf" in body or "<?xml" in body):
        return "not_feed", "200 but body is not RSS/Atom"
    return "ok", ""


def verify(rows: list[dict]) -> list[dict]:
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    with cf.ThreadPoolExecutor(max_workers=16) as ex:
        results = list(ex.map(check, rows))
    for row, (status, note) in zip(rows, results):
        row["status"], row["note"], row["verified_at"] = status, note, now
    return rows


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["build", "verify"])
    ap.add_argument("--legacy")
    args = ap.parse_args()
    if args.cmd == "build":
        rows = build(args.legacy)
        extra = [r for r in read() if int(r["id"]) >= 1000] if path_of("sources").exists() else []
        write(rows + extra)
        print(f"built {len(rows)} legacy + {len(extra)} new sources")
    else:
        rows = verify(read())
        write(rows)
        from collections import Counter
        print(Counter(r["status"] for r in rows))


if __name__ == "__main__":
    main()
