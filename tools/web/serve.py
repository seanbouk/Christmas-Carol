"""The game's itch.io page: the Saturn disc in EmulatorJS (its Yabause core, which needs no BIOS), from its CDN.

    python tools/web/serve.py            # builds build/web, serves it on http://127.0.0.1:8765 and opens it
    python tools/web/serve.py --zip      # ... and zips it for itch: build/web-itch/christmas-carol-itch.zip
    python tools/web/serve.py --shots    # or: headless Chrome, screenshots to build/web/shots (Playwright)

Puts tools/web/index.html (the disc's name and ?v=<commit> stamped in), tools/web/assets and
build/saturn/level.iso (build it first) into build/web (git-ignored). The page maps the keyboard itself,
two keys to each pad button (see KEYS in index.html).
"""
import functools
import http.server
import os
import shutil
import subprocess
import sys
import threading
import time
import webbrowser
import zipfile

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
SRC = os.path.join(ROOT, "tools", "web")
WEB = os.path.join(ROOT, "build", "web")
DISC = "christmas-carol.iso"
PORT = int(os.environ.get("CAROL_WEB_PORT", 8765))   # another port when one is already serving


def stamp():
    try:
        v = subprocess.check_output(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, text=True).strip()
        if subprocess.run(["git", "diff", "--quiet"], cwd=ROOT).returncode:
            v += "-dirty"
    except (OSError, subprocess.CalledProcessError):
        v = "dev"
    return f"{v}.{int(os.path.getmtime(os.path.join(ROOT, 'build', 'saturn', 'level.iso')))}"


def build():
    os.makedirs(WEB, exist_ok=True)
    for f in os.listdir(WEB):            # emptied, not removed (a shell may be sitting in it)
        full = os.path.join(WEB, f)
        shutil.rmtree(full) if os.path.isdir(full) else os.remove(full)
    shutil.copytree(os.path.join(SRC, "assets"), os.path.join(WEB, "assets"))
    html = open(os.path.join(SRC, "index.html"), encoding="utf-8").read()
    html = html.replace("__DISC_FILE__", DISC).replace("__DISC__", f"{DISC}?v={stamp()}")
    open(os.path.join(WEB, "index.html"), "w", encoding="utf-8", newline="\n").write(html)
    shutil.copy(os.path.join(ROOT, "build", "saturn", "level.iso"), os.path.join(WEB, DISC))


def zip_for_itch():
    out = os.path.join(ROOT, "build", "web-itch")
    os.makedirs(out, exist_ok=True)
    path = os.path.join(out, "christmas-carol-itch.zip")
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for d, _, files in os.walk(WEB):
            for f in files:
                full = os.path.join(d, f)
                rel = os.path.relpath(full, WEB).replace(os.sep, "/")
                if not rel.startswith("shots/"):
                    z.write(full, rel)
    print(f"itch zip: {path} ({os.path.getsize(path) / 1e6:.1f} MB)")


def serve():
    class Quiet(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def end_headers(self):
            self.send_header("Cache-Control", "no-store")
            super().end_headers()
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", PORT), functools.partial(Quiet, directory=WEB))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def shots():
    from playwright.sync_api import sync_playwright
    out = os.path.join(WEB, "shots")
    os.makedirs(out, exist_ok=True)
    with sync_playwright() as p:
        b = p.chromium.launch(channel="chrome", headless=True, args=["--autoplay-policy=no-user-gesture-required"])
        pg = b.new_page(viewport={"width": 1100, "height": 1900})
        pg.on("console", lambda m: m.type == "error" and print("console:", m.text))
        pg.goto(f"http://127.0.0.1:{PORT}/index.html")
        pg.wait_for_selector(".ejs_start_button", timeout=60000)
        pg.click(".ejs_start_button")
        t0 = time.time()
        for i, (t, key) in enumerate([(8, None), (25, None), (35, "Enter"), (50, None), (58, "KeyW"), (62, "Numpad6")]):
            while time.time() - t0 < t:
                time.sleep(0.2)
            if key == "Enter":
                for _ in range(3):
                    pg.keyboard.down(key); time.sleep(0.15); pg.keyboard.up(key); time.sleep(0.5)
            elif key:
                pg.keyboard.down(key); time.sleep(2.0)
            pg.screenshot(path=os.path.join(out, f"{i}_{t}s.png"), full_page=True)
            if key and key != "Enter":
                pg.keyboard.up(key)
            n = pg.evaluate("window.EJS_emulator && EJS_emulator.gameManager ? EJS_emulator.gameManager.getFrameNum() : 0")
            print(f"{t:3d} s: {n} frames ({n / max(1e-6, time.time() - t0):.0f} a second, of the Saturn's 60)")
        b.close()


if __name__ == "__main__":
    build()
    if "--zip" in sys.argv:
        zip_for_itch()
    serve()
    if "--shots" in sys.argv:
        shots()
    else:
        webbrowser.open(f"http://127.0.0.1:{PORT}/index.html")
        print(f"serving {WEB} on http://127.0.0.1:{PORT}/ (Ctrl+C to stop)")
        while True:
            time.sleep(1)
