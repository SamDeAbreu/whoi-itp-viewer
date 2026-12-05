"""Desktop launcher: runs the ITP Viewer in its own native window instead of a browser tab.

    python desktop.py

The Dash app is served by waitress on a free localhost port in a background thread, and a native
window (WebView2 on Windows, WebKit on macOS, GTK/Qt on Linux) shows it. Closing the window quits the
app. The same file is the entry point of the packaged .exe built by build_exe.py.
"""
from __future__ import annotations

import html
import os
import socket
import sys
import threading
import time
import traceback
from pathlib import Path

import webview

APP_TITLE = "ITP Viewer"
# Bundled next to the code (sys._MEIPASS in the packaged app)
ICON = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent)) / "icon" / "itp_viewer.png"
LOG_FILE = Path.home() / ".itp_viewer" / "desktop.log"

LOADING_HTML = """<!doctype html>
<html><head><meta charset="utf-8"><style>
  html, body { height: 100%; margin: 0; background: #0d1117; color: #c9d1d9;
               font-family: -apple-system, "Segoe UI", Roboto, Helvetica, Arial, sans-serif; }
  .box { height: 100%; display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 14px; }
  h1 { margin: 0; font-size: 22px; color: #e6edf3; font-weight: 600; }
  p { margin: 0; color: #8b949e; font-size: 13px; text-align: center; max-width: 440px; line-height: 1.5; }
  .spin { width: 28px; height: 28px; border: 3px solid #2a313c; border-top-color: #58a6ff; border-radius: 50%;
          animation: s 0.9s linear infinite; }
  @keyframes s { to { transform: rotate(360deg); } }
</style></head><body><div class="box">
  <div class="spin"></div>
  <h1>ITP Viewer</h1>
  <p>Loading the list of WHOI ITPs and TOPs&hellip;<br>The first start takes about 15&nbsp;seconds; after that it is cached.</p>
</div></body></html>"""

ERROR_HTML = """<!doctype html>
<html><head><meta charset="utf-8"><style>
  body {{ margin: 0; padding: 28px; background: #0d1117; color: #c9d1d9;
         font-family: -apple-system, "Segoe UI", Roboto, Helvetica, Arial, sans-serif; }}
  h1 {{ color: #ff7b72; font-size: 18px; }}
  pre {{ background: #161b22; border: 1px solid #2a313c; padding: 12px; border-radius: 6px; white-space: pre-wrap;
        font-size: 12px; color: #c9d1d9; }}
  p {{ color: #8b949e; }}
</style></head><body>
  <h1>ITP Viewer could not start</h1>
  <p>Check your internet connection (the instrument list comes from WHOI the first time). Details are also in
     {log}</p>
  <pre>{err}</pre>
</body></html>"""


def _redirect_output():
    """A windowed .exe has no console: send prints and warnings to a log file instead of nowhere."""
    if sys.stdout is None or sys.stderr is None or getattr(sys, "frozen", False):
        LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
        log = open(LOG_FILE, "w", encoding="utf-8", buffering=1)
        sys.stdout = sys.stderr = log


def _unblock_bundle() -> int:
    """Remove Windows' "downloaded from the internet" mark from the app's own files.

    Unzipping a downloaded zip tags every file with a Zone.Identifier stream. .NET Framework then refuses to
    load the bundled pythonnet DLL that the WebView2 window needs ("Failed to resolve
    Python.Runtime.Loader.Initialize"). The user already chose to run the .exe, so its own folder is trusted.
    Set ITP_VIEWER_NO_UNBLOCK=1 to skip (CI uses that to check the problem is reproduced).
    """
    if os.name != "nt" or not getattr(sys, "frozen", False) or os.environ.get("ITP_VIEWER_NO_UNBLOCK"):
        return 0
    root = Path(sys.executable).resolve().parent
    cleared = 0
    for f in root.rglob("*"):
        if f.suffix.lower() in (".dll", ".exe", ".pyd", ".config") and f.is_file():
            try:
                os.remove(str(f) + ":Zone.Identifier")
                cleared += 1
            except OSError:
                pass  # not marked, or not allowed: nothing to do
    return cleared


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _wait_for_port(port: int, timeout: float = 30.0) -> bool:
    t0 = time.time()
    while time.time() - t0 < timeout:
        with socket.socket() as s:
            s.settimeout(0.5)
            if s.connect_ex(("127.0.0.1", port)) == 0:
                return True
        time.sleep(0.1)
    return False


def _serve(window, port: int):
    """Runs after the window opens: import the app (fetches the catalog), start the server, show it."""
    try:
        import app as itp_app  # noqa: PLC0415 - imported late so the window can show progress first
        from waitress import create_server

        server = create_server(itp_app.server, host="127.0.0.1", port=port, threads=8)
        threading.Thread(target=server.run, daemon=True, name="waitress").start()
        if not _wait_for_port(port):
            raise RuntimeError(f"the local server did not start on port {port}")
        print(f"ITP Viewer running on http://127.0.0.1:{port}", flush=True)
        window.load_url(f"http://127.0.0.1:{port}/")
    except Exception:  # noqa: BLE001 - show any startup failure in the window
        err = traceback.format_exc()
        print(err, flush=True)
        window.load_html(ERROR_HTML.format(err=html.escape(err), log=html.escape(str(LOG_FILE))))


def self_test() -> int:
    """Headless check used by CI on the packaged .exe: everything the window would need, without a window.

    Imports the app (and with it Dash, Plotly, pandas, gsw), runs the local server, fetches the page, its
    stylesheet and Plotly's JavaScript, runs the TEOS-10 calculations, and checks HTTPS to WHOI works.
    Exit code 0 = OK. Output goes to stdout, or to ~/.itp_viewer/desktop.log in the windowed .exe.
    """
    import urllib.request

    import numpy as np
    import requests

    try:
        import app as itp_app  # noqa: PLC0415
        import derived as dv  # noqa: PLC0415
        import itp_data  # noqa: PLC0415
        from waitress import create_server

        if os.name == "nt":
            # The native window's backend (.NET + WebView2 via pythonnet): this is what fails when the
            # unzipped files are still marked as downloaded
            import webview.platforms.winforms  # noqa: F401, PLC0415
            print("window backend OK: pythonnet/.NET WinForms loaded", flush=True)
        print(f"catalog: {len(itp_app.CATALOG)} instruments", flush=True)
        port = _free_port()
        server = create_server(itp_app.server, host="127.0.0.1", port=port, threads=4)
        threading.Thread(target=server.run, daemon=True).start()
        assert _wait_for_port(port), "server did not start"
        base = f"http://127.0.0.1:{port}"
        page = urllib.request.urlopen(base + "/", timeout=30).read().decode()
        layout = urllib.request.urlopen(base + "/_dash-layout", timeout=30).read().decode()
        assert "ITP Viewer" in page and '"sections"' in layout, "page or layout missing"
        css = urllib.request.urlopen(base + "/assets/style.css", timeout=30).read().decode()
        assert "--Dash-Fill-Interactive-Strong" in css, "assets/style.css not bundled"
        scripts = [s for s in page.split('"') if "plotly" in s and s.endswith(".js")] or \
                  ["/_dash-component-suites/plotly/package_data/plotly.min.js"]
        js = urllib.request.urlopen(base + scripts[0], timeout=30).read()
        assert len(js) > 1_000_000, f"plotly.js not bundled ({len(js)} bytes from {scripts[0]})"
        print(f"server OK: page, layout, style.css, plotly.js ({len(js) / 1e6:.1f} MB)", flush=True)

        # TEOS-10 (compiled gsw extension) on a synthetic profile
        p = np.arange(0, 300, dtype=float)
        T = np.linspace(-1.5, 0.5, p.size)[:, None]
        S = np.linspace(28, 34.8, p.size)[:, None]
        b = dv.base_fields(p, T, S, np.array([-140.0]), np.array([78.0]))
        ml = dv.mixed_layer(p, T, S, b, dv.Params())
        assert np.isfinite(b["sig0"]).all() and np.isfinite(ml["MLD"]).all(), "TEOS-10 calculation failed"
        print(f"gsw OK: sigma0 {b['sig0'][0, 0]:.2f}..{b['sig0'][-1, 0]:.2f}, MLD {ml['MLD'][0]:.1f} dbar", flush=True)

        try:  # HTTPS certificates bundled? (WHOI being down is only a warning)
            requests.get(itp_data.BASE_URL, headers=itp_data.HEADERS, timeout=30).raise_for_status()
            print("HTTPS to WHOI OK", flush=True)
        except requests.exceptions.SSLError:
            raise
        except requests.RequestException as e:
            print(f"warning: WHOI not reachable ({e})", flush=True)
        print("SELF-TEST OK", flush=True)
        return 0
    except Exception:  # noqa: BLE001
        print(traceback.format_exc(), flush=True)
        print("SELF-TEST FAILED", flush=True)
        return 1


def _window_icon():
    """Icon for webview.start. On Windows, WinForms only accepts .ico files (a PNG crashes it with
    System.ArgumentException in System.Drawing.Icon) and without one it uses the .exe's embedded icon, which
    is ours. So pass nothing there; GTK/Qt on Linux take the PNG."""
    if os.name == "nt":
        return None
    return str(ICON) if ICON.exists() else None


def _window_test(window, port: int):
    """--window-test: open the real window, wait until the app's page is running inside it, then quit.
    Exit code 0 = the window and page work. Used by CI on the packaged .exe."""
    _serve(window, port)
    ok = False
    for _ in range(120):
        time.sleep(1)
        try:
            if window.evaluate_js("document.getElementById('itp') ? 'ready' : 'waiting'") == "ready":
                ok = True
                break
        except Exception:  # noqa: BLE001 - page still loading
            pass
    print("WINDOW-TEST OK: window opened and the app page loaded" if ok
          else "WINDOW-TEST FAILED: the app page did not load in the window", flush=True)
    os._exit(0 if ok else 1)


def main():
    _redirect_output()
    cleared = _unblock_bundle()
    if cleared:
        print(f"Removed the downloaded-file mark from {cleared} bundled files", flush=True)
    if "--self-test" in sys.argv:
        sys.exit(self_test())
    # CSV export buttons and the WHOI link need these in an embedded browser
    webview.settings["ALLOW_DOWNLOADS"] = True
    webview.settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = True
    port = int(os.environ.get("ITP_VIEWER_PORT") or _free_port())
    window = webview.create_window(APP_TITLE, html=LOADING_HTML, width=1600, height=950, min_size=(1000, 650),
                                   background_color="#0d1117", text_select=True)
    func = _window_test if "--window-test" in sys.argv else _serve
    print("Opening window", flush=True)
    webview.start(func, (window, port), private_mode=False, icon=_window_icon())
    # The window is closed: the server thread is a daemon, so the process exits here


if __name__ == "__main__":
    main()
