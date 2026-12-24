"""Quick look: quick.py OUT.png [hash] [w] [h] [lang] [js]   Chrome picture of the local site, with console errors."""
import functools
import http.server
import sys
import threading
from pathlib import Path

from playwright.sync_api import sync_playwright

a = sys.argv[1:] + [""] * 6
H = type("Q", (http.server.SimpleHTTPRequestHandler,), {"log_message": lambda *_: None})
srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(H, directory=str(Path(__file__).parent.parent / "docs")))
threading.Thread(target=srv.serve_forever, daemon=True).start()
with sync_playwright() as pw:
    b = pw.chromium.launch(channel="chrome")
    w, h = int(a[2] or 390), int(a[3] or 844)
    p = b.new_context(viewport={"width": w, "height": h}, device_scale_factor=2 if w < 900 else 1, locale=a[4] or "de-DE", has_touch=w < 900).new_page()
    p.on("console", lambda m: print(m.type, m.text[:200]) if m.type in ("error", "warning") else None)
    p.on("pageerror", lambda e: print("pageerror", e))
    p.goto(f"http://127.0.0.1:{srv.server_port}/{a[1]}")
    p.wait_for_function("window.__app && __app.codes", timeout=25000)
    p.wait_for_timeout(2500)
    if a[5]:
        print(p.evaluate(a[5]))
        p.wait_for_timeout(2500)
    p.screenshot(path=a[0])
    b.close()
