"""Files the desktop is using right now (so the cleaner never deletes them).

Currently: the wallpaper (light and dark) and the lock-screen picture, read
from GNOME's settings database with ``dconf`` (works without a GSettings
backend in the environment).
"""

from __future__ import annotations

import os
import subprocess
import time
from urllib.parse import unquote, urlparse

KEYS = {
    "/org/gnome/desktop/background/picture-uri": "your wallpaper",
    "/org/gnome/desktop/background/picture-uri-dark": "your dark-mode wallpaper",
    "/org/gnome/desktop/screensaver/picture-uri": "your lock-screen picture",
}
_cache: tuple[float, dict[str, str]] = (0.0, {})


def _read(key: str, run=subprocess.run) -> str:
    try:
        res = run(["dconf", "read", key], capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return ""
    return res.stdout.strip().strip("'\"") if res.returncode == 0 else ""


def uri_to_path(uri: str) -> str:
    if uri.startswith("file://"):
        return unquote(urlparse(uri).path)
    return uri if uri.startswith("/") else ""


def in_use(run=subprocess.run, ttl: float = 30) -> dict[str, str]:
    """{real path: what uses it}."""
    global _cache
    if run is subprocess.run and time.time() - _cache[0] < ttl:
        return _cache[1]
    out: dict[str, str] = {}
    for key, label in KEYS.items():
        path = uri_to_path(_read(key, run))
        if path:
            out.setdefault(os.path.realpath(path), label)
    if run is subprocess.run:
        _cache = (time.time(), out)
    return out


def used_by(path: str, files: dict[str, str] | None = None) -> str:
    """What the desktop uses at or inside ``path`` ("" if nothing)."""
    files = in_use() if files is None else files
    real = os.path.realpath(path)
    for f, label in files.items():
        if f == real or f.startswith(real.rstrip("/") + "/"):
            return label
    return ""
