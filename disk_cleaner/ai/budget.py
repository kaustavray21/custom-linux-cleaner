"""Daily request budget for the Gemini free tier.

The counter lives in ``ai/usage.json`` and is guarded by a file lock because
the desktop app and the background service share it. Google resets free-tier
quotas at midnight Pacific time, so "today" is a Pacific-time date.
"""

from __future__ import annotations

import datetime as dt
import fcntl
import json
import os
from contextlib import contextmanager

from .config import ai_dir

try:
    from zoneinfo import ZoneInfo
    PACIFIC = ZoneInfo("America/Los_Angeles")
except Exception:  # no tz database: close enough
    PACIFIC = dt.timezone(dt.timedelta(hours=-8))


def _now() -> dt.datetime:
    return dt.datetime.now(PACIFIC)


def quota_day(now: dt.datetime | None = None) -> str:
    return (now or _now()).astimezone(PACIFIC).date().isoformat()


def resets_at(now: dt.datetime | None = None) -> float:
    """Unix time of the next Pacific midnight."""
    now = (now or _now()).astimezone(PACIFIC)
    nxt = dt.datetime.combine(now.date() + dt.timedelta(days=1), dt.time(0), tzinfo=PACIFIC)
    return nxt.timestamp()


class Budget:
    def __init__(self, cap: int, path: str | None = None, clock=_now):
        self.cap = cap
        self.path = path or os.path.join(ai_dir(), "usage.json")
        self.clock = clock

    @contextmanager
    def _locked(self):
        with open(self.path + ".lock", "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(lock, fcntl.LOCK_UN)

    def _read(self) -> dict:
        today = quota_day(self.clock())
        try:
            with open(self.path, encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError):
            data = {}
        if data.get("day") != today:
            data = {"day": today, "used": 0, "exhausted": False}
        return data

    def _write(self, data: dict) -> None:
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(data, fh)
        os.replace(tmp, self.path)

    def reserve(self) -> bool:
        """Take one request from today's budget. False when none are left."""
        with self._locked():
            data = self._read()
            if data["exhausted"] or data["used"] >= self.cap:
                return False
            data["used"] += 1
            self._write(data)
            return True

    def mark_exhausted(self) -> None:
        """Google said 429: stop for the rest of the quota day."""
        with self._locked():
            data = self._read()
            data["exhausted"] = True
            self._write(data)

    def status(self) -> dict:
        with self._locked():
            data = self._read()
        left = 0 if data["exhausted"] else max(0, self.cap - data["used"])
        return {"day": data["day"], "used": data["used"], "cap": self.cap, "left": left,
                "exhausted": data["exhausted"], "resets_at": resets_at(self.clock())}
