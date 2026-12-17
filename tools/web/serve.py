"""The Saturn disc in a browser: EmulatorJS (its Yabause core, which needs no BIOS), from its CDN.

    python tools/web/serve.py            # serves build/web on http://127.0.0.1:8765 and opens it
    python tools/web/serve.py --shots    # or: headless Chrome, screenshots to build/web/shots (Playwright)

Copies tools/web/index.html and build/saturn/level.iso (build it first) into build/web (git-ignored).
EmulatorJS's keys for the Saturn: arrows the pad, Enter START; its menu remaps them.
"""
import functools
import http.server
import os
import shutil
import sys
import threading
import time
import webbrowser

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
WEB = os.path.join(ROOT, "build", "web")
PORT = 8765


def serve():
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", PORT), functools.partial(
        http.server.SimpleHTTPRequestHandler, directory=WEB))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def shots():
    from playwright.sync_api import sync_playwright
    out = os.path.join(WEB, "shots")
    os.makedirs(out, exist_ok=True)
    with sync_playwright() as p:
        b = p.chromium.launch(channel="chrome", headless=True, args=["--autoplay-policy=no-user-gesture-required"])
        pg = b.new_page(viewport={"width": 980, "height": 740})
        pg.goto(f"http://127.0.0.1:{PORT}/index.html")
        t0 = time.time()
        for i, (t, key) in enumerate([(8, None), (20, None), (32, None), (40, "Enter"), (55, None), (70, None)]):
            while time.time() - t0 < t:
                time.sleep(0.2)
            if key:
                for _ in range(3):
                    pg.keyboard.down(key); time.sleep(0.15); pg.keyboard.up(key); time.sleep(0.5)
            pg.screenshot(path=os.path.join(out, f"{i}_{t}s.png"))
            n = pg.evaluate("window.EJS_emulator && EJS_emulator.gameManager ? EJS_emulator.gameManager.getFrameNum() : 0")
            print(f"{t:3d} s: {n} frames ({n / max(1e-6, time.time() - t0):.0f} a second, of the Saturn's 60)")
        b.close()


if __name__ == "__main__":
    os.makedirs(WEB, exist_ok=True)
    shutil.copy(os.path.join(ROOT, "tools", "web", "index.html"), WEB)
    shutil.copy(os.path.join(ROOT, "build", "saturn", "level.iso"), WEB)
    serve()
    if "--shots" in sys.argv:
        shots()
    else:
        webbrowser.open(f"http://127.0.0.1:{PORT}/index.html")
        print(f"serving {WEB} on http://127.0.0.1:{PORT}/ (Ctrl+C to stop)")
        while True:
            time.sleep(1)
