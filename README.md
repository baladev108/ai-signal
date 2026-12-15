# AI Signal

**Daily AI Radar, Builder Workflows & GTM Intel — filtered for signal, zero login.**

**Live app: [https://ai.volkovs.eu](https://ai.volkovs.eu)** · mirror: [ai-signal-feed.pages.dev](https://ai-signal-feed.pages.dev)

AI Signal is a privacy-first, zero-login AI news brief. A small daily pipeline collects
**246 curated official and community sources** (labs, changelogs, GitHub releases, coding-agent
communities, sales/GTM and voice-AI sources, Reddit, Hacker News, X, newsletters, YouTube),
routes every item into a lane, writes short English cards, and exports a fully static site:
HTML pages, JSON feeds, RSS and an installable PWA. No accounts, no cookies, no tracking.

## Features

- **Today's Brief** — top cross-lane highlights of the last 48 hours.
- **4 specialized lanes**
  | Lane | URL | What's inside |
  |---|---|---|
  | AI Radar & Releases | `/radar/` | Official model, API, pricing and tool launches, changelogs, GitHub releases |
  | Builders & Vibe Coding | `/builders/` | Coding agents, Cursor, Claude Code, Codex, MCP, agent SDKs, evals, local models |
  | GTM, Sales & Voice AI | `/gtm/` | AI for B2B outbound, lead gen, cold email, AI SDRs, voice/calling agents, CRM & pipeline |
  | Community Playbooks | `/playbooks/` | Practical workflows from Reddit, HN, X, forums, newsletters, YouTube |
- **Official vs Unofficial filter** on every feed page.
- **Personalization in `localStorage`** — pick your lanes, save and hide cards; choices stay in your browser.
- **Shareable URL presets** — lane and source filters are encoded in the URL (`?lanes=gtm&source=official`).
- **5 RSS feeds** — `/rss/all.xml` plus one per lane.
- **Public JSON feeds** — `/data/brief.json`, `/data/{radar,builders,gtm,playbooks}.json`.
- **Offline-ready PWA** — web manifest, icons and a service worker; install it on your home screen.
- **Apple-inspired minimalist editorial UI** — 56px glass header, 680px reading column, borderless cards, responsive down to small phones.

## Architecture

```
sources/sources.csv ──► registry sync ──► SQLite (data/public.db)
                                            │
                          RSS/Atom/GitHub ──┤ ingest
                                            ▼
                                   lane routing + ranking   (deterministic, no LLM)
                                            ▼
                              optional LLM card synthesis    (hard daily USD cap)
                                            ▼
                     static export: HTML + JSON + RSS + manifest + sw.js
                                            ▼
                           Cloudflare Pages  (≈ $0 / month)
```

- The LLM runs **only during the daily build**, never per reader, so hosting cost does not grow with traffic.
  Without an LLM key, cards are skipped and items fall back to their original headline plus a short excerpt.
- Readers never trigger a server call to a third party: system font stack, inline SVG logo, strict CSP in `_headers`.
- Cards are short summaries whose headline links to the original; full source text is never republished.

## Project layout

```
config.yaml                 brand, base URL, budget caps, model
sources/sources.csv         curated source registry (lanes, official flag, verification status)
aisignal/
  registry.py               registry loader / builder + HTTP verification
  db.py                     SQLite store (data/ — git-ignored)
  ingest.py                 RSS/Atom/GitHub-release fetcher
  lanes.py                  deterministic lane routing + ranking
  cards.py                  optional English cards via a capped LLM budget
  export_static.py          HTML pages, RSS 2.0, JSON, sitemap, headers, PWA files → site/
  assets/                   style.css, app.js
  icons/                    PWA icons
  sw.js.tpl                 service-worker template
scripts/
  make_icons.py             regenerate PWA icons (needs Pillow)
  verify_site_browser.py    headless-Chrome smoke test (needs Playwright)
  build_pages_upload.py     build a Cloudflare Pages Direct Upload snippet (no credentials)
tests/test_public_site.py   pytest quality gate for the exported site
```

## Quickstart

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt

python -m aisignal sync      # load sources/sources.csv into data/public.db
python -m aisignal fetch     # fetch feeds
python -m aisignal classify  # route items into lanes
python -m aisignal cards     # optional: English cards (needs VERTEX_API_KEY; skipped otherwise)
python -m aisignal.export_static   # or: python -m aisignal export  → site/

python -m http.server -d site 8080  # local preview at http://localhost:8080
pytest                               # checks the exported site/
```

Or run everything in one go: `python -m aisignal daily`.

Optional environment variables:

| Variable | Purpose |
|---|---|
| `VERTEX_API_KEY` | Enables LLM card synthesis (read from the environment or a git-ignored `.env`; never logged) |
| `AISIGNAL_CONFIG` | Alternative config file path |
| `AISIGNAL_DB` | Alternative SQLite database path |
| `CLOUDFLARE_ACCOUNT_ID` | Your Cloudflare account, only needed for manual deploys |

## Deploy

```bash
npx wrangler pages deploy site --project-name ai-signal-feed --branch main
```

Set `site.base_url` in `config.yaml` to your own domain before exporting (used for canonical URLs, RSS and the sitemap).

## Sources & opt-out

See the [methodology page](https://ai.volkovs.eu/methodology/). Publishers can request removal by opening an issue;
the source is then dropped from `sources/sources.csv` on the next build.

## License

[MIT](LICENSE)

## Automation (GitHub Actions)

`.github/workflows/refresh.yml` runs twice a day (05:00 and 17:00 UTC) and on demand: it restores `data/public.db` from the
`data` branch, fetches RSS/Atom/GitHub-release feeds directly and changelog/blog pages through the
[Nimble Extract API](https://docs.nimbleway.com/nimble-sdk/web-tools/extract/quickstart) (cheapest call: plain HTTP driver, markdown, no rendering,
at most 60 calls per run), writes English cards with Vertex AI under a hard USD cap, rebuilds the static site, runs the tests,
saves the database back to the `data` branch (one force-pushed commit, no history growth) and deploys to Cloudflare Pages.

Repository secrets (Settings → Secrets and variables → Actions): `NIMBLE_API_KEY`, `VERTEX_API_KEY`, `CLOUDFLARE_API_TOKEN` (Account → Cloudflare Pages → Edit).
