"""Take the README screenshot of the running app (used by .github/workflows/screenshot.yml).

    pip install playwright && python -m playwright install chromium
    python tools/screenshot.py docs/screenshot.png

Starts app.py on a free port, opens it in headless Chromium, loads ITP 120 with two profiles held for
comparison, and saves a PNG.
"""
from __future__ import annotations

import socket
import subprocess
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
OUT = Path(sys.argv[1] if len(sys.argv) > 1 else ROOT / "docs" / "screenshot.png")
INSTRUMENT = "itp120"
W, H = 1600, 900


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def pick_profiles() -> list[int]:
    """The first profile plus a full-depth one from mid-deployment (some casts start well below the surface)."""
    sys.path.insert(0, str(ROOT))
    import numpy as np
    import itp_data  # the server process has already downloaded and cached the instrument

    d = itp_data.load_itp(INSTRUMENT)
    n = len(d.time)
    surface = np.isfinite(d.salt[:15]).any(0) & np.isfinite(d.salt[300:400]).any(0)
    mid = next(j for j in list(range(n // 2, n)) + list(range(n // 2)) if surface[j])
    return [int(next(j for j in range(n) if surface[j])), int(mid)]


def main():
    port = free_port()
    code = (f"import app; app.app.run(port={port}, debug=False)")
    server = subprocess.Popen([sys.executable, "-c", code], cwd=ROOT)
    try:
        t0 = time.time()
        while time.time() - t0 < 120:
            with socket.socket() as s:
                if s.connect_ex(("127.0.0.1", port)) == 0:
                    break
            time.sleep(0.5)
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            page = browser.new_page(viewport={"width": W, "height": H}, device_scale_factor=1.5,
                                    color_scheme="dark")
            page.goto(f"http://127.0.0.1:{port}/", wait_until="networkidle")
            page.wait_for_function("() => window.dash_clientside && window.dash_clientside.set_props")
            page.evaluate(f"window.dash_clientside.set_props('itp', {{value: '{INSTRUMENT}'}})")
            # First load downloads the ITP from WHOI and computes TEOS-10 fields: allow a few minutes
            page.wait_for_function(
                "() => { const g = document.querySelector('#sections .js-plotly-plot');"
                " return g && g.data && g.data.length > 1; }", timeout=300_000)
            profiles = pick_profiles()
            page.evaluate("window.dash_clientside.set_props('hold', {value: ['hold']})")
            page.wait_for_timeout(500)
            page.evaluate(f"window.dash_clientside.set_props('sel', {{data: {profiles}}})")
            page.wait_for_function(
                "() => { const g = document.querySelector('#profiles .js-plotly-plot');"
                f" return g && g.data && g.data.length >= {len(profiles)}; }}", timeout=120_000)
            page.wait_for_timeout(3000)  # let every panel finish drawing
            OUT.parent.mkdir(parents=True, exist_ok=True)
            page.screenshot(path=str(OUT))
            browser.close()
        print(f"saved {OUT}")
    finally:
        server.terminate()


if __name__ == "__main__":
    main()
