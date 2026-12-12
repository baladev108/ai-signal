"""Static export: HTML pages, RSS 2.0 feeds and JSON data into site/ (no server, no cookies, no trackers)."""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import sqlite3
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from html import escape
from pathlib import Path
from xml.sax.saxutils import escape as xesc

from aisignal.cards import norm_title
from aisignal.config import ROOT, config, path_of
from aisignal.lanes import BUILD_TOPIC_LABEL, GTM_TOPIC_LABEL, LANE_LABEL, LANE_SHORT, LANES, parse_dt

ASSETS = ROOT / "aisignal" / "assets"
ICONS = ROOT / "aisignal" / "icons"
SW_TEMPLATE = ROOT / "aisignal" / "sw.js.tpl"
LANE_BLURB = {
    "radar": "Official model, API, pricing and tool launches — straight from the labs, changelogs and GitHub releases.",
    "builders": "Coding agents, Cursor, Claude Code, Codex, MCP, agent SDKs, evals and local models — official and community.",
    "gtm": "AI for B2B outbound: lead gen, cold email & deliverability, AI SDRs, voice/calling agents, CRM & pipeline. No accounting.",
    "playbooks": "Practical workflows and tricks from Reddit, HN, X, forums, newsletters and YouTube — no vendor fluff.",
}
TOPIC_LABELS = {"builders": BUILD_TOPIC_LABEL, "gtm": GTM_TOPIC_LABEL}
LANG_NAME = {"zh": "ZH", "ja": "JA"}


def safe_url(url: str | None) -> str:
    url = (url or "").strip()
    return url if re.match(r"^https?://[^\s\"'<>]+$", url) else ""


def clip(text: str | None, n: int) -> str:
    t = re.sub(r"\s+", " ", text or "").strip()
    return t if len(t) <= n else t[: n - 1].rsplit(" ", 1)[0] + "…"


def load_lane(conn: sqlite3.Connection, lane: str, days: int, limit: int) -> list[dict]:
    since = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    rows = conn.execute(
        """SELECT i.id, i.title, i.snippet, i.url, i.published_at, i.platform, s.name AS source, s.lang, s.official AS s_off,
                  l.topic, l.score, c.title_en, c.summary_en, c.takeaway_en, c.practical
           FROM item_lanes l JOIN items i ON i.id=l.item_id JOIN sources s ON s.id=i.source_id
           LEFT JOIN en_cards c ON c.item_id=i.id
           WHERE l.lane=? AND i.published_at>=? ORDER BY l.score DESC""", (lane, since)).fetchall()
    out, seen = [], set()
    for r in rows:
        url = safe_url(r["url"])
        carded = r["title_en"] is not None
        translated = r["lang"] in LANG_NAME
        if not url or (translated and not carded):
            continue
        if carded and not r["practical"] and lane == "playbooks":
            continue
        key = norm_title(r["title_en"] or r["title"])
        if key in seen:
            continue
        seen.add(key)
        score = float(r["score"]) + (12 if carded else 0)
        if carded and not r["practical"] and lane in {"builders", "gtm"}:
            score *= 0.5
        official = r["platform"] in {"official", "github"} or bool(r["s_off"])
        topic = r["topic"] if lane in TOPIC_LABELS else ""
        out.append({
            "id": r["id"], "lane": lane, "lane_label": LANE_SHORT[lane], "topic": topic,
            "topic_label": TOPIC_LABELS.get(lane, {}).get(topic, ""),
            "title": clip(r["title_en"] or r["title"], 140),
            "summary": clip(r["summary_en"], 300) if carded else clip(r["snippet"], 200),
            "takeaway": clip(HOWTO_PREFIX.sub("", r["takeaway_en"] or ""), 260) if carded else "",
            "source": r["source"], "platform": r["platform"], "official": official, "translated": translated,
            "lang": r["lang"], "url": url, "published": r["published_at"], "score": round(score, 2), "carded": carded,
        })
    out.sort(key=lambda x: x["score"], reverse=True)
    return out[:limit]


def build_brief(lanes: dict[str, list[dict]], hours: int) -> list[dict]:
    """Per lane: a fixed mix of official and unofficial cards (so both source filters always have content)."""
    slots = {"radar": (4, 2), "builders": (3, 3), "gtm": (3, 3), "playbooks": (0, 5)}  # (official, unofficial)
    now = datetime.now(timezone.utc)
    picked, seen = [], set()

    def take(lane: str, official: bool, n: int) -> int:
        got = 0
        for window in (hours, 24 * 7, 24 * 30):
            if got >= n:
                break
            cutoff = now - timedelta(hours=window)
            pool = [x for x in lanes[lane] if x["id"] not in seen and x["official"] == official
                    and (parse_dt(x["published"]) or now) >= cutoff]
            pool.sort(key=lambda x: (x["carded"], x["score"]), reverse=True)
            for x in pool[: n - got]:
                seen.add(x["id"])
                picked.append(x)
                got += 1
        return got

    for lane in LANES:
        n_off, n_un = slots[lane]
        short_off = n_off - take(lane, True, n_off)
        short_un = n_un - take(lane, False, n_un)
        if short_off > 0:
            take(lane, False, short_off)
        if short_un > 0:
            take(lane, True, short_un)
    return picked


# ------------------------------------------------------------------ HTML
LOGO = ('<svg class="logo" viewBox="0 0 32 32" width="26" height="26" aria-hidden="true">'
        '<rect x="1" y="1" width="30" height="30" rx="7" fill="#1d1d1f"/>'
        '<rect x="7" y="18" width="4" height="7" rx="1" fill="#ffffff"/>'
        '<rect x="14" y="13" width="4" height="12" rx="1" fill="#ffffff"/>'
        '<rect x="21" y="8" width="4" height="17" rx="1" fill="#ffb000"/>'
        '<polygon points="23,2.5 24.2,5.8 27.5,7 24.2,8.2 23,11.5 21.8,8.2 18.5,7 21.8,5.8" fill="#ffb000"/></svg>')
FAVICON = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32">'
           '<rect x="1" y="1" width="30" height="30" rx="7" fill="#1d1d1f"/>'
           '<rect x="7" y="18" width="4" height="7" rx="1" fill="#ffffff"/>'
           '<rect x="14" y="13" width="4" height="12" rx="1" fill="#ffffff"/>'
           '<rect x="21" y="8" width="4" height="17" rx="1" fill="#ffb000"/>'
           '<polygon points="23,2.5 24.2,5.8 27.5,7 24.2,8.2 23,11.5 21.8,8.2 18.5,7 21.8,5.8" fill="#ffb000"/></svg>\n')
NAV = [("brief", "/", "Brief"), ("radar", "/radar/", "Radar"), ("builders", "/builders/", "Builders"),
       ("gtm", "/gtm/", "GTM & Sales"), ("playbooks", "/playbooks/", "Playbooks")]
# Topic tabs: (desktop label, short mobile label) per topic key
TOPIC_TAB = {
    "outreach": ("Outreach & Email", "Outreach"), "leads": ("Lead Gen", "Leads"),
    "calls": ("AI Calling", "Calls"), "crm": ("CRM & Pipeline", "CRM"),
    "coding": ("Coding Agents", "Coding"), "agents": ("Agent Frameworks", "Agents"), "mcp": ("MCP", "MCP"),
    "evals": ("Evals & Context", "Evals"), "local": ("Local Models", "Local"),
}
HOWTO_PREFIX = re.compile(r"^\s*how to use it\s*[:\-–—]\s*", re.I)
BUILD_ID = {"v": ""}


def asset_ver(name: str) -> str:
    return hashlib.sha1((ASSETS / name).read_bytes()).hexdigest()[:8]


def ago(iso: str | None, now: datetime) -> str:
    dt = parse_dt(iso) if iso else None
    if not dt:
        return ""
    m = max(1, round((now - dt).total_seconds() / 60))
    if m < 60:
        return f"{m}m ago"
    h = round(m / 60)
    return f"{h}h ago" if h < 48 else f"{round(h / 24)}d ago"


def page(cfg: dict, active: str, title: str, desc: str, path: str, body: str, meta: dict, rss_path: str = "/rss/all.xml") -> str:
    brand = cfg["brand"]["name"]
    base = cfg["site"]["base_url"].rstrip("/")
    full_title = brand if active == "brief" else f"{title} — {brand}"
    nav = "".join(
        f'<a href="{href}"' + (' class="on" aria-current="page"' if key == active else "") + f">{label}</a>"
        for key, href, label in NAV)
    css_v, js_v = asset_ver("style.css"), asset_ver("app.js")
    rss_label = "RSS" if rss_path == "/rss/all.xml" else "RSS (this section)"
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<title>{escape(full_title)}</title>
<meta name="description" content="{escape(desc)}">
<meta name="theme-color" content="#ffffff">
<link rel="manifest" href="/manifest.webmanifest">
<link rel="icon" href="/favicon.svg" type="image/svg+xml">
<link rel="apple-touch-icon" href="/icons/apple-touch-icon.png">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-status-bar-style" content="default">
<meta name="apple-mobile-web-app-title" content="{escape(brand)}">
<link rel="stylesheet" href="/assets/style.css?v={css_v}">
<link rel="alternate" type="application/rss+xml" title="{escape(brand)} — all lanes" href="/rss/all.xml">
<link rel="canonical" href="{base}{path}">
<meta property="og:type" content="website"><meta property="og:site_name" content="{escape(brand)}">
<meta property="og:title" content="{escape(full_title)}"><meta property="og:description" content="{escape(desc)}">
<meta property="og:url" content="{base}{path}">
<meta name="twitter:card" content="summary"><meta name="twitter:title" content="{escape(full_title)}">
<meta name="twitter:description" content="{escape(desc)}">
</head><body data-page="{active}">
<header class="top"><div class="bar">
<a class="brand" href="/" aria-label="{escape(brand)} home">{LOGO}<span>{escape(brand)}</span></a>
<nav class="nav" aria-label="Sections">{nav}</nav>
<span class="stamp" title="Last update">Updated <time datetime="{meta['updated']}" data-rel>{meta['updated'][:10]}</time> · {meta['sources']} sources</span>
</div></header>
<main>{body}</main>
<footer class="foot"><p>{escape(cfg['brand']['tagline'])}.</p>
<p><a href="/methodology/">Methodology</a> · <a href="/privacy/">Privacy</a> · <a href="{rss_path}">{rss_label}</a> · <a href="/data/brief.json">JSON</a></p>
<p>Updated <time datetime="{meta['updated']}" data-rel>{meta['updated'][:10]}</time> · {meta['sources']} sources. Summaries are short and attributed; every headline links to its original source.</p></footer>
<script src="/assets/app.js?v={js_v}" defer></script></body></html>
"""


def card_html(x: dict, now: datetime) -> str:
    when = x["published"] or ""
    kind = "official" if x["official"] else "unofficial"
    parts = [f'<span class="m">{escape(x["source"])}</span>', f'<span>{"Official" if x["official"] else "Unofficial"}</span>']
    if x["translated"]:
        parts.append(f'<span>Translated · {LANG_NAME.get(x["lang"], x["lang"].upper())}</span>')
    if x["topic_label"]:
        parts.append(f'<span>{escape(x["topic_label"])}</span>')
    parts.append(f'<time datetime="{escape(when)}" data-rel>{escape(ago(when, now) or when[:10])}</time>')
    meta = '<span class="dot">·</span>'.join(parts)
    search = escape(f'{x["title"]} {x["summary"]} {x["takeaway"]} {x["source"]} {x["topic_label"]}'.lower())
    summary = f'<p class="sum">{escape(x["summary"])}</p>' if x["summary"] else ""
    use = f'<p class="use"><b>Use:</b> {escape(x["takeaway"])}</p>' if x["takeaway"] else ""
    url = escape(x["url"])
    return (f'<article class="card {kind}" id="i{x["id"]}" data-id="{x["id"]}" data-lane="{x["lane"]}" data-topic="{x["topic"]}" '
            f'data-kind="{kind}" data-ts="{escape(when)}" data-q="{search}">'
            f'<div class="meta">{meta}</div>'
            f'<h3><a href="{url}" target="_blank" rel="noopener nofollow">{escape(x["title"])}</a></h3>{summary}{use}'
            f'<div class="acts"><button type="button" class="act save" aria-pressed="false" title="Save">Save</button>'
            f'<button type="button" class="act hide" title="Hide">Hide</button></div></article>')


def seg(group: str, options: list[tuple[str, str]], default: str) -> str:
    return (f'<div class="seg" role="group" aria-label="{group}" data-group="{group}">' + "".join(
        f'<button type="button" class="{"on" if v == default else ""}" data-v="{v}" aria-pressed="{"true" if v == default else "false"}">{escape(l)}</button>'
        for v, l in options) + "</div>")


def source_toggle() -> str:
    return seg("source", [("all", "All"), ("official", "Official"), ("unofficial", "Unofficial")], "all")


def controls(lane: str, items: list[dict]) -> str:
    row1 = (f'<div class="row1"><input type="search" class="search q" placeholder="Search {escape(LANE_SHORT[lane])}…" aria-label="Search {escape(LANE_SHORT[lane])}">'
            + seg("period", [("24h", "24h"), ("7d", "7d"), ("30d", "30d")], "7d") + source_toggle() + "</div>")
    tabs = ['<button type="button" class="on" data-v="all" aria-pressed="true">All</button>']
    if lane in TOPIC_LABELS:
        present = {x["topic"] for x in items}
        for key, label in TOPIC_LABELS[lane].items():
            if key in present:
                desk, short = TOPIC_TAB.get(key, (label, label))
                tabs.append(f'<button type="button" data-v="{key}" aria-pressed="false"><span class="d">{escape(desk)}</span><span class="s">{escape(short)}</span></button>')
    row2 = ('<div class="topics"><div class="t" role="group" aria-label="Topics" data-group="topic">' + "".join(tabs) + "</div>"
            '<button type="button" class="saved-toggle" aria-pressed="false">★ Saved</button></div>')
    return f'<div class="controls">{row1}{row2}<span class="count sr" aria-live="polite"></span></div>'


def lane_page(cfg, lane, items, meta) -> str:
    now = datetime.now(timezone.utc)
    body = (f'<section class="hero"><h1>{escape(LANE_LABEL[lane])}</h1><p>{escape(LANE_BLURB[lane])}</p></section>'
            + controls(lane, items) + '<div class="list">' + "".join(card_html(x, now) for x in items) + "</div>"
            '<div class="list-foot"><button type="button" class="txt-btn quiet reset-hidden" hidden>Reset hidden</button></div>'
            '<div class="empty" hidden><p>Nothing matches these filters.</p><button type="button" class="txt-btn reset-filters">Reset filters</button></div>')
    return page(cfg, lane, LANE_LABEL[lane], LANE_BLURB[lane], f"/{lane}/", body, meta, f"/rss/{lane}.xml")


def brief_page(cfg, brief, counts, meta) -> str:
    now = datetime.now(timezone.utc)
    pills = "".join(f'<button type="button" class="pill on" data-lane-pill="{l}" aria-pressed="true">{escape(LANE_SHORT[l])}</button>' for l in LANES)
    sections = []
    for lane in LANES:
        cards = [x for x in brief if x["lane"] == lane]
        sections.append(
            f'<section class="lane-sec" data-sec="{lane}"><div class="sec-head"><h2>{escape(LANE_LABEL[lane])}</h2>'
            f'<a href="/{lane}/">All {counts[lane]} →</a></div><div class="list">' + "".join(card_html(x, now) for x in cards) + "</div></section>")
    body = (f'<section class="hero"><h1>Today\'s Brief</h1><p>{escape(cfg["brand"]["tagline"])}.</p></section>'
            f'<div class="controls brief-controls">{source_toggle()}<span class="spacer"></span>'
            '<button type="button" class="txt-btn quiet customize" aria-expanded="false" aria-controls="customize-panel">Customize</button>'
            '<button type="button" class="txt-btn saved-toggle" aria-pressed="false">★ Saved</button>'
            '<span class="count sr" aria-live="polite"></span></div>'
            '<div class="panel" id="customize-panel" hidden><div class="panel-head"><strong>My lanes</strong>'
            '<span>saved in this browser · no signup</span></div>'
            f'<div class="pills" role="group" aria-label="My lanes">{pills}</div>'
            '<div class="panel-tools"><button type="button" class="txt-btn copy-preset">Copy preset link</button>'
            '<button type="button" class="txt-btn quiet reset-hidden" hidden>Reset hidden</button>'
            '<span class="copied" aria-live="polite"></span></div></div>'
            '<section class="saved-sec" hidden><div class="sec-head"><h2>Saved</h2></div><div class="list saved-list"></div>'
            '<p class="muted saved-empty">Nothing saved yet — tap Save on any card.</p></section>'
            + "".join(sections)
            + '<div class="empty" hidden><p>Nothing matches these filters.</p><button type="button" class="txt-btn reset-filters">Reset filters</button></div>')
    return page(cfg, "brief", "Today's Brief", cfg["brand"]["tagline"], "/", body, meta)


def methodology_page(cfg, sources, meta) -> str:
    groups: dict[str, list[str]] = {l: [] for l in ["radar", "builders", "gtm", "community"]}
    for s in sources:
        for l in (s["lanes"] or "").split(","):
            if l in groups:
                groups[l].append(s["name"])
    lists = "".join(
        f'<details><summary>{escape({"radar": "Radar", "builders": "Builders", "gtm": "GTM & Sales", "community": "Community"}[l])} '
        f'— {len(v)} sources</summary><ul class="srcs">' + "".join(f"<li>{escape(n)}</li>" for n in sorted(set(v))) + "</ul></details>"
        for l, v in groups.items())
    body = f"""<article class="prose"><h1>Methodology</h1>
<p>{escape(cfg['brand']['name'])} is a filtered daily AI feed. There are no paid placements, no sponsored ranking and no accounts.</p>
<h2>How sources are curated</h2>
<p>We track {len(sources)} hand-picked sources: official AI lab blogs and changelogs, GitHub releases of agent and coding tools,
B2B sales and voice-AI vendors, practitioner newsletters, podcasts, YouTube channels, subreddits, Hacker News and developer forums.
Feeds are verified over HTTP; broken ones are flagged and skipped. A handful of high-signal Chinese and Japanese sources are included
and their cards are marked <span class="tag">Translated</span>.</p>
<h2>How ranking and practicality filtering work</h2>
<ol><li>Deterministic code (no AI) collects items, removes duplicates and drops hiring posts, giveaways, crypto promos, megathreads and support chatter.</li>
<li>Each item is routed into lanes — Radar, Builders, GTM &amp; Sales, Playbooks — by source type and topic rules. GTM explicitly excludes accounting, bookkeeping, tax and payroll.</li>
<li>Ranking blends freshness, source quality, official status, engagement (upvotes, points, likes) and how concrete the title is.</li>
<li>For the top items a small language model writes a short English card: a title, a one–two sentence summary and a short "Use:" note.
It is told to use only facts in the source. It also flags whether the item is <em>practical</em>; non-practical items are hidden from Playbooks and down-ranked elsewhere.</li></ol>
<h2>Attribution policy</h2>
<p>We never republish full articles. Each card shows a short summary, names the source and its headline links straight to the original.
Items without a card show the original headline and a brief excerpt.</p>
<h2>Official and unofficial sources</h2>
<p>Every card is labelled <strong>Official</strong> (vendor blogs, changelogs, GitHub releases) or <strong>Unofficial</strong> (Reddit, X, forums, newsletters, video). Use the All / Official / Unofficial switch to filter.</p>
<h2>Opt out a source</h2>
<p>If you publish one of these sources and want it removed, open an issue in the project repository or contact the maintainer listed there;
removal from <code>sources/sources.csv</code> takes effect on the next daily build.</p>
<h2>Sources</h2>{lists}</article>"""
    return page(cfg, "", "Methodology", "How AI Signal curates sources, ranks items and attributes content.", "/methodology/", body, meta)


def privacy_page(cfg, meta) -> str:
    body = """<article class="prose"><h1>Privacy</h1>
<ul><li><strong>Zero cookies.</strong> This site sets no cookies.</li>
<li><strong>Zero login.</strong> There are no accounts and no server-side user data.</li>
<li><strong>No tracking.</strong> No analytics, ad pixels, third-party fonts or external scripts are loaded.</li>
<li><strong>Your preferences stay in your browser.</strong> Lane choices, saved cards and hidden cards are stored only in your browser's <code>localStorage</code>. Clear site data to remove them.</li>
<li><strong>Offline reading.</strong> If you install the app or visit often, a small service worker keeps a copy of recently opened pages and static files on your device so they open offline. It never sends data anywhere.</li>
<li>Outbound headline links go to the publishers' own sites, which have their own privacy policies.</li></ul></article>"""
    return page(cfg, "", "Privacy", "Zero cookies, zero login, no tracking.", "/privacy/", body, meta)


def manifest_json(cfg) -> str:
    brand = cfg["brand"]["name"]
    return json.dumps({
        "name": brand, "short_name": brand, "id": "/", "start_url": "/", "scope": "/", "display": "standalone",
        "background_color": "#ffffff", "theme_color": "#ffffff", "lang": "en",
        "description": cfg["brand"]["tagline"], "categories": ["news", "productivity"],
        "icons": [
            {"src": "/icons/icon-192.png", "sizes": "192x192", "type": "image/png", "purpose": "any"},
            {"src": "/icons/icon-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any"},
            {"src": "/icons/icon-maskable-512.png", "sizes": "512x512", "type": "image/png", "purpose": "maskable"},
        ],
    }, indent=2) + "\n"


def sw_js(build: str) -> str:
    precache = ["/", "/manifest.webmanifest", "/favicon.svg", "/icons/icon-192.png",
                f"/assets/style.css?v={asset_ver('style.css')}", f"/assets/app.js?v={asset_ver('app.js')}"]
    return (SW_TEMPLATE.read_text(encoding="utf-8")
            .replace("__BUILD__", build).replace("__PRECACHE__", json.dumps(precache)))


# ------------------------------------------------------------------ RSS / JSON
def rss(cfg, lane: str, items: list[dict]) -> str:
    base = cfg["site"]["base_url"].rstrip("/")
    brand = cfg["brand"]["name"]
    title = f"{brand} — {'All lanes' if lane == 'all' else LANE_LABEL[lane]}"
    link = base + ("/" if lane == "all" else f"/{lane}/")
    entries = []
    for x in items:
        dt = parse_dt(x["published"]) or datetime.now(timezone.utc)
        desc = x["summary"] + (f" Use: {x['takeaway']}" if x["takeaway"] else "") + f" (Source: {x['source']})"
        entries.append(
            f"<item><title>{xesc(x['title'])}</title><link>{xesc(x['url'])}</link>"
            f"<guid isPermaLink=\"false\">aisignal-{x['id']}</guid><pubDate>{format_datetime(dt)}</pubDate>"
            f"<category>{xesc(LANE_LABEL[x['lane']])}</category><description>{xesc(desc)}</description></item>")
    return (f'<?xml version="1.0" encoding="UTF-8"?>\n<rss version="2.0" xmlns:atom="http://www.w3.org/2005/Atom"><channel>'
            f"<title>{xesc(title)}</title><link>{xesc(link)}</link><description>{xesc(cfg['brand']['tagline'])}</description>"
            f"<language>en</language><lastBuildDate>{format_datetime(datetime.now(timezone.utc))}</lastBuildDate>"
            f'<atom:link href="{xesc(base)}/rss/{lane}.xml" rel="self" type="application/rss+xml"/>'
            + "".join(entries) + "</channel></rss>\n")


PUBLIC_KEYS = ["id", "lane", "topic", "topic_label", "title", "summary", "takeaway", "source", "platform", "official",
               "translated", "lang", "url", "published", "carded"]


HEADERS = """/*
  X-Content-Type-Options: nosniff
  Referrer-Policy: strict-origin-when-cross-origin
  Content-Security-Policy: default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; worker-src 'self'; manifest-src 'self'; connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'
/sw.js
  Cache-Control: no-cache
  Service-Worker-Allowed: /
/manifest.webmanifest
  Content-Type: application/manifest+json
  Cache-Control: no-cache
/assets/*
  Cache-Control: public, max-age=86400
/icons/*
  Cache-Control: public, max-age=604800
"""


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def export(conn: sqlite3.Connection, out: Path | None = None) -> dict:
    cfg = config()
    out = out or path_of("site")
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    site = cfg["site"]
    sources = [dict(r) for r in conn.execute("SELECT * FROM sources WHERE enabled=1 ORDER BY id")]
    lanes = {l: load_lane(conn, l, site["window_days"], site["per_lane_page"]) for l in LANES}
    brief = build_brief(lanes, site["brief_hours"])
    meta = {"updated": datetime.now(timezone.utc).replace(microsecond=0).isoformat(), "sources": len(sources)}
    counts = {l: len(v) for l, v in lanes.items()}
    write(out / "index.html", brief_page(cfg, brief, counts, meta))
    for l in LANES:
        write(out / l / "index.html", lane_page(cfg, l, lanes[l], meta))
        top = sorted(lanes[l], key=lambda x: (x["carded"], x["published"] or ""), reverse=True)[: site["per_lane_rss"]]
        write(out / "rss" / f"{l}.xml", rss(cfg, l, top))
        write(out / "data" / f"{l}.json", json.dumps(
            {"lane": l, "label": LANE_LABEL[l], "updated": meta["updated"], "items": [{k: x[k] for k in PUBLIC_KEYS} for x in lanes[l]]},
            ensure_ascii=False, indent=1))
    write(out / "rss" / "all.xml", rss(cfg, "all", brief))
    write(out / "data" / "brief.json", json.dumps(
        {"lane": "brief", "updated": meta["updated"], "counts": counts, "items": [{k: x[k] for k in PUBLIC_KEYS} for x in brief]},
        ensure_ascii=False, indent=1))
    write(out / "methodology" / "index.html", methodology_page(cfg, sources, meta))
    write(out / "privacy" / "index.html", privacy_page(cfg, meta))
    write(out / "favicon.svg", FAVICON)
    write(out / "manifest.webmanifest", manifest_json(cfg))
    build = hashlib.sha1((meta["updated"] + asset_ver("style.css") + asset_ver("app.js")).encode()).hexdigest()[:10]
    write(out / "sw.js", sw_js(build))
    shutil.copytree(ICONS, out / "icons")
    base = site["base_url"].rstrip("/")
    write(out / "robots.txt", f"User-agent: *\nAllow: /\nSitemap: {base}/sitemap.xml\n")
    urls = ["/", "/radar/", "/builders/", "/gtm/", "/playbooks/", "/methodology/", "/privacy/"]
    write(out / "sitemap.xml", '<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
          + "".join(f"<url><loc>{base}{u}</loc></url>" for u in urls) + "</urlset>\n")
    write(out / "_headers", HEADERS)
    (out / "assets").mkdir(exist_ok=True)
    for f in ASSETS.iterdir():
        shutil.copy(f, out / "assets" / f.name)
    return {"brief": len(brief), **counts, "sources": len(sources)}


if __name__ == "__main__":  # python -m aisignal.export_static
    from aisignal import db

    with db.session() as _conn:
        print(json.dumps(export(_conn), indent=1))
