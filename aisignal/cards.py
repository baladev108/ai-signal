"""English card generator (Vertex AI, gemini-3.5-flash-lite) with a hard USD cap.

The model only compresses facts from the item into a short attributed card. Full source text is
never exported; the site shows the card plus a direct link to the original.
"""
from __future__ import annotations

import json
import logging
import re
import sqlite3
from datetime import datetime, timedelta, timezone

import httpx

from aisignal.config import config, vertex_key
from aisignal.db import utcnow
from aisignal.lanes import LANES

log = logging.getLogger("aisignal.cards")

SYSTEM = (
    "You write concise, factual English cards for a public AI news feed read by builders, founders and B2B sales/GTM people. "
    "Use ONLY facts present in the provided item text. No hype words (game-changer, revolutionary, groundbreaking, unleash, "
    "seamless, supercharge, delve, paradigm shift). If the source is not English, translate faithfully. "
    "For each item return: id; title_en (<= 90 chars, concrete, what happened or what was built); "
    "summary_en (1-2 sentences, <= 260 chars); takeaway_en ('How to use it': 1-2 imperative sentences a reader can act on, "
    "<= 220 chars; if nothing is actionable say what to watch); practical (1 if a reader can apply it this week — a workflow, "
    "tool, setting, prompt, technique or concrete release they can try; 0 for opinion, complaints, drama, satire, pure funding/market news)."
)
SCHEMA = {
    "type": "ARRAY",
    "items": {
        "type": "OBJECT",
        "properties": {
            "id": {"type": "INTEGER"}, "title_en": {"type": "STRING"}, "summary_en": {"type": "STRING"},
            "takeaway_en": {"type": "STRING"}, "practical": {"type": "INTEGER"},
        },
        "required": ["id", "title_en", "summary_en", "takeaway_en", "practical"],
    },
}
HYPE = re.compile(r"\b(game[- ]changer|revolutionary|groundbreaking|unleash\w*|seamless\w*|supercharg\w*|delve|paradigm shift)\b", re.I)


class BudgetExceeded(RuntimeError):
    pass


class Budget:
    def __init__(self, cap_usd: float, prices: dict):
        self.cap, self.spent, self.prices = cap_usd, 0.0, prices

    def cost(self, model: str, tin: int, tout: int) -> float:
        p = self.prices[model]
        return tin / 1e6 * p["input"] + tout / 1e6 * p["output"]

    def allow(self, model: str, tin: int, tout: int) -> bool:
        return self.spent + self.cost(model, tin, tout) <= self.cap

    def charge(self, model: str, tin: int, tout: int) -> float:
        c = self.cost(model, tin, tout)
        self.spent += c
        return c


def norm_title(t: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (t or "").lower()).strip()[:70]


def pick_candidates(conn: sqlite3.Connection, per_lane: int, days: int = 7) -> list[dict]:
    since = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    chosen: dict[int, dict] = {}
    seen_titles = set()
    for lane in LANES:
        rows = conn.execute(
            """SELECT i.*, s.name AS source_name, s.lang AS source_lang, l.score FROM item_lanes l
               JOIN items i ON i.id=l.item_id JOIN sources s ON s.id=i.source_id
               LEFT JOIN en_cards c ON c.item_id=i.id
               WHERE l.lane=? AND i.published_at>=? AND c.item_id IS NULL ORDER BY l.score DESC LIMIT 80""",
            (lane, since)).fetchall()
        n = 0
        for r in rows:
            key = norm_title(r["title"])
            if r["id"] in chosen or key in seen_titles:
                continue
            seen_titles.add(key)
            chosen[r["id"]] = dict(r)
            n += 1
            if n >= per_lane:
                break
    # a few top translated (ZH/JA) items so the Translated pipeline is exercised
    for r in conn.execute(
            """SELECT i.*, s.name AS source_name, s.lang AS source_lang, MAX(l.score) AS score FROM item_lanes l
               JOIN items i ON i.id=l.item_id JOIN sources s ON s.id=i.source_id LEFT JOIN en_cards c ON c.item_id=i.id
               WHERE s.lang IN ('zh','ja') AND i.published_at>=? AND c.item_id IS NULL
               GROUP BY i.id ORDER BY score DESC LIMIT 4""", (since,)):
        chosen.setdefault(r["id"], dict(r))
    return list(chosen.values())


def _call(client: httpx.Client, key: str, model: str, items: list[dict], budget: Budget, thinking: str) -> list[dict]:
    payload = [{"id": it["id"], "source": it["source_name"], "lang": it["source_lang"], "title": it["title"],
                "text": (it["text"] or it["snippet"] or "")[:1400]} for it in items]
    user = "Items (JSON):\n" + json.dumps(payload, ensure_ascii=False)
    est_in = int((len(SYSTEM) + len(user)) / 3.2)
    max_out = 260 * len(items) + 200
    if not budget.allow(model, est_in, max_out):
        raise BudgetExceeded("cap USD %.3f reached (spent USD %.4f)" % (budget.cap, budget.spent))
    body = {
        "systemInstruction": {"parts": [{"text": SYSTEM}]},
        "contents": [{"role": "user", "parts": [{"text": user}]}],
        "generationConfig": {"temperature": 0.2, "maxOutputTokens": max_out, "responseMimeType": "application/json",
                             "responseSchema": SCHEMA, "thinkingConfig": {"thinkingLevel": thinking}},
    }
    url = "https://aiplatform.googleapis.com/v1/publishers/google/models/%s:generateContent" % model
    resp = client.post(url, params={"key": key}, json=body)
    if resp.status_code == 400 and "thinking" in resp.text.lower():
        body["generationConfig"].pop("thinkingConfig")
        resp = client.post(url, params={"key": key}, json=body)
    if resp.status_code >= 400:
        budget.charge(model, est_in, 0)
        raise RuntimeError("vertex http %s" % resp.status_code)  # body intentionally not logged
    data = resp.json()
    usage = data.get("usageMetadata") or {}
    tin = int(usage.get("promptTokenCount") or est_in)
    tout = int(usage.get("candidatesTokenCount") or 0) + int(usage.get("thoughtsTokenCount") or 0)
    budget.charge(model, tin, tout)
    parts = (((data.get("candidates") or [{}])[0].get("content") or {}).get("parts")) or []
    text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
    try:
        out = json.loads(text)
    except ValueError:
        m = re.search(r"\[.*\]", text, re.S)
        out = json.loads(m.group(0)) if m else []
    return out if isinstance(out, list) else []


def generate(conn: sqlite3.Connection, cap_usd: float, per_lane: int | None = None) -> dict:
    cfg = config()["llm"]
    key = vertex_key()
    if not key:
        return {"cards": 0, "spent": 0.0, "note": "VERTEX_API_KEY not set — cards skipped"}
    model = cfg["model"]
    budget = Budget(cap_usd, cfg["prices_per_million"])
    cands = pick_candidates(conn, per_lane or cfg["cards_per_lane"])
    by_id = {c["id"]: c for c in cands}
    size = int(cfg.get("batch_size", 6))
    made, errors, stopped = 0, 0, ""
    with httpx.Client(timeout=90) as client:
        for i in range(0, len(cands), size):
            batch = cands[i:i + size]
            before = budget.spent
            try:
                cards = _call(client, key, model, batch, budget, cfg.get("thinking", "minimal"))
            except BudgetExceeded as exc:
                stopped = str(exc)
                break
            except Exception as exc:
                errors += 1
                log.warning("batch failed: %s", type(exc).__name__)
                continue
            share = (budget.spent - before) / max(1, len(cards))
            for card in cards:
                iid = card.get("id")
                if iid not in by_id:
                    continue
                title = (card.get("title_en") or "").strip()[:120]
                if len(title) < 8:
                    continue
                fields = [HYPE.sub("", (card.get(k) or "").strip())[:400] for k in ("summary_en", "takeaway_en")]
                conn.execute(
                    """INSERT OR REPLACE INTO en_cards(item_id,title_en,summary_en,takeaway_en,practical,model,cost_usd,created_at)
                       VALUES(?,?,?,?,?,?,?,?)""",
                    (iid, title, fields[0], fields[1], 1 if card.get("practical") else 0, model, round(share, 6), utcnow()))
                made += 1
            conn.commit()
    return {"candidates": len(cands), "cards": made, "errors": errors, "spent": round(budget.spent, 5), "stopped": stopped}
