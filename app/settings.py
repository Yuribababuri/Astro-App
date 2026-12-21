"""User settings stored as JSON in the data folder.

The SMTP password goes to the operating system's keychain (Windows Credential
Manager, macOS Keychain, Secret Service on Linux) when one is available, and
is never sent back to the UI.
"""
from __future__ import annotations

import json
import os
import re

from .paths import data_dir
from .sources import ALL_SOURCE_IDS

THEMES = ("nebula", "aurora", "supernova", "solar", "ocean", "custom")
KEYRING_SERVICE = "AstroResearchAssistant-smtp"
DEFAULTS = {
    "enabled_sources": ALL_SOURCE_IDS,
    "default_radius_arcsec": 60,
    "update_repo": "",
    "appearance": {"theme": "nebula", "accent": "#7ea6ff", "stars": True, "twinkle": True, "glass": 60},
    "auto_check_updates": True,
    "smtp": {"host": "", "port": 587, "user": "", "from": "", "tls": "starttls"},
}


def _file():
    return data_dir() / "settings.json"


def load() -> dict:
    s = json.loads(json.dumps(DEFAULTS))
    try:
        stored = json.loads(_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        stored = {}
    s.update({k: v for k, v in stored.items() if k in DEFAULTS and k not in ("smtp", "appearance")})
    s["smtp"].update(stored.get("smtp", {}))
    s["appearance"].update(stored.get("appearance", {}))
    s["enabled_sources"] = [x for x in s["enabled_sources"] if x in ALL_SOURCE_IDS]
    return s


def save(new: dict, smtp_password: str | None = None) -> dict:
    s = load()
    if "enabled_sources" in new:
        s["enabled_sources"] = [x for x in new["enabled_sources"] if x in ALL_SOURCE_IDS]
    if "default_radius_arcsec" in new:
        s["default_radius_arcsec"] = max(1, min(3600, float(new["default_radius_arcsec"])))
    if "update_repo" in new:
        s["update_repo"] = str(new["update_repo"]).strip().strip("/")
    if "auto_check_updates" in new:
        s["auto_check_updates"] = bool(new["auto_check_updates"])
    if "appearance" in new:
        a = new["appearance"]
        if a.get("theme") in THEMES:
            s["appearance"]["theme"] = a["theme"]
        if isinstance(a.get("accent"), str) and re.fullmatch(r"#[0-9a-fA-F]{6}", a["accent"]):
            s["appearance"]["accent"] = a["accent"].lower()
        for k in ("stars", "twinkle"):
            if k in a:
                s["appearance"][k] = bool(a[k])
        if "glass" in a:
            s["appearance"]["glass"] = max(0, min(100, int(a["glass"])))
    if "smtp" in new:
        allowed = {"host", "port", "user", "from", "tls"}
        s["smtp"].update({k: v for k, v in new["smtp"].items() if k in allowed})
    _file().parent.mkdir(parents=True, exist_ok=True)
    _file().write_text(json.dumps(s, indent=2), encoding="utf-8")
    if smtp_password is not None:
        _set_password(s["smtp"].get("user") or "default", smtp_password)
    return public(s)


def public(s: dict | None = None) -> dict:
    s = s or load()
    out = json.loads(json.dumps(s))
    out["smtp"]["password_saved"] = bool(get_password(s["smtp"].get("user") or "default"))
    return out


def _set_password(account: str, password: str) -> None:
    try:
        import keyring
        if password:
            keyring.set_password(KEYRING_SERVICE, account, password)
        else:
            keyring.delete_password(KEYRING_SERVICE, account)
        return
    except Exception:
        pass
    # No keychain (e.g. headless Linux): keep it in a file only this user can read.
    f = data_dir() / ".smtp_password"
    if password:
        f.write_text(password, encoding="utf-8")
        os.chmod(f, 0o600)
    elif f.exists():
        f.unlink()


def get_password(account: str) -> str | None:
    if os.environ.get("SMTP_PASSWORD"):
        return os.environ["SMTP_PASSWORD"]
    try:
        import keyring
        pw = keyring.get_password(KEYRING_SERVICE, account)
        if pw:
            return pw
    except Exception:
        pass
    f = data_dir() / ".smtp_password"
    return f.read_text(encoding="utf-8") if f.exists() else None


def smtp_config() -> dict:
    """Effective SMTP settings: environment variables win over saved settings."""
    s = load()["smtp"]
    cfg = {
        "host": os.environ.get("SMTP_HOST", s.get("host", "")),
        "port": int(os.environ.get("SMTP_PORT", s.get("port") or 587)),
        "user": os.environ.get("SMTP_USER", s.get("user", "")),
        "from": os.environ.get("SMTP_FROM", s.get("from", "")),
        "tls": os.environ.get("SMTP_TLS", s.get("tls", "starttls")).lower(),
    }
    cfg["password"] = get_password(cfg["user"] or "default")
    return cfg
