"""Profile-less lane classification + ranking (deterministic, no LLM, $0).

Lanes: radar (AI Radar & Releases), builders (Builders & Vibe Coding), gtm (GTM, Sales & Voice AI),
playbooks (Community Playbooks). The combined Today's Brief is assembled at export time.
"""
from __future__ import annotations

import json
import math
import re
import sqlite3
from datetime import datetime, timedelta, timezone

LANES = ["radar", "builders", "gtm", "playbooks"]
LANE_LABEL = {"radar": "AI Radar & Releases", "builders": "Builders & Vibe Coding",
              "gtm": "GTM, Sales & Voice AI", "playbooks": "Community Playbooks"}
LANE_SHORT = {"radar": "Radar", "builders": "Builders", "gtm": "GTM & Sales", "playbooks": "Playbooks"}
OFFICIAL_PLATFORMS = {"official", "github"}

AI = re.compile(
    r"(\bai\b|a\.i\.|artificial intelligence|\bagents?\b|agentic|\bgpt|chatgpt|openai|\bllms?\b|claude|anthropic|gemini|grok|"
    r"\bxai\b|deepseek|qwen|llama|mistral|copilot|cursor|codex|automat|n8n|zapier|machine learning|chatbot|\bmcp\b|"
    r"voice ai|neural|model|prompt|rag\b|embedding|inference|fine-?tun|transformer|diffusion|"
    r"人工智能|大模型|模型|智能体|生成AI|エージェント|生成ai)", re.I)

# ---- radar -----------------------------------------------------------------------------------
LAUNCH = re.compile(
    r"(launch|introduc|announc|releas|now (?:available|live|in)|general availability|\bga\b|\bbeta\b|preview|"
    r"\bv?\d+\.\d+(?:\.\d+)?\b|new model|update|changelog|pricing|price|rate limits?|deprecat|api|open[- ]?source|weights|"
    r"发布|推出|上线|リリース|公開)", re.I)
MAJOR = re.compile(
    r"(openai|chatgpt|gpt-?\d|o\d\b|sora|codex|anthropic|claude|google|gemini|deepmind|veo|imagen|xai|grok|meta ai|llama|"
    r"mistral|deepseek|qwen|kimi|moonshot|perplexity|nvidia|hugging ?face|cursor|github copilot|microsoft|apple intelligence|"
    r"amazon|bedrock|nova|cohere|elevenlabs|midjourney|runway|ollama)", re.I)

# ---- builders ----------------------------------------------------------------------------------
BUILD_TOPICS = {
    "coding": re.compile(
        r"(coding agents?|ai coding|claude code|cursor|codex|copilot|windsurf|\bcline\b|roo ?code|\baider\b|opencode|"
        r"gemini cli|antigravity|vibe[- ]?cod\w*|devin|lovable|bolt\.new|\bv0\b|replit|jules|kiro|zed\b|\bide\b|"
        r"claude\.md|agents\.md|subagents?|slash commands?|code review|pull requests?|refactor|"
        r"コーディング|编程)", re.I),
    "agents": re.compile(
        r"(agents? sdk|agent framework|langgraph|langchain|crewai|pydantic ?ai|\badk\b|autogen|multi[- ]agent|"
        r"tool calling|function calling|browser[- ]use|computer use|agent skills|\bskills\b|workflow automation|n8n|"
        r"ai sdk|structured outputs?|agentic workflows?)", re.I),
    "mcp": re.compile(r"(\bmcp\b|model context protocol|mcp servers?)", re.I),
    "evals": re.compile(
        r"(\bevals?\b|evaluation|benchmark|\brag\b|retrieval|context engineering|prompt engineering|prompt caching|"
        r"observability|tracing|guardrails|hallucinat|fine-?tun\w*|embeddings?)", re.I),
    "local": re.compile(
        r"(ollama|llama\.cpp|\bvllm\b|\bgguf\b|lm studio|local (?:models?|llms?|inference)|run(?:ning)? locally|"
        r"quantiz\w*|\bmlx\b|on-device|open[- ]weights?)", re.I),
}
BUILD_TOPIC_LABEL = {"coding": "Coding agents", "agents": "Agent frameworks", "mcp": "MCP",
                     "evals": "Evals & context", "local": "Local models"}

# ---- gtm (port of the B2B outreach logic, English-only) -------------------------------------------
GTM_TOPICS = {
    "outreach": re.compile(
        r"(cold[ -]?e?mail|outreach|outbound|sequenc|deliverab|inbox placement|warm[- ]?up|smartlead|instantly|lemlist|"
        r"woodpecker|reply\.io|saleshandy|mailshake|heyreach|expandi|la growth machine|linkedin (?:outreach|automation|dm|message)|"
        r"personali[sz]|follow[- ]?ups?\b|reply rate|open rate|spam|mailbox|sending domain|email campaign|multichannel|"
        r"ai sdr|\bsdrs?\b|\bbdrs?\b)", re.I),
    "leads": re.compile(
        r"(lead[- ]?gen|leads?\b|prospect|enrich|\bclay\b|claygent|apollo|lusha|cognism|hunter\.io|zoominfo|email finder|"
        r"find(?:ing)? emails?|\bicp\b|intent data|buying signals?|signal[- ]based|lead lists?|b2b data|waterfall|gtm engineer)", re.I),
    "calls": re.compile(
        r"(cold[ -]?call|calling|dialer|voice (?:agent|ai|bot)s?|ai (?:caller|calls?|receptionist)|phone (?:agent|call)s?|"
        r"\bvapi\b|retell|\bbland\b|call cent(?:er|re)|outbound calls?|conversational ai|speech[- ]to[- ]speech|"
        r"text[- ]to[- ]speech|elevenlabs|telnyx|twilio)", re.I),
    "crm": re.compile(
        r"(\bcrm\b|pipeline|hubspot|salesforce|pipedrive|attio|close crm|zoho crm|gohighlevel|\bghl\b|deal stages?|"
        r"\bdeals?\b|forecast|revops|agentforce|breeze|sales ops|lead scoring)", re.I),
}
GTM_TOPIC_LABEL = {"outreach": "Outreach & email", "leads": "Lead gen & data", "calls": "Voice & calling",
                   "crm": "CRM & pipeline"}
GTM_STRICT = re.compile(
    r"(cold[ -]?e?mails?|b2b (?:outreach|sales|lead)|sales outreach|outbound (?:sales|prospecting|campaign|calls?)|"
    r"lead[- ]?gen(?:eration)?|prospecting|ai sdrs?|\bsdrs?\b|\bbdrs?\b|sales (?:agent|automation|pipeline|calls?|team|rep)s?|"
    r"deliverability|\bclay\b|claygent|apollo\.io|instantly\.ai|smartlead|lemlist|heyreach|gtm engineer\w*|"
    r"go[- ]to[- ]market|cold[ -]?call\w*|ai (?:caller|cold call|receptionist|phone agent)s?|voice agents?|outbound voice|"
    r"\bcrm\b|hubspot|salesforce|pipedrive|attio|gohighlevel|agentforce|sales pipeline|deal pipeline|lead scoring)", re.I)
ACCOUNTING = re.compile(
    r"(bookkeep\w*|accounting|accountants?|\btax(?:es)?\b|payroll|quickbooks|\bxero\b|vat return|ledger|"
    r"accounts (?:payable|receivable)|reconcil\w*)", re.I)
ACCOUNTING_SOFT = re.compile(r"(invoic\w*|billing|expense reports?)", re.I)
SALES_CONTEXT = re.compile(r"(\bcrm\b|hubspot|gohighlevel|\bghl\b|salesforce|pipedrive|pipeline|lead|deal|follow[- ]?up|outreach)", re.I)

# ---- shared noise filters --------------------------------------------------------------------------
HIRING = re.compile(
    r"(\[(?:for hire|hiring)\]|\bfor hire\b|we'?re hiring|job (?:opening|offer)|looking for (?:a )?(?:job|work|cofounder|co-founder)|"
    r"\b(?:engineering|sdr|bdr|gtm) role\b|\bremote jobs?\b)", re.I)
CHATTER = re.compile(
    r"(\bweekly\b.{0,20}\bthread\b|megathread|\brant\b|looking to (?:purchase|buy)|\bsub[- ]?accounts?\b.{0,30}\b(?:sale|cheap|buy)|"
    r"\bnot loading\b|website issue|\bis (?:\w+ )?down\b|giveaway|promo code|\d+% off|discount code|\bairdrop\b|\bcrypto\b|"
    r"\bmemecoin\b|\bshitpost)", re.I)

# ---- playbooks -----------------------------------------------------------------------------------
PRACTICAL = re.compile(
    r"(how (?:i|we|to)\b|workflow|my (?:setup|stack|process)|\btips?\b|\bguide\b|tutorial|playbook|template|prompts?\b|"
    r"lessons?|learned|step[- ]by[- ]step|i built|we built|built a|automat\w+|\bhacks?\b|tricks?|case study|here'?s how|"
    r"i use|using .{1,40} to|cheat ?sheet|checklist|best practices|what worked|from scratch|in production|setup|"
    r"CLAUDE\.md|agents\.md|技巧|教程|実践|使い方|まとめ)", re.I)
NEWSY = re.compile(r"(raises \$|funding round|series [abc]\b|acquires|acquisition|stock|earnings|lawsuit|sues\b)", re.I)
COMPLAINT = re.compile(r"(\?\s*$|\bwhy (?:is|does|did)\b|anyone else|frustrat|nerfed|lost? its soul|satire|\bbad\b|suspension|urgent|scam|worst)", re.I)
LOW_SIGNAL = re.compile(r"(price change:|nightly|-alpha|-rc\.?\d|canary|\bdev\d|^release v?[\d.]+$|uncensored|^how .{2,40} (?:lifted|cut|boosted|grew|scaled|transformed))", re.I)
COMMUNITY_PLATFORMS = {"reddit", "hn", "forum", "x", "youtube", "podcast", "newsletter", "blog", "aggregator"}


def parse_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def engagement(raw: str | None) -> float:
    try:
        e = json.loads(raw or "{}")
    except ValueError:
        return 0.0
    pts = float(e.get("score") or e.get("points") or e.get("likes") or 0)
    pts += 0.5 * float(e.get("comments") or 0) + 2 * float(e.get("reposts") or 0)
    return pts


def recency(dt: datetime | None, now: datetime, half_life_days: float = 3.0) -> float:
    if not dt:
        return 0.3
    age = max(0.0, (now - dt).total_seconds() / 86400)
    return 0.5 ** (age / half_life_days)


def classify_item(item: dict, src: dict) -> dict[str, tuple[str, float]]:
    """Return {lane: (topic, base_score)} for one item. Empty dict = not shown anywhere."""
    title = item["title"] or ""
    body = (item["snippet"] or item["text"] or "")[:1500]
    hay = f"{title}\n{body}"
    src_lanes = set((src["lanes"] or "").split(","))
    platform = item["platform"] or ""
    official = platform in OFFICIAL_PLATFORMS or bool(src["official"])
    quality = int(src["quality"] or 3)
    eng = engagement(item["engagement_json"])
    eng_bonus = 6 * math.log10(1 + eng)
    ai = bool(AI.search(hay))
    if HIRING.search(title) or CHATTER.search(title) or len(title) < 8:
        return {}
    out: dict[str, tuple[str, float]] = {}

    # radar
    if official and (ai or "builders" in src_lanes and "gtm" not in src_lanes):
        is_gtm_vendor = "gtm" in src_lanes and "builders" not in src_lanes
        if not is_gtm_vendor or (AI.search(title) and LAUNCH.search(title)):
            score = 40 + quality * 6 + (15 if LAUNCH.search(title) else 0) + (12 if MAJOR.search(title) else 0)
            if LOW_SIGNAL.search(title):
                score -= 40
            out["radar"] = ("official", score)
    elif platform in {"newsletter", "blog", "aggregator", "x"} and LAUNCH.search(title) and MAJOR.search(title):
        out["radar"] = ("press", 25 + quality * 4 + (8 if NEWSY.search(title) is None else 0) + eng_bonus)

    # builders
    hits = {k: len(rx.findall(hay)) for k, rx in BUILD_TOPICS.items()}
    topic = max(hits, key=hits.get)
    dedicated = "builders" in src_lanes and "gtm" not in src_lanes and platform == "github"
    if hits[topic] and (ai or dedicated) or dedicated:
        if not hits[topic]:
            topic = "agents"
        title_hit = any(rx.search(title) for rx in BUILD_TOPICS.values())
        score = 30 + quality * 5 + min(hits[topic], 4) * 5 + (15 if title_hit else 0) + eng_bonus
        if platform in COMMUNITY_PLATFORMS and PRACTICAL.search(title):
            score += 10
        if COMPLAINT.search(title):
            score -= 18
        if LOW_SIGNAL.search(title):
            score -= 25
        out["builders"] = (topic, score)

    # gtm
    if not ACCOUNTING.search(hay) and not (ACCOUNTING_SOFT.search(title) and not SALES_CONTEXT.search(hay)):
        ghits = {k: len(rx.findall(hay)) for k, rx in GTM_TOPICS.items()}
        gtopic = max(ghits, key=ghits.get)
        dedicated_gtm = "gtm" in src_lanes
        ok = (dedicated_gtm and ghits[gtopic] and (ai or official and GTM_STRICT.search(title))) or \
             (not dedicated_gtm and GTM_STRICT.search(hay) and ai)
        if ok:
            title_hit = bool(GTM_STRICT.search(title) or GTM_TOPICS[gtopic].search(title))
            score = 30 + quality * 5 + min(ghits[gtopic], 4) * 5 + (15 if title_hit else 0) + (8 if AI.search(title) else 0) + eng_bonus
            out["gtm"] = (gtopic, score)

    # playbooks
    practical_title = bool(PRACTICAL.search(title))
    if not official and platform in COMMUNITY_PLATFORMS and ai and not NEWSY.search(title) and \
            (practical_title or (PRACTICAL.search(body) and eng >= 50)):
        score = 25 + quality * 4 + (18 if PRACTICAL.search(title) else 0) + eng_bonus * 1.5
        if platform == "reddit" and eng < 15:
            score -= 12
        if COMPLAINT.search(title):
            score -= 20
        out["playbooks"] = (platform, score)
    return out


def classify_all(conn: sqlite3.Connection, days: int = 30) -> dict:
    now = datetime.now(timezone.utc)
    since = (now - timedelta(days=days)).isoformat()
    srcs = {r["id"]: dict(r) for r in conn.execute("SELECT * FROM sources WHERE enabled=1")}
    conn.execute("DELETE FROM item_lanes")
    counts = {lane: 0 for lane in LANES}
    rows = conn.execute("SELECT * FROM items WHERE published_at >= ?", (since,)).fetchall()
    for row in rows:
        item = dict(row)
        src = srcs.get(item["source_id"])
        if not src:
            continue
        rec = recency(parse_dt(item["published_at"]), now)
        for lane, (topic, base) in classify_item(item, src).items():
            conn.execute("INSERT INTO item_lanes(item_id,lane,topic,score) VALUES(?,?,?,?)",
                         (item["id"], lane, topic, round(base * (0.35 + 0.65 * rec), 3)))
            counts[lane] += 1
    conn.commit()
    return counts
