"""SQLite storage for scan results ("the app's memory").

A new scan is written to ``scan.db.new`` and atomically renamed over
``scan.db`` when complete, so a crash mid-scan never loses the previous scan.
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from contextlib import contextmanager

from .scanner import ScanResult

SCHEMA = """
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE dirs (
    id INTEGER PRIMARY KEY, parent INTEGER, path TEXT, size INTEGER, count INTEGER,
    direct_size INTEGER, direct_count INTEGER, mtime REAL, newest REAL, owner TEXT, unreadable INTEGER
);
CREATE TABLE units (
    id INTEGER PRIMARY KEY, dir_id INTEGER, kind TEXT, label TEXT, detail TEXT, owner_dir INTEGER
);
CREATE TABLE files (
    id INTEGER PRIMARY KEY, dir_id INTEGER, name TEXT, size INTEGER, disk INTEGER, mtime REAL,
    category TEXT, ext TEXT, owner TEXT
);
CREATE TABLE type_totals (category TEXT PRIMARY KEY, bytes INTEGER, count INTEGER);
CREATE TABLE ext_totals (ext TEXT PRIMARY KEY, bytes INTEGER, count INTEGER);
CREATE TABLE owner_totals (kind TEXT PRIMARY KEY, bytes INTEGER);
"""
INDEXES = """
CREATE INDEX dirs_parent ON dirs(parent);
CREATE UNIQUE INDEX dirs_path ON dirs(path);
CREATE INDEX units_kind ON units(kind);
CREATE INDEX units_dir ON units(dir_id);
CREATE INDEX files_dir ON files(dir_id);
CREATE INDEX files_cat ON files(owner, category, disk);
CREATE INDEX files_size ON files(size);
"""


def data_dir() -> str:
    base = os.environ.get("DISK_CLEANER_DATA") or os.path.join(
        os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share"), "disk-cleaner")
    os.makedirs(base, exist_ok=True)
    return base


def scan_db_path() -> str:
    return os.path.join(data_dir(), "scan.db")


def save_scan(res: ScanResult, path: str | None = None) -> str:
    path = path or scan_db_path()
    tmp = path + ".new"
    for p in (tmp, tmp + "-journal"):
        if os.path.exists(p):
            os.unlink(p)
    con = sqlite3.connect(tmp)
    try:
        con.execute("PRAGMA journal_mode=OFF")
        con.execute("PRAGMA synchronous=OFF")
        con.executescript(SCHEMA)
        con.executemany(
            "INSERT INTO dirs VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            ((d.id, d.parent, d.path, d.size, d.count, d.direct_size, d.direct_count, d.mtime,
              d.newest, d.owner, int(d.unreadable)) for d in res.dirs))
        con.executemany(
            "INSERT INTO units (dir_id, kind, label, detail, owner_dir) VALUES (?,?,?,?,?)",
            ((u.dir_id, u.kind, u.label, u.detail, u.owner_dir) for u in res.units))
        con.executemany(
            "INSERT INTO files (dir_id, name, size, disk, mtime, category, ext, owner) VALUES (?,?,?,?,?,?,?,?)",
            ((f.dir_id, f.name, f.size, f.disk, f.mtime, f.category, f.ext, f.owner) for f in res.files))
        con.executemany("INSERT INTO type_totals VALUES (?,?,?)",
                        ((k, v[0], v[1]) for k, v in res.type_totals.items()))
        con.executemany("INSERT INTO ext_totals VALUES (?,?,?)",
                        ((k, v[0], v[1]) for k, v in res.ext_totals.items()))
        con.executemany("INSERT INTO owner_totals VALUES (?,?)", res.owner_totals.items())
        meta = {
            "roots": res.roots, "started": res.started, "finished": res.finished,
            "errors": res.errors, "cancelled": res.cancelled,
            "unreadable": res.unreadable[:2000], "unreadable_count": len(res.unreadable),
            "mounts": [m.__dict__ for m in res.mounts],
            "total_size": res.total_size, "file_count": res.dirs[0].count if res.dirs else 0,
            "dir_count": len(res.dirs), "freed": 0,
        }
        con.executemany("INSERT INTO meta VALUES (?,?)", ((k, json.dumps(v)) for k, v in meta.items()))
        con.executescript(INDEXES)
        con.commit()
    finally:
        con.close()
    os.replace(tmp, path)
    return path


class Store:
    """Read/update access to the saved scan. Safe to share between threads."""

    def __init__(self, path: str | None = None):
        self.path = path or scan_db_path()
        self.lock = threading.RLock()
        self.con: sqlite3.Connection | None = None
        self.reload()

    def reload(self) -> None:
        with self.lock:
            if self.con is not None:
                self.con.close()
                self.con = None
            if os.path.exists(self.path):
                self.con = sqlite3.connect(self.path, check_same_thread=False)
                self.con.row_factory = sqlite3.Row

    @property
    def has_scan(self) -> bool:
        return self.con is not None

    @contextmanager
    def cursor(self):
        with self.lock:
            if self.con is None:
                raise RuntimeError("no scan available yet")
            yield self.con

    def query(self, sql: str, args=()) -> list[dict]:
        with self.cursor() as con:
            return [dict(r) for r in con.execute(sql, args).fetchall()]

    def one(self, sql: str, args=()) -> dict | None:
        rows = self.query(sql, args)
        return rows[0] if rows else None

    def meta(self) -> dict:
        if not self.has_scan:
            return {}
        return {r["key"]: json.loads(r["value"]) for r in self.query("SELECT key, value FROM meta")}

    def set_meta(self, key: str, value) -> None:
        with self.cursor() as con:
            con.execute("INSERT OR REPLACE INTO meta VALUES (?,?)", (key, json.dumps(value)))
            con.commit()

    # -- path helpers ---------------------------------------------------------
    def dir_by_path(self, path: str) -> dict | None:
        return self.one("SELECT * FROM dirs WHERE path=?", (path,))

    def file_path(self, row: dict) -> str:
        d = self.one("SELECT path FROM dirs WHERE id=?", (row["dir_id"],))
        return os.path.join(d["path"], row["name"]) if d else row["name"]

    # -- keeping the saved scan in sync after deletions ------------------------
    def forget_path(self, path: str) -> int:
        """Remove a deleted file or folder from the saved scan and fix up totals.

        Returns the number of bytes that were attributed to it.
        """
        path = path.rstrip("/") or "/"
        with self.cursor() as con:
            d = con.execute("SELECT * FROM dirs WHERE path=?", (path,)).fetchone()
            if d is not None:
                base = path.rstrip("/")
                # Everything under the folder: paths between "base/" and "base0" ('0' sorts right after '/').
                sub = "SELECT id FROM dirs WHERE path=? OR (path >= ? AND path < ?)"
                like = (base + "/", base + "0")
                for row in con.execute(f"SELECT owner, SUM(direct_size) s FROM dirs WHERE id IN ({sub}) GROUP BY owner",
                                       (path, *like)).fetchall():
                    con.execute("UPDATE owner_totals SET bytes=MAX(0, bytes-?) WHERE kind=?", (row["s"], row["owner"]))
                self._subtract_file_totals(con, f"dir_id IN ({sub}) AND owner='user'", (path, *like))
                con.execute(f"DELETE FROM files WHERE dir_id IN ({sub})", (path, *like))
                con.execute(f"DELETE FROM units WHERE dir_id IN ({sub})", (path, *like))
                size, count, parent = d["size"], d["count"], d["parent"]
                con.execute("DELETE FROM dirs WHERE path=? OR (path >= ? AND path < ?)", (path, *like))
            else:
                parent_path, name = os.path.split(path)
                pd = con.execute("SELECT id, owner FROM dirs WHERE path=?", (parent_path,)).fetchone()
                if pd is None:
                    return 0
                f = con.execute("SELECT * FROM files WHERE dir_id=? AND name=?", (pd["id"], name)).fetchone()
                if f is None:
                    return 0
                size, count, parent = f["disk"], 1, pd["id"]
                if f["owner"] == "user":
                    self._subtract_file_totals(con, "id=?", (f["id"],))
                con.execute("UPDATE owner_totals SET bytes=MAX(0, bytes-?) WHERE kind=?", (size, pd["owner"]))
                con.execute("UPDATE dirs SET direct_size=MAX(0, direct_size-?), direct_count=MAX(0, direct_count-1) "
                            "WHERE id=?", (size, pd["id"]))
                con.execute("DELETE FROM files WHERE id=?", (f["id"],))
            # Walk up and shrink every ancestor.
            while parent is not None and parent >= 0:
                con.execute("UPDATE dirs SET size=MAX(0, size-?), count=MAX(0, count-?) WHERE id=?",
                            (size, count, parent))
                row = con.execute("SELECT parent FROM dirs WHERE id=?", (parent,)).fetchone()
                parent = row["parent"] if row else None
            freed = json.loads(con.execute("SELECT value FROM meta WHERE key='freed'").fetchone()["value"])
            total = json.loads(con.execute("SELECT value FROM meta WHERE key='total_size'").fetchone()["value"])
            con.execute("UPDATE meta SET value=? WHERE key='freed'", (json.dumps(freed + size),))
            con.execute("UPDATE meta SET value=? WHERE key='total_size'", (json.dumps(max(0, total - size)),))
            con.commit()
            return size

    @staticmethod
    def _subtract_file_totals(con, where: str, args) -> None:
        rows = con.execute(f"SELECT category, ext, SUM(disk) s, COUNT(*) n FROM files WHERE {where} "
                           f"GROUP BY category, ext", args).fetchall()
        for r in rows:
            con.execute("UPDATE type_totals SET bytes=MAX(0, bytes-?), count=MAX(0, count-?) WHERE category=?",
                        (r["s"], r["n"], r["category"]))
            con.execute("UPDATE ext_totals SET bytes=MAX(0, bytes-?), count=MAX(0, count-?) WHERE ext=?",
                        (r["s"], r["n"], r["ext"]))


def age_text(ts: float) -> str:
    secs = max(0, time.time() - ts)
    for unit, n in (("day", 86400), ("hour", 3600), ("minute", 60)):
        if secs >= n:
            v = int(secs // n)
            return f"{v} {unit}{'s' if v != 1 else ''} ago"
    return "just now"
