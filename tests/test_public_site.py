"""Quality gate for the exported static site (run after: python -m aisignal export)."""
from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SITE = ROOT / "site"
LANES = ["radar", "builders", "gtm", "playbooks"]
PAGES = ["index.html"] + [f"{l}/index.html" for l in LANES] + ["methodology/index.html", "privacy/index.html"]
FEEDS = ["all"] + LANES
DATA = ["brief"] + LANES
LEAKS = ["\u041c\u043d\u0435 \u0441\u0435\u0439\u0447\u0430\u0441", "\u0412\u043b\u0430\u0434\u0438\u0441\u043b\u0430\u0432", "Vladislav", "Baladev", "Latvia", "volkovs", "gs://", "/home/box", "SYNC_TOKEN",
         "APP_PASSWORD", "VERTEX_API_KEY", "AIza", "Baloži", "/workspace/"]


def text_files():
    return [p for p in SITE.rglob("*") if p.is_file()]


def load(name):
    return json.loads((SITE / "data" / f"{name}.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("page", PAGES)
def test_pages_exist_and_are_html(page):
    html = (SITE / page).read_text(encoding="utf-8")
    assert html.startswith("<!doctype html>")
    assert "</html>" in html and "<title>" in html
    assert 'property="og:title"' in html and 'name="twitter:card"' in html
    assert re.search(r'<script src="/assets/app.js\?v=[0-9a-f]{8}" defer>' + chr(60) + '/script>', html)


@pytest.mark.parametrize("feed", FEEDS)
def test_rss_parses(feed):
    root = ET.parse(SITE / "rss" / f"{feed}.xml").getroot()
    assert root.tag == "rss" and root.get("version") == "2.0"
    items = root.findall("./channel/item")
    assert len(items) >= 5
    for it in items:
        assert it.findtext("title") and it.findtext("link", "").startswith("http")


@pytest.mark.parametrize("name", DATA)
def test_json_populated(name):
    data = load(name)
    assert len(data["items"]) >= 5
    for x in data["items"]:
        assert x["url"].startswith(("http://", "https://"))
        assert x["title"]
        assert "text" not in x  # never republish full source text


def test_brief_covers_all_lanes():
    lanes = {x["lane"] for x in load("brief")["items"]}
    assert lanes == set(LANES)


def test_lanes_have_cards_and_badges():
    for l in LANES:
        items = load(l)["items"]
        assert sum(x["carded"] for x in items) >= 5, l
    radar = load("radar")["items"]
    assert sum(x["official"] for x in radar) / len(radar) > 0.6
    assert not any(x["official"] for x in load("playbooks")["items"])


def test_translated_badge_present():
    all_items = [x for l in LANES for x in load(l)["items"]]
    tr = [x for x in all_items if x["translated"]]
    assert tr and all(x["carded"] for x in tr)
    assert "Translated" in "".join((SITE / f"{l}/index.html").read_text(encoding="utf-8") for l in LANES)


def test_gtm_excludes_pure_accounting():
    rx = re.compile(r"\b(bookkeeping|payroll|quickbooks|xero|tax return|accounts payable)\b", re.I)
    for x in load("gtm")["items"]:
        assert not rx.search(f"{x['title']} {x['summary']}"), x["title"]


def test_builders_has_coding_agent_items():
    rx = re.compile(r"(claude code|cursor|codex|copilot|\bmcp\b|coding agent|agent sdk|cline|aider|windsurf|langgraph|crewai)", re.I)
    hits = [x for x in load("builders")["items"] if rx.search(f"{x['title']} {x['summary']}")]
    assert len(hits) >= 10


@pytest.mark.parametrize("needle", LEAKS)
def test_no_personal_or_secret_leakage(needle):
    for p in text_files():
        text = p.read_text(encoding="utf-8", errors="ignore")
        if needle == "volkovs":  # the public domain https://ai.volkovs.eu is intentional
            text = re.sub(r"https://ai\.volkovs\.eu", "", text)
        assert needle not in text, f"{needle} in {p}"


def test_no_leakage_in_repo_sources():
    for p in list((ROOT / "aisignal").rglob("*.py")) + [ROOT / "sources" / "sources.csv", ROOT / "config.yaml", ROOT / "README.md"]:
        t = p.read_text(encoding="utf-8")
        for needle in ["\u041c\u043d\u0435 \u0441\u0435\u0439\u0447\u0430\u0441", "Vladislav", "Baladev", "Latvia", "/home/box", "SYNC_TOKEN", "APP_PASSWORD", "AIza"]:
            assert needle not in t, f"{needle} in {p}"


def test_no_google_fonts_or_third_party_assets():
    for p in text_files():
        t = p.read_text(encoding="utf-8", errors="ignore")
        assert "fonts.googleapis.com" not in t and "fonts.gstatic.com" not in t
        if p.suffix == ".html":
            assert not re.search(r'<(?:script|link)[^>]+(?:src|href)="https?://', re.sub(r'<link rel="(?:canonical|alternate)"[^>]*>', '', t)), p


def test_logo_and_favicon_have_no_circles():
    fav = (SITE / "favicon.svg").read_text(encoding="utf-8")
    ET.fromstring(fav)
    assert "<circle" not in fav and "<ellipse" not in fav
    html = (SITE / "index.html").read_text(encoding="utf-8")
    logo = re.search(r'<svg class="logo".*?</svg>', html, re.S).group(0)
    assert "<circle" not in logo and "<ellipse" not in logo


def test_privacy_and_methodology_content():
    priv = (SITE / "privacy/index.html").read_text(encoding="utf-8")
    assert "Zero cookies" in priv and "localStorage" in priv
    meth = (SITE / "methodology/index.html").read_text(encoding="utf-8")
    for s in ["Attribution policy", "Opt out a source", "practical"]:
        assert s in meth


def test_brief_has_personalization_controls():
    html = (SITE / "index.html").read_text(encoding="utf-8")
    for s in ['data-lane-pill="radar"', 'data-lane-pill="gtm"', "copy-preset", "saved-toggle", "My lanes", "saved in this browser"]:
        assert s in html
    js = (SITE / "assets/app.js").read_text(encoding="utf-8")
    for s in ["localStorage", "?lanes=", "aisignal.saved", "aisignal.hidden"]:
        assert s in js
    lane = (SITE / "gtm/index.html").read_text(encoding="utf-8")
    for s in ['data-group="period"', 'data-group="source"', 'data-group="topic"', 'class="search q"', "reset-hidden", 'class="act save"']:
        assert s in lane


def test_source_toggle_markup_everywhere():
    for page in ["index.html"] + [f"{l}/index.html" for l in LANES]:
        html = (SITE / page).read_text(encoding="utf-8")
        grp = re.search(r'<div class="seg"[^>]*data-group="source">(.*?)</div>', html, re.S)
        assert grp, page
        labels = re.findall(r'data-v="(\w+)"[^>]*>([^<]+)</button>', grp.group(1))
        assert labels == [("all", "All"), ("official", "Official"), ("unofficial", "Unofficial")], (page, labels)
        assert "Community</button>" not in html, page  # filter label is Unofficial everywhere
    js = (SITE / "assets/app.js").read_text(encoding="utf-8")
    for s in ['params.get("source")', "aisignal.source", '"unofficial"', "&source="]:
        assert s in js
    css = (SITE / "assets/style.css").read_text(encoding="utf-8")
    assert ".seg" in css
    assert "overflow-wrap:anywhere" in css  # long unbroken strings must not widen the mobile page


def test_cards_use_official_unofficial_kinds():
    for page in ["index.html"] + [f"{l}/index.html" for l in LANES]:
        html = (SITE / page).read_text(encoding="utf-8")
        assert 'data-kind="community"' not in html
        kinds = set(re.findall(r'<article class="card (\w+)"', html))
        assert kinds <= {"official", "unofficial"} and kinds, page


def test_brief_mixes_official_and_unofficial():
    items = load("brief")["items"]
    assert any(x["official"] for x in items) and any(not x["official"] for x in items)
    for lane in ["radar", "builders", "gtm"]:
        sub = [x for x in items if x["lane"] == lane]
        assert any(x["official"] for x in sub), lane
        assert any(not x["official"] for x in sub), lane
    assert all(not x["official"] for x in items if x["lane"] == "playbooks")
    html = (SITE / "index.html").read_text(encoding="utf-8")
    assert 'data-kind="official"' in html and 'data-kind="unofficial"' in html


def test_static_assets():
    assert (SITE / "robots.txt").read_text().startswith("User-agent")
    assert (SITE / "assets/style.css").stat().st_size > 1000


# ------------------------------------------------------------------ Apple-style design + PWA
def css():
    return (SITE / "assets/style.css").read_text(encoding="utf-8")


def card_blocks(html):
    return re.findall(r"<article class=\"card .*?</article>", html, re.S)


def test_apple_header_single_row_glass():
    c = css()
    assert re.search(r"\.top\{[^}]*height:calc\(56px", c)
    assert "backdrop-filter:saturate(180%) blur(18px)" in c and "rgba(255,255,255,.82)" in c
    assert re.search(r"\.nav a\.on\{[^}]*color:var\(--ink\);font-weight:600", c)
    assert "background:var(--ink)" not in c  # no black pills anywhere
    for page in PAGES:
        html = (SITE / page).read_text(encoding="utf-8")
        assert '<header class="top"><div class="bar">' in html and '<nav class="nav"' in html
        assert 'class="stamp"' in html and " sources" in html
        assert html.count("<header") == 1 and "class=\"tabs" not in html
    assert "max-width:680px" in c
    assert re.search(r"@media \(max-width:600px\)\{[^@]*\.brand span\{display:none\}", c)  # wordmark hidden on narrow phones
    for tok in ["#1d1d1f", "#48484a", "#86868b", "#0066cc", "#f2f2f7", "#e5e5ea", "#d2d2d7"]:
        assert tok in c.lower()
    assert "fonts.googleapis" not in c and "serif" not in c.replace("sans-serif", "")


@pytest.mark.parametrize("page", ["index.html"] + [f"{l}/index.html" for l in LANES])
def test_cards_are_borderless_editorial(page):
    html = (SITE / page).read_text(encoding="utf-8")
    cards = card_blocks(html)
    assert len(cards) >= 5
    for c in cards:
        assert "Original →" not in c and "How to use it" not in c and 'class="howto"' not in c
        assert re.search(r'<h3><a href="https?://[^"]+" target="_blank" rel="noopener nofollow">', c)
        assert '<div class="meta"><span class="m">' in c and "data-rel" in c
        assert not re.search(r'class="b ', c)  # no lane / kind pills
        assert 'class="act save"' in c and 'class="act hide"' in c
        assert re.search(r"<span>(Official|Unofficial)</span>", c)
    assert any('<p class="use"><b>Use:</b> ' in c for c in cards)
    assert not any(re.search(r'<b>Use:</b> How to use it', c) for c in cards)
    st = css()
    assert re.search(r"\.card\{[^}]*padding:24px 0;border-bottom:1px solid var\(--line\)", st)
    assert "border-left:2px solid var(--bar)" in st
    assert "border-left:3px" not in st and ".howto" not in st and "#fff8e6" not in st


def test_brief_customize_panel_and_controls():
    html = (SITE / "index.html").read_text(encoding="utf-8")
    assert 'class="txt-btn quiet customize" aria-expanded="false" aria-controls="customize-panel"' in html
    panel = re.search(r'<div class="panel" id="customize-panel" hidden>(.*?)</div></div>', html, re.S).group(1)
    for s in ["My lanes", "saved in this browser · no signup", "Copy preset link", 'data-lane-pill="playbooks"']:
        assert s in panel
    assert 'class="mylanes"' not in html and "★ Saved" in html
    js = (SITE / "assets/app.js").read_text(encoding="utf-8")
    assert "setPanel" in js and "aria-expanded" in js and 'params.get("lanes")' in js and 'params.get("source")' in js
    for s in ["aisignal.lanes", "aisignal.saved", "aisignal.hidden", "aisignal.source"]:
        assert s in js


def test_lane_pages_two_row_filter_bar():
    for l in LANES:
        html = (SITE / f"{l}/index.html").read_text(encoding="utf-8")
        row1 = re.search(r'<div class="row1">(.*?)</div></div>', html, re.S).group(1)
        assert 'type="search"' in row1 and 'data-group="period"' in row1 and 'data-group="source"' in row1
        assert re.search(r'<div class="topics">.*saved-toggle', html, re.S)
        assert html.count('class="topics"') == 1 and 'class="chips' not in html
        assert 'class="rss"' not in html
    gtm = (SITE / "gtm/index.html").read_text(encoding="utf-8")
    for full, short in [("Outreach &amp; Email", "Outreach"), ("Lead Gen", "Leads"), ("AI Calling", "Calls"), ("CRM &amp; Pipeline", "CRM")]:
        assert f'<span class="d">{full}</span><span class="s">{short}</span>' in gtm
    assert "RSS (this section)" in gtm and "/rss/gtm.xml" in gtm


def test_official_unofficial_filter_has_both_kinds():
    for l in ["radar", "builders", "gtm"]:
        html = (SITE / f"{l}/index.html").read_text(encoding="utf-8")
        assert 'data-kind="official"' in html and 'data-kind="unofficial"' in html, l
    html = (SITE / "playbooks/index.html").read_text(encoding="utf-8")
    assert 'data-kind="unofficial"' in html


def test_editorial_pages_and_footer_rss():
    for page in ["methodology/index.html", "privacy/index.html"]:
        html = (SITE / page).read_text(encoding="utf-8")
        assert '<article class="prose">' in html
        assert re.search(r'<footer class="foot">.*<a href="/rss/all.xml">RSS</a>', html, re.S)
    assert "Original →" not in (SITE / "methodology/index.html").read_text(encoding="utf-8")


PWA_HEAD = ['<link rel="manifest" href="/manifest.webmanifest">', '<link rel="apple-touch-icon" href="/icons/apple-touch-icon.png">',
            '<meta name="theme-color" content="#ffffff">', '<meta name="apple-mobile-web-app-capable" content="yes">',
            '<meta name="apple-mobile-web-app-status-bar-style" content="default">']


@pytest.mark.parametrize("page", PAGES)
def test_pwa_head_tags(page):
    html = (SITE / page).read_text(encoding="utf-8")
    for tag in PWA_HEAD:
        assert tag in html, (page, tag)


def test_pwa_manifest():
    m = json.loads((SITE / "manifest.webmanifest").read_text(encoding="utf-8"))
    assert m["name"] == "AI Signal" and m["short_name"] == "AI Signal"
    assert m["start_url"] == "/" and m["display"] == "standalone"
    assert m["background_color"] == "#ffffff" and m["theme_color"] == "#ffffff"
    sizes = {i["sizes"] for i in m["icons"]}
    assert {"192x192", "512x512"} <= sizes
    assert any(i.get("purpose") == "maskable" for i in m["icons"])
    for i in m["icons"]:
        assert (SITE / i["src"].lstrip("/")).is_file()


def test_pwa_icons_are_valid_pngs():
    import struct
    for name, size in [("icon-192.png", 192), ("icon-512.png", 512), ("apple-touch-icon.png", 180), ("icon-maskable-512.png", 512)]:
        b = (SITE / "icons" / name).read_bytes()
        assert b[:8] == b"\x89PNG\r\n\x1a\n", name
        w, h = struct.unpack(">II", b[16:24])
        assert (w, h) == (size, size), name


def test_service_worker_strategy_and_safety():
    sw = (SITE / "sw.js").read_text(encoding="utf-8")
    assert re.search(r'var CACHE = "aisignal-[0-9a-f]{10}"', sw)
    for s in ["cacheFirst", "networkFirst", '"/assets/"', '"/icons/"', 'req.mode === "navigate"', '"/data/"', 'url.origin !== self.location.origin',
              "skipWaiting", "clients.claim", 'req.method !== "GET"']:
        assert s in sw, s
    assert "__BUILD__" not in sw and "__PRECACHE__" not in sw
    assert "http://" not in sw and "https://" not in sw and "XMLHttpRequest" not in sw
    js = (SITE / "assets/app.js").read_text(encoding="utf-8")
    assert 'serviceWorker.register("/sw.js")' in js
    headers = (SITE / "_headers").read_text(encoding="utf-8")
    assert "/sw.js\n  Cache-Control: no-cache" in headers and "application/manifest+json" in headers
    assert "worker-src 'self'" in headers and "manifest-src 'self'" in headers


def test_logo_is_geometric_in_all_forms():
    for f in ["favicon.svg"]:
        assert "<circle" not in (SITE / f).read_text(encoding="utf-8")
    html = (SITE / "index.html").read_text(encoding="utf-8")
    logo = re.search(r'<svg class="logo".*?</svg>', html, re.S).group(0)
    assert logo.count("<rect") == 4 and "<polygon" in logo and 'rx="7"' in logo
