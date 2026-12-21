"""Where the app keeps its data on each operating system."""
from __future__ import annotations

import os
import sys
from pathlib import Path

APP_NAME = "AstroResearchAssistant"


def data_dir() -> Path:
    if os.environ.get("ASTRO_DATA_DIR"):
        return Path(os.environ["ASTRO_DATA_DIR"])
    if sys.platform.startswith("win"):
        base = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
    return base / APP_NAME


def resource_dir() -> Path:
    """Folder holding bundled files; differs when frozen by PyInstaller."""
    if getattr(sys, "frozen", False):
        return Path(sys._MEIPASS) / "app"  # type: ignore[attr-defined]
    return Path(__file__).resolve().parent
