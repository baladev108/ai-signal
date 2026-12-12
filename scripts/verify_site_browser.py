"""Headless-Chrome smoke test of the built site/ (Playwright + system Chrome). Dev tool, not a runtime dependency.

Usage: python3 scripts/verify_site_browser.py [BASE_URL]   (default: serve ./site on a local port)
Checks per page and viewport: no console errors / failed requests, no horizontal overflow, Customize panel,
Official/Unofficial filter, nav fits, SW registers. Writes screenshots to reviews/after_live/.
"""
import http.server
import json
import socketserver
import sys
import threading
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
SHOTS = ROOT / "reviews" / "after_live"
PAGES = ["/", "/radar/", "/builders/", "/gtm/", "/playbooks/", "/methodology/", "/privacy/"]
VIEWS = {"desktop": dict(viewport={"width": 1280, "height": 900}, device_scale_factor=1),
         "mobile": dict(viewport={"width": 390, "height": 844}, device_scale_factor=2, is_mobile=True, has_touch=True)}


def serve() -> tuple[str, socketserver.TCPServer]:
    class H(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *a, **k):
            super().__init__(*a, directory=str(ROOT / "site"), **k)

        def log_message(self, *a):
            pass

    srv = socketserver.TCPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return f"http://localhost:{srv.server_address[1]}", srv


def main() -> int:
    base, srv = (sys.argv[1].rstrip("/"), None) if len(sys.argv) > 1 else serve()
    SHOTS.mkdir(parents=True, exist_ok=True)
    problems, report = [], []
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome", args=["--no-sandbox"])
        for vname, opts in VIEWS.items():
            ctx = browser.new_context(**opts, service_workers="allow")
            for path in PAGES:
                page = ctx.new_page()
                errs = []
                page.on("console", lambda m, errs=errs: errs.append(f"console.{m.type}: {m.text}") if m.type in ("error", "warning") else None)
                page.on("pageerror", lambda e, errs=errs: errs.append(f"pageerror: {e}"))
                page.on("requestfailed", lambda r, errs=errs: errs.append(f"requestfailed: {r.url}"))
                page.on("response", lambda r, errs=errs: errs.append(f"http {r.status}: {r.url}") if r.status >= 400 else None)
                page.goto(base + path, wait_until="networkidle")
                page.wait_for_timeout(300)
                m = page.evaluate("""() => ({sw: document.documentElement.scrollWidth, iw: innerWidth,
                    nav: (() => { const n = document.querySelector('.nav'); return n ? {sw: n.scrollWidth, cw: n.clientWidth} : null })(),
                    cards: document.querySelectorAll('.card:not([hidden])').length,
                    header: document.querySelector('.top').getBoundingClientRect().height,
                    pills: [...document.querySelectorAll('.card')].filter(c => getComputedStyle(c).borderLeftWidth !== '0px' || getComputedStyle(c).borderTopWidth !== '0px').length})""")
                row = {"view": vname, "path": path, **m, "errors": errs}
                if m["sw"] > m["iw"]:
                    problems.append(f"{vname} {path}: horizontal overflow {m['sw']}>{m['iw']}")
                if m["nav"] and m["nav"]["sw"] > m["nav"]["cw"] + 1:
                    problems.append(f"{vname} {path}: nav clipped {m['nav']}")
                if m["pills"]:
                    problems.append(f"{vname} {path}: {m['pills']} cards still have borders")
                if abs(m["header"] - 56) > 1:
                    problems.append(f"{vname} {path}: header height {m['header']}")
                for e in errs:
                    problems.append(f"{vname} {path}: {e}")
                name = {"/": "brief"}.get(path, path.strip("/"))
                page.screenshot(path=str(SHOTS / f"{name}_{vname}.png"))
                report.append(row)
                page.close()
            # interactive checks
            pg = ctx.new_page()
            pg.goto(base + "/", wait_until="networkidle")
            pg.evaluate("localStorage.clear()")
            pg.reload(wait_until="networkidle")
            assert pg.locator("#customize-panel").is_hidden(), "panel should start closed"
            pg.click(".customize")
            if not pg.locator("#customize-panel").is_visible() or pg.get_attribute(".customize", "aria-expanded") != "true":
                problems.append(f"{vname}: Customize did not open")
            pg.screenshot(path=str(SHOTS / f"brief_customize_{vname}.png"))
            pg.click("[data-lane-pill=playbooks]")
            if pg.locator('[data-sec="playbooks"]').is_visible():
                problems.append(f"{vname}: lane toggle did not hide Playbooks")
            pg.click("[data-lane-pill=playbooks]")
            pg.click(".customize")
            if pg.locator("#customize-panel").is_visible():
                problems.append(f"{vname}: Customize did not close")
            for kind in ("official", "unofficial"):
                pg.click(f'[data-group="source"] [data-v="{kind}"]')
                total = pg.locator(".lane-sec .card:not([hidden])").count()
                wrong = pg.locator(f'.lane-sec .card:not([hidden]):not([data-kind="{kind}"])').count()
                if total == 0 or wrong:
                    problems.append(f"{vname}: brief {kind} filter total={total} wrong={wrong}")
                report.append({"view": vname, "check": f"brief {kind}", "visible": total})
            pg.click('[data-group="source"] [data-v="all"]')
            # Save + hide + persistence
            first = pg.locator(".lane-sec .card").first
            cid = first.get_attribute("data-id")
            first.locator(".save").click()
            pg.click(".saved-toggle")
            if pg.locator(".saved-list .card").count() != 1:
                problems.append(f"{vname}: saved list != 1")
            pg.click(".saved-toggle")
            first.locator(".hide").click()
            if first.is_visible():
                problems.append(f"{vname}: hide failed")
            pg.reload(wait_until="networkidle")
            if pg.locator(f'.card[data-id="{cid}"]').first.is_visible():
                problems.append(f"{vname}: hidden state not persisted")
            # URL params
            pg.goto(base + "/?lanes=gtm&source=official", wait_until="networkidle")
            vis = pg.locator(".lane-sec:visible").count()
            if vis != 1 or pg.locator('.lane-sec:visible .card:not([hidden])[data-kind="unofficial"]').count():
                problems.append(f"{vname}: ?lanes=gtm&source=official gave {vis} sections")
            # lane page filters
            pg.evaluate("localStorage.clear()")
            pg.goto(base + "/gtm/", wait_until="networkidle")
            for kind in ("official", "unofficial"):
                pg.click(f'[data-group="source"] [data-v="{kind}"]')
                total = pg.locator("main > .list .card:not([hidden])").count()
                wrong = pg.locator(f'main > .list .card:not([hidden]):not([data-kind="{kind}"])').count()
                if total == 0 or wrong:
                    problems.append(f"{vname}: gtm {kind} filter total={total} wrong={wrong}")
                report.append({"view": vname, "check": f"gtm {kind}", "visible": total})
            pg.click('[data-group="source"] [data-v="all"]')
            pg.click('[data-group="topic"] [data-v="crm"]')
            n = pg.locator("main > .list .card:not([hidden])").count()
            if n == 0 or pg.locator('main > .list .card:not([hidden]):not([data-topic="crm"])').count():
                problems.append(f"{vname}: gtm crm topic filter n={n}")
            pg.fill(".q", "zzzzqqqq")
            pg.wait_for_timeout(200)
            if not pg.locator(".empty").is_visible():
                problems.append(f"{vname}: empty state missing")
            sw = pg.evaluate("navigator.serviceWorker.getRegistration().then(r => !!r)")
            report.append({"view": vname, "check": "service worker registered", "ok": sw})
            if not sw:
                problems.append(f"{vname}: service worker not registered")
            if vname == "desktop":  # offline reading
                pg.goto(base + "/gtm/", wait_until="networkidle")
                pg.evaluate("navigator.serviceWorker.ready.then(() => 1)")
                pg.wait_for_timeout(800)
                pg.reload(wait_until="networkidle")  # now controlled by SW
                ctx.set_offline(True)
                try:
                    pg.goto(base + "/gtm/", wait_until="domcontentloaded")
                    ok = pg.locator("main > .list .card").count() > 5
                except Exception as e:  # noqa: BLE001
                    ok = False
                    problems.append(f"offline /gtm/ failed: {e}")
                if not ok:
                    problems.append("offline /gtm/ shows no cards")
                report.append({"view": vname, "check": "offline gtm", "ok": ok})
                ctx.set_offline(False)
            ctx.close()
        browser.close()
    if srv:
        srv.shutdown()
    print(json.dumps(report, indent=1)[:6000])
    print("PROBLEMS:", len(problems))
    for x in problems:
        print(" -", x)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
