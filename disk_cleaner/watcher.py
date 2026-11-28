"""Automatic rescans while the app is open.

* At start: scan right away if there is no scan or it is older than the interval.
* Live: inotify watches the main home folders (Downloads, Desktop, ...); new or
  removed files there trigger a rescan a minute after things go quiet.
* Hourly: a quick check of folder modification times (a folder's mtime changes
  when files are added/removed in it); any change triggers a rescan.

A full scan takes well under a minute, so a fresh full scan is simpler and
more reliable than patching the saved one. The 24 h background service
(systemd timer) covers the time the app is closed.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import os
import select
import struct
import threading
import time

from .cli import load_settings

IN_CLOSE_WRITE = 0x08
IN_MOVED_FROM = 0x40
IN_MOVED_TO = 0x80
IN_CREATE = 0x100
IN_DELETE = 0x200
IN_NONBLOCK = 0o4000
IN_CLOEXEC = 0o2000000
MASK = IN_CLOSE_WRITE | IN_MOVED_FROM | IN_MOVED_TO | IN_CREATE | IN_DELETE

WATCH_NAMES = ["", "Downloads", "Desktop", "Documents", "Pictures", "Videos", "Music"]
DEBOUNCE = 60            # seconds of quiet after the last event before rescanning
MIN_GAP = 10 * 60        # never auto-rescan more often than this
CHECK_EVERY = 60 * 60    # folder-mtime change check interval


class Inotify:
    def __init__(self):
        libc = ctypes.CDLL(ctypes.util.find_library("c") or "libc.so.6", use_errno=True)
        self._add = libc.inotify_add_watch
        self._add.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_uint32]
        self.fd = libc.inotify_init1(IN_NONBLOCK | IN_CLOEXEC)
        if self.fd < 0:
            raise OSError(ctypes.get_errno(), "inotify_init1 failed")
        self.paths: dict[int, str] = {}

    def add(self, path: str) -> bool:
        wd = self._add(self.fd, os.fsencode(path), MASK)
        if wd >= 0:
            self.paths[wd] = path
            return True
        return False

    def read(self, timeout: float) -> list[tuple[str, str]]:
        r, _, _ = select.select([self.fd], [], [], timeout)
        if not r:
            return []
        try:
            data = os.read(self.fd, 64 * 1024)
        except BlockingIOError:
            return []
        events, i = [], 0
        while i + 16 <= len(data):
            wd, mask, cookie, length = struct.unpack_from("iIII", data, i)
            name = data[i + 16:i + 16 + length].rstrip(b"\0").decode(errors="replace")
            events.append((self.paths.get(wd, "?"), name))
            i += 16 + length
        return events

    def close(self):
        os.close(self.fd)


class AutoScanner:
    def __init__(self, app, home: str | None = None):
        self.app = app
        self.home = home or os.path.expanduser("~")
        self.stop = threading.Event()
        self.watching: list[str] = []
        self.pending_since = 0.0
        self.last_event = 0.0
        self.last_check = time.time()
        self.last_reason = ""
        self.last_auto = 0.0
        self.thread = threading.Thread(target=self._run, name="autoscan", daemon=True)

    def start(self):
        self.thread.start()

    def status(self) -> dict:
        s = load_settings()
        return {"enabled": s.get("auto_scan", True), "interval_hours": s.get("interval_hours", 24),
                "watching": self.watching, "pending": bool(self.pending_since), "last_reason": self.last_reason,
                "last_auto": self.last_auto}

    # -- triggers --------------------------------------------------------
    def _scan_age(self) -> float:
        finished = self.app.store.meta().get("finished") if self.app.store.has_scan else None
        return time.time() - finished if finished else float("inf")

    def _trigger(self, reason: str) -> None:
        if self.app.scans.running or self.app.scans.service_scanning():
            return
        try:
            self.app.scans.start()
            self.last_reason = reason
            self.last_auto = time.time()
            self.pending_since = 0.0
        except Exception:
            pass

    def changed_folders(self, limit: int = 50) -> list[str]:
        """Folders (yours, envs, models) whose mtime differs from the saved scan."""
        if not self.app.store.has_scan:
            return []
        rows = self.app.store.query(
            "SELECT path, mtime FROM dirs WHERE owner IN ('user', 'venv', 'conda_env', 'node_modules', 'model') "
            "AND (path = ? OR path >= ? AND path < ?)", (self.home, self.home + "/", self.home + "0"))
        changed = []
        for r in rows:
            try:
                if os.lstat(r["path"]).st_mtime != r["mtime"]:
                    changed.append(r["path"])
            except FileNotFoundError:
                changed.append(r["path"])
            except OSError:
                continue
            if len(changed) >= limit:
                break
        return changed

    # -- loop ------------------------------------------------------------
    def _run(self) -> None:
        ino = None
        try:
            ino = Inotify()
            for name in WATCH_NAMES:
                p = os.path.join(self.home, name) if name else self.home
                if os.path.isdir(p) and ino.add(p):
                    self.watching.append(p)
        except OSError:
            ino = None

        time.sleep(3)  # let the window come up first
        settings = load_settings()
        if settings.get("auto_scan", True):
            if not self.app.store.has_scan:
                self._trigger("first scan")
            elif self._scan_age() > settings.get("interval_hours", 24) * 3600:
                self._trigger("last scan was older than the auto-scan interval")
            else:
                self.last_check = 0  # do a change check soon after start

        while not self.stop.is_set():
            events = ino.read(10) if ino else (self.stop.wait(10) and [])
            now = time.time()
            if events:
                self.last_event = now
                if not self.pending_since:
                    self.pending_since = now
            settings = load_settings()
            if not settings.get("auto_scan", True):
                self.pending_since = 0.0
                continue
            age = self._scan_age()
            if self.pending_since and now - self.last_event > DEBOUNCE and age > MIN_GAP:
                self._trigger("new or removed files in your home folders")
            elif age > settings.get("interval_hours", 24) * 3600:
                self._trigger("scheduled interval")
            elif now - self.last_check > CHECK_EVERY and age > MIN_GAP:
                self.last_check = now
                if self.changed_folders(limit=1):
                    self._trigger("folders changed since the last scan")
        if ino:
            ino.close()
