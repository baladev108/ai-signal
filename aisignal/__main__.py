"""CLI: python -m aisignal <command>

  sync       load sources/sources.csv into the database
  seed       copy recent items from a legacy archive (read-only): --legacy-db PATH
  fetch      fetch RSS/Atom/GitHub-release feeds (direct, free) + changelog/blog pages via Nimble Extract
  classify   route items into lanes and rank them
  cards      write English cards (hard USD cap): --cap 0.05
  export     write the static site into site/
  daily      sync + fetch [+ seed] + classify + cards (max_daily_usd) + export
"""
from __future__ import annotations

import argparse
import json
import logging
import os

from aisignal import cards, db, export_static, ingest, lanes, nimble, registry
from aisignal.config import config


def main() -> None:
    ap = argparse.ArgumentParser(prog="aisignal")
    ap.add_argument("cmd", choices=["sync", "seed", "fetch", "classify", "cards", "export", "daily"])
    ap.add_argument("--legacy-db", default=os.environ.get("AISIGNAL_LEGACY_DB"))
    ap.add_argument("--cap", type=float)
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    for noisy in ("httpx", "httpcore"):   # request URLs can carry API keys (Vertex ?key=) — never log them
        logging.getLogger(noisy).setLevel(logging.WARNING)
    cfg = config()
    with db.session() as conn:
        out: dict = {}
        if args.cmd in {"sync", "daily"}:
            db.sync_sources(conn, registry.read())
        if args.cmd == "seed" or (args.cmd == "daily" and args.legacy_db):
            out["seeded"] = ingest.seed_from_legacy(conn, args.legacy_db, cfg["site"]["window_days"])
        if args.cmd in {"fetch", "daily"}:
            out["fetch"] = ingest.fetch_feeds(conn, cfg["site"]["window_days"])
            out["nimble"] = nimble.fetch_pages(conn, cfg["site"]["window_days"], cfg.get("nimble", {}).get("max_calls_per_run", 60))
        if args.cmd in {"classify", "daily"}:
            out["lanes"] = lanes.classify_all(conn, cfg["site"]["window_days"])
        if args.cmd in {"cards", "daily"}:
            run = db.start_run(conn, args.cmd)
            res = cards.generate(conn, args.cap or cfg["budget"]["max_daily_usd"])
            db.finish_run(conn, run, cards=res.get("cards", 0), cost_usd=res.get("spent", 0))
            out["cards"] = res
        if args.cmd in {"export", "daily"}:
            out["export"] = export_static.export(conn)
        print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
