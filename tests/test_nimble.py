"""Nimble page fetcher tests (mocked HTTP; no network, no key needed)."""
from __future__ import annotations

import sqlite3
from datetime import datetime, timezone

import httpx
import pytest

from aisignal import db, nimble

TODAY = datetime(2026, 12, 15, tzinfo=timezone.utc)
CHANGELOG = """## [December](https://x.test/rn#december)

December 14

### [Ramp limits](https://x.test/rn#ramp-limits)

Sudden spikes can return a 429.

## [November](https://x.test/rn#november)

November 19

### [Old model retired](https://x.test/rn#old-model)

It is gone.
"""
BLOG = """[![](https://x.test/i.png)

## Big launch of the new agent platform

December 12, 2026

By Acme](https://acme.test/news/big-launch/)
[Home](https://acme.test/)
"""


def test_parse_changelog_dates_and_urls():
    es = nimble.parse_changelog(CHANGELOG, "https://x.test/rn", TODAY)
    assert [e["title"] for e in es] == ["Ramp limits", "Old model retired"]
    assert es[0]["published_at"].startswith("2026-12-14") and es[1]["published_at"].startswith("2026-11-19")
    assert es[0]["url"].endswith("#ramp-limits")


def test_parse_blog_title_date_and_same_site_only():
    es = nimble.parse_blog(BLOG, "https://acme.test/news", TODAY)
    assert len(es) == 1 and es[0]["title"] == "Big launch of the new agent platform"
    assert es[0]["published_at"].startswith("2026-12-12") and es[0]["url"] == "https://acme.test/news/big-launch/"


@pytest.fixture
def conn(tmp_path):
    c = db.connect(tmp_path / "t.db")
    c.execute("INSERT INTO sources(id,name,url,type,lang,ingest,status,enabled) VALUES(1,'X','https://x.test/rn','official changelog','en','page','ok',1)")
    c.execute("INSERT INTO sources(id,name,url,type,lang,ingest,status,enabled) VALUES(2,'A','https://acme.test/news','official blog','en','page','ok',1)")
    c.commit()
    return c


def _mock(monkeypatch, calls, body_by_url):
    def fake_post(self, url, headers=None, json=None, **kw):
        calls.append(json)
        assert headers["Authorization"].startswith("Bearer ")
        md = body_by_url[json["url"]]
        return httpx.Response(200, headers={"ratelimit-remaining": str(5000 - len(calls))}, request=httpx.Request("POST", url),
                              json={"status": "success", "status_code": 200, "data": {"markdown": md}})
    monkeypatch.setattr(httpx.Client, "post", fake_post)
    monkeypatch.setenv("NIMBLE_API_KEY", "test-key")


def test_fetch_pages_uses_cheapest_call_and_caps(conn, monkeypatch):
    calls = []
    _mock(monkeypatch, calls, {"https://x.test/rn": CHANGELOG, "https://acme.test/news": BLOG})
    st = nimble.fetch_pages(conn, days=3650, max_calls=1)
    assert st["calls"] == 1 and st["failed"] == 1            # hard cap respected
    assert calls[0] == {"url": "https://x.test/rn", "formats": ["markdown"], "driver": "vx6"}   # no render, no max driver
    calls.clear()
    st = nimble.fetch_pages(conn, days=3650, max_calls=10)
    assert st["calls"] == 2 and st["remaining"] == 4998
    assert conn.execute("SELECT COUNT(*) FROM items WHERE origin='nimble'").fetchone()[0] >= 2


def test_dedupe_and_undated_baseline(conn, monkeypatch):
    calls = []
    body = {"https://x.test/rn": "", "https://acme.test/news": "[Plain undated headline for the article](https://acme.test/news/a1/)\n"}
    body["https://x.test/rn"] = CHANGELOG
    _mock(monkeypatch, calls, body)
    nimble.fetch_pages(conn, days=3650, max_calls=10)
    n1 = conn.execute("SELECT COUNT(*) FROM items").fetchone()[0]
    assert conn.execute("SELECT COUNT(*) FROM items WHERE url LIKE '%/a1/'").fetchone()[0] == 0   # baseline only
    nimble.fetch_pages(conn, days=3650, max_calls=10)
    assert conn.execute("SELECT COUNT(*) FROM items").fetchone()[0] == n1                         # re-run: no dupes
    body["https://acme.test/news"] += "[Second undated headline appears later](https://acme.test/news/a2/)\n"
    nimble.fetch_pages(conn, days=3650, max_calls=10)
    assert conn.execute("SELECT COUNT(*) FROM items WHERE url LIKE '%/a2/'").fetchone()[0] == 1


def test_no_key_is_a_noop(conn, monkeypatch):
    monkeypatch.delenv("NIMBLE_API_KEY", raising=False)
    assert nimble.fetch_pages(conn, days=30)["calls"] == 0
