"""AI settings and the Gemini API key.

The key is read from the environment or from ``.env`` next to the package
(the repo root). It is never logged, returned by the API or written to the
systemd unit.
"""

from __future__ import annotations

import os

from ..store import data_dir

PACKAGE_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
KEY_VAR = "GEMINI_API_KEY"
DEFAULT_MODEL = "gemini-3.5-flash-lite"
FREE_TIER_DAILY_LIMIT = 20

DEFAULTS = {
    "enabled": True,        # AI features on/off
    "auto_review": True,    # review after the daily background scan
    "notify": True,         # desktop notification after the daily review
    "model": DEFAULT_MODEL,
    "daily_cap": 15,        # requests/day we allow ourselves (free tier: 20)
}


def env_file_paths() -> list[str]:
    custom = os.environ.get("DISK_CLEANER_ENV_FILE")
    if custom:
        return [custom]
    config = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    return [os.path.join(PACKAGE_ROOT, ".env"), os.path.join(config, "disk-cleaner", ".env")]


def read_env_file(path: str) -> dict[str, str]:
    out: dict[str, str] = {}
    try:
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                if line.startswith("export "):
                    line = line[7:]
                k, _, v = line.partition("=")
                v = v.strip()
                if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
                    v = v[1:-1]
                out[k.strip()] = v
    except OSError:
        pass
    return out


def _lookup(name: str) -> str:
    if os.environ.get(name):
        return os.environ[name].strip()
    for path in env_file_paths():
        v = read_env_file(path).get(name, "").strip()
        if v:
            return v
    return ""


def api_key() -> str:
    return _lookup(KEY_VAR)


def key_source() -> str:
    """Where the key comes from, for the UI (never the key itself)."""
    if os.environ.get(KEY_VAR):
        return "environment"
    for path in env_file_paths():
        if read_env_file(path).get(KEY_VAR, "").strip():
            return path
    return ""


def ai_dir() -> str:
    d = os.path.join(data_dir(), "ai")
    os.makedirs(d, exist_ok=True)
    return d


def ai_settings() -> dict:
    from ..cli import load_settings
    out = dict(DEFAULTS)
    out.update(load_settings().get("ai") or {})
    env_model = _lookup("GEMINI_MODEL")
    if env_model and out.get("model") in ("", DEFAULT_MODEL):
        out["model"] = env_model
    out["daily_cap"] = max(1, min(int(out.get("daily_cap") or 15), FREE_TIER_DAILY_LIMIT))
    return out


def save_ai_settings(changes: dict) -> dict:
    from ..cli import load_settings, save_settings
    settings = load_settings()
    ai = dict(DEFAULTS)
    ai.update(settings.get("ai") or {})
    for k in ("enabled", "auto_review", "notify"):
        if k in changes:
            ai[k] = bool(changes[k])
    if "model" in changes:
        model = str(changes["model"]).strip().removeprefix("models/")
        if model and not all(c.isalnum() or c in "-._" for c in model):
            raise ValueError("Model id may only contain letters, digits, '-', '_' and '.'.")
        ai["model"] = model or DEFAULT_MODEL
    if "daily_cap" in changes:
        ai["daily_cap"] = max(1, min(int(changes["daily_cap"]), FREE_TIER_DAILY_LIMIT))
    settings["ai"] = ai
    save_settings(settings)
    return ai_settings()
