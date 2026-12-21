"""Astro Research Assistant: desktop launcher.

Starts the analysis engine on a private local port and opens it in a native
window (pywebview: Edge WebView2 on Windows, WebKit on macOS, GTK/Qt on Linux).
"""
from __future__ import annotations

import os
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser

TITLE = "Astro Research Assistant"


def _ensure_streams() -> None:
    """Windowed builds (no console) start with sys.stdout/stderr set to None,
    which breaks anything that writes or checks isatty(). Send output to a log
    file in the data folder instead."""
    if sys.stdout is not None and sys.stderr is not None:
        return
    from app.paths import data_dir

    log_dir = data_dir() / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    log = open(log_dir / "app.log", "a", encoding="utf-8", buffering=1)
    if sys.stdout is None:
        sys.stdout = log
    if sys.stderr is None:
        sys.stderr = log


def unblock_downloaded_files() -> None:
    """Windows tags files unzipped from a browser download with a 'Mark of the
    Web' (a hidden Zone.Identifier stream). .NET then refuses to load the
    bundled DLLs that the native window needs. Remove the tag from our own
    install folder before the window toolkit loads."""
    if not (sys.platform.startswith("win") and getattr(sys, "frozen", False)):
        return
    from pathlib import Path

    root = Path(sys.executable).resolve().parent
    for f in root.rglob("*"):
        if f.suffix.lower() in (".dll", ".exe", ".pyd"):
            try:
                os.remove(f"{f}:Zone.Identifier")
            except OSError:
                pass


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def start_server(port: int):
    import uvicorn
    from app import updater
    from app.main import app

    updater.cleanup()

    # log_config=None: keep uvicorn from installing its colour console formatter,
    # which fails when there is no console.
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", log_config=None)
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(200):
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/static/style.css", timeout=0.5)
            return server
        except Exception as exc:  # 403 means it's up and guarding
            if getattr(exc, "code", None) == 403:
                return server
            time.sleep(0.05)
    raise RuntimeError("The analysis engine did not start.")


def _browser_candidates():
    for name in ("msedge", "microsoft-edge", "google-chrome", "chrome", "chromium", "chromium-browser"):
        exe = shutil.which(name)
        if exe:
            yield exe
    if sys.platform.startswith("win"):
        for base in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles"), os.environ.get("LOCALAPPDATA")):
            if base:
                for rel in (r"Microsoft\Edge\Application\msedge.exe", r"Google\Chrome\Application\chrome.exe"):
                    p = os.path.join(base, rel)
                    if os.path.exists(p):
                        yield p


def open_fallback_window(url: str):
    """No native window: open a chromeless Edge/Chrome window with its own
    profile (so it runs as its own process we can wait on), else the default
    browser. Returns the process, or None if it can't be tracked."""
    from app.paths import data_dir

    profile = data_dir() / "browser-window"
    for exe in _browser_candidates():
        return subprocess.Popen([exe, f"--app={url}", "--window-size=1440,920",
                                 f"--user-data-dir={profile}", "--no-first-run"])
    webbrowser.open(url)
    return None


def main() -> None:
    _ensure_streams()
    token = secrets.token_urlsafe(24)
    os.environ["ASTRO_TOKEN"] = token
    port = int(os.environ.get("ASTRO_PORT") or free_port())
    server = start_server(port)
    url = f"http://127.0.0.1:{port}/?token={token}"
    if os.environ.get("ASTRO_HEADLESS"):  # smoke tests and CI: engine only, no window
        print(url, flush=True)
        while not server.should_exit:
            time.sleep(0.5)
        return
    unblock_downloaded_files()
    try:
        import webview
        from app.main import app

        window = webview.create_window(TITLE, url, width=1440, height=920, min_size=(1024, 680),
                                       background_color="#05070d")
        app.state.quit = window.destroy  # lets the updater close the app before swapping files
        from app.paths import data_dir

        # Keep browser storage between runs (pywebview is private by default).
        webview.start(private_mode=False, storage_path=str(data_dir() / "webview"))
    except Exception:  # no native toolkit available: use a browser window instead
        import traceback

        traceback.print_exc()
        proc = open_fallback_window(url)
        try:
            if proc is not None:
                proc.wait()  # quit when the app window is closed
            else:
                while True:
                    time.sleep(1)
        except KeyboardInterrupt:
            pass
    server.should_exit = True
    os._exit(0)


if __name__ == "__main__":
    sys.exit(main())
