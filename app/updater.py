"""Self-update from GitHub Releases.

How it works:
  1. check()     asks the GitHub API for the repository's latest release and
                 compares its tag (e.g. v0.3.0) with the running version.
  2. download()  fetches the release asset built for this operating system
                 (…-windows.zip, …-macos.zip or …-linux.zip) and checks its
                 SHA-256 against the digest GitHub publishes for the asset.
  3. install()   unpacks it next to the current install and starts a small
                 helper script that waits for the app to close, swaps the
                 folders (keeping the old one as a backup) and relaunches.

User data (FITS files, submissions, settings) lives in the user data folder,
not the install folder, so updates never touch it.
Only packaged builds can replace themselves; when running from source the app
reports the new version and points to `git pull` instead.
"""
from __future__ import annotations

import hashlib
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

import httpx
from packaging.version import InvalidVersion, Version

from .paths import data_dir
from .version import UPDATE_REPO, __version__

API = "https://api.github.com"
HEADERS = {"Accept": "application/vnd.github+json", "User-Agent": f"AstroResearchAssistant/{__version__}",
           "X-GitHub-Api-Version": "2022-11-28"}


class UpdateError(RuntimeError):
    pass


def repo(configured: str | None = None) -> str:
    return (os.environ.get("ASTRO_UPDATE_REPO") or configured or UPDATE_REPO or "").strip().strip("/")


def platform_tag() -> str:
    if sys.platform.startswith("win"):
        return "windows"
    if sys.platform == "darwin":
        return "macos"
    return "linux"


def is_packaged() -> bool:
    return bool(getattr(sys, "frozen", False))


def install_dir() -> Path:
    """Folder holding the packaged app (the one that gets replaced)."""
    exe = Path(sys.executable).resolve()
    if sys.platform == "darwin" and ".app/Contents/MacOS" in str(exe):
        return exe.parents[2]  # the .app bundle
    return exe.parent


def _version(tag: str) -> Version | None:
    try:
        return Version(tag.lstrip("vV"))
    except InvalidVersion:
        return None


def check(repo_name: str) -> dict:
    if not repo_name or "/" not in repo_name:
        raise UpdateError("No GitHub repository is set for updates. Add one in Settings (owner/name).")
    try:
        r = httpx.get(f"{API}/repos/{repo_name}/releases/latest", headers=HEADERS, timeout=20, follow_redirects=True)
    except httpx.HTTPError as exc:
        raise UpdateError(f"Couldn't reach GitHub: {exc}") from exc
    if r.status_code == 404:
        raise UpdateError(f"No published releases found for {repo_name} (or the repository is private).")
    if r.status_code >= 400:
        raise UpdateError(f"GitHub answered {r.status_code}: {r.text[:200]}")
    rel = r.json()
    latest = _version(rel.get("tag_name", ""))
    current = Version(__version__)
    want = platform_tag()
    asset = next((a for a in rel.get("assets", [])
                  if want in a["name"].lower() and a["name"].lower().endswith(".zip")), None)
    return {
        "current": __version__,
        "latest": str(latest) if latest else rel.get("tag_name"),
        "available": bool(latest and latest > current),
        "name": rel.get("name") or rel.get("tag_name"),
        "notes": rel.get("body") or "",
        "published": rel.get("published_at"),
        "url": rel.get("html_url"),
        "asset": {"name": asset["name"], "size": asset["size"], "url": asset["browser_download_url"],
                  "digest": asset.get("digest")} if asset else None,
        "can_install": bool(asset) and is_packaged(),
        "packaged": is_packaged(),
        "platform": want,
    }


def _updates_dir() -> Path:
    d = data_dir() / "updates"
    d.mkdir(parents=True, exist_ok=True)
    return d


def download(info: dict, progress=None) -> Path:
    asset = info.get("asset")
    if not asset:
        raise UpdateError(f"This release has no download for {platform_tag()}.")
    target = _updates_dir() / asset["name"]
    h = hashlib.sha256()
    try:
        with httpx.stream("GET", asset["url"], headers={"User-Agent": HEADERS["User-Agent"]},
                          timeout=60, follow_redirects=True) as r:
            r.raise_for_status()
            total = int(r.headers.get("content-length") or asset.get("size") or 0)
            done = 0
            with open(target, "wb") as f:
                for chunk in r.iter_bytes(1 << 16):
                    f.write(chunk)
                    h.update(chunk)
                    done += len(chunk)
                    if progress:
                        progress(done, total)
    except httpx.HTTPError as exc:
        target.unlink(missing_ok=True)
        raise UpdateError(f"Download failed: {exc}") from exc
    digest = asset.get("digest") or ""
    if digest.startswith("sha256:") and digest.split(":", 1)[1].lower() != h.hexdigest():
        target.unlink(missing_ok=True)
        raise UpdateError("The download didn't match GitHub's checksum, so it was discarded.")
    if not zipfile.is_zipfile(target):
        target.unlink(missing_ok=True)
        raise UpdateError("The download isn't a valid zip archive.")
    return target


def _safe_extract(zip_path: Path, dest: Path) -> None:
    with zipfile.ZipFile(zip_path) as z:
        for m in z.infolist():
            p = (dest / m.filename).resolve()
            if not str(p).startswith(str(dest.resolve())):
                raise UpdateError("Update archive contains unsafe paths.")
        z.extractall(dest)
    # Restore executable bits that zip may carry in external_attr (macOS/Linux).
    if os.name != "nt":
        with zipfile.ZipFile(zip_path) as z:
            for m in z.infolist():
                mode = (m.external_attr >> 16) & 0o777
                if mode:
                    os.chmod(dest / m.filename, mode)


def stage(zip_path: Path) -> Path:
    """Unpack the update and return the folder that will replace install_dir()."""
    # Stage beside the install so the final swap is a same-drive rename.
    base = install_dir().parent if is_packaged() and os.access(install_dir().parent, os.W_OK) else _updates_dir()
    staging = Path(tempfile.mkdtemp(prefix=".astro-update-", dir=base))
    _safe_extract(zip_path, staging)
    entries = [p for p in staging.iterdir() if not p.name.startswith("__MACOSX")]
    root = entries[0] if len(entries) == 1 and entries[0].is_dir() else staging
    return root


def install(zip_path: Path) -> None:
    """Start the swap helper; the caller must then exit the app."""
    if not is_packaged():
        raise UpdateError("Running from source: update with `git pull` instead.")
    new_root = stage(zip_path)
    target = install_dir()
    backup = target.with_name(target.name + ".previous")
    pid = os.getpid()
    if sys.platform.startswith("win"):
        exe_name = Path(sys.executable).name
        script = _updates_dir() / "apply-update.cmd"
        script.write_text(f"""@echo off
:wait
tasklist /FI "PID eq {pid}" | find "{pid}" >nul && (timeout /t 1 /nobreak >nul & goto wait)
if exist "{backup}" rmdir /s /q "{backup}"
move "{target}" "{backup}" || goto fail
move "{new_root}" "{target}" || (move "{backup}" "{target}" & goto fail)
start "" "{target / exe_name}"
exit /b 0
:fail
start "" "{backup / exe_name}"
""", encoding="utf-8")
        subprocess.Popen(["cmd", "/c", str(script)], creationflags=0x08000000 | 0x00000008)  # no window, detached
    else:
        relaunch = f'open "{target}"' if sys.platform == "darwin" else f'"{target / Path(sys.executable).name}" &'
        script = _updates_dir() / "apply-update.sh"
        script.write_text(f"""#!/bin/sh
while kill -0 {pid} 2>/dev/null; do sleep 1; done
rm -rf "{backup}"
mv "{target}" "{backup}" || exit 1
if ! mv "{new_root}" "{target}"; then mv "{backup}" "{target}"; fi
{"xattr -dr com.apple.quarantine " + repr(str(target)) + " 2>/dev/null" if sys.platform == "darwin" else ""}
{relaunch}
""", encoding="utf-8")
        os.chmod(script, 0o755)
        subprocess.Popen(["/bin/sh", str(script)], start_new_session=True)


def cleanup() -> None:
    """Remove downloaded archives and leftover stages from earlier updates."""
    d = data_dir() / "updates"
    for z in d.glob("*.zip") if d.exists() else []:
        z.unlink(missing_ok=True)
    if is_packaged():
        for stale in install_dir().parent.glob(".astro-update-*"):
            shutil.rmtree(stale, ignore_errors=True)
