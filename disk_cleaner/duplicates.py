"""Duplicate file finder.

1. Group candidate files by exact size (cheap, from the saved scan).
2. Within each size group, hash a sample (first + last 4 KB).
3. Within matching samples, hash the whole file (BLAKE2b).

Hashes are cached by (path, size, mtime) in ``hashes.db`` so later runs only
hash new or changed files. Results stay saved until the next run.
"""

from __future__ import annotations

import hashlib
import os
import sqlite3
import threading
import time
from collections import defaultdict

from .store import Store, data_dir

SAMPLE = 4096
CHUNK = 1024 * 1024

SCHEMA = """
CREATE TABLE IF NOT EXISTS hashes (path TEXT PRIMARY KEY, size INTEGER, mtime REAL, sample TEXT, full TEXT);
CREATE TABLE IF NOT EXISTS groups (id INTEGER PRIMARY KEY, hash TEXT, size INTEGER, count INTEGER);
CREATE TABLE IF NOT EXISTS members (group_id INTEGER, path TEXT, mtime REAL);
CREATE TABLE IF NOT EXISTS info (key TEXT PRIMARY KEY, value TEXT);
CREATE INDEX IF NOT EXISTS members_group ON members(group_id);
"""


def hashes_db_path() -> str:
    return os.path.join(data_dir(), "hashes.db")


def _sample_hash(path: str, size: int) -> str:
    h = hashlib.blake2b(digest_size=16)
    with open(path, "rb") as fh:
        h.update(fh.read(SAMPLE))
        if size > 2 * SAMPLE:
            fh.seek(size - SAMPLE)
            h.update(fh.read(SAMPLE))
    return h.hexdigest()


def _full_hash(path: str, cancel: threading.Event, progress) -> str | None:
    h = hashlib.blake2b(digest_size=32)
    with open(path, "rb") as fh:
        while True:
            if cancel.is_set():
                return None
            block = fh.read(CHUNK)
            if not block:
                break
            h.update(block)
            progress.bytes += len(block)
    return h.hexdigest()


class DupProgress:
    def __init__(self):
        self.phase = "idle"
        self.done = 0
        self.total = 0
        self.bytes = 0
        self.error = ""

    def snapshot(self) -> dict:
        return dict(self.__dict__)


class DuplicateFinder:
    def __init__(self, store: Store, db_path: str | None = None, min_size: int = 1024,
                 include_models: bool = True):
        self.store = store
        self.db_path = db_path or hashes_db_path()
        self.min_size = max(1, int(min_size))
        self.include_models = include_models
        self.progress = DupProgress()
        self.cancel = threading.Event()
        self.thread: threading.Thread | None = None
        with self._db() as con:
            con.executescript(SCHEMA)

    def _db(self) -> sqlite3.Connection:
        con = sqlite3.connect(self.db_path, timeout=30)
        con.row_factory = sqlite3.Row
        return con

    @property
    def running(self) -> bool:
        return self.thread is not None and self.thread.is_alive()

    def start(self) -> None:
        if self.running:
            return
        self.cancel.clear()
        self.progress = DupProgress()
        self.thread = threading.Thread(target=self._run_safe, name="duplicates", daemon=True)
        self.thread.start()

    def _run_safe(self) -> None:
        try:
            self.run()
        except Exception as exc:  # shown in the UI
            self.progress.error = str(exc)
            self.progress.phase = "error"

    def candidates(self) -> list[tuple[str, int, float]]:
        owner_filter = "(f.owner = 'user' OR f.category = 'models')" if self.include_models else "f.owner = 'user'"
        rows = self.store.query(
            "SELECT d.path || '/' || f.name AS path, f.size, f.mtime FROM files f JOIN dirs d ON d.id = f.dir_id "
            f"WHERE {owner_filter} AND f.size >= ? AND f.size IN ("
            f"  SELECT f2.size FROM files f2 WHERE {owner_filter.replace('f.', 'f2.')} AND f2.size >= ? "
            "  GROUP BY f2.size HAVING COUNT(*) > 1)", (self.min_size, self.min_size))
        return [(r["path"], r["size"], r["mtime"]) for r in rows]

    def run(self) -> None:
        prog = self.progress
        prog.phase = "collecting"
        files = self.candidates()
        by_size: dict[int, list[tuple[str, float]]] = defaultdict(list)
        meta: dict[str, tuple[int, float]] = {}
        for path, size, mtime in files:
            by_size[size].append((path, mtime))
            meta[path] = (size, mtime)
        con = self._db()
        cache = {r["path"]: r for r in con.execute("SELECT * FROM hashes")}
        new_rows = []

        def cached(path, size, mtime, field):
            r = cache.get(path)
            if r is not None and r["size"] == size and abs(r["mtime"] - mtime) < 1e-6 and r[field]:
                return r[field]
            return None

        # Phase 1: sample hashes.
        prog.phase = "sampling"
        prog.total = sum(len(v) for v in by_size.values())
        samples: dict[tuple[int, str], list[tuple[str, float]]] = defaultdict(list)
        sample_of: dict[str, str] = {}
        for size, members in by_size.items():
            for path, mtime in members:
                if self.cancel.is_set():
                    prog.phase = "cancelled"
                    return
                prog.done += 1
                h = cached(path, size, mtime, "sample")
                if h is None:
                    try:
                        h = _sample_hash(path, size)
                    except OSError:
                        continue
                sample_of[path] = h
                samples[(size, h)].append((path, mtime))

        # Phase 2: full hashes where samples collide (small files: the sample is the whole file).
        prog.phase = "hashing"
        to_hash = [(size, m) for (size, _), m in samples.items() if len(m) > 1]
        prog.done, prog.total = 0, sum(len(m) for _, m in to_hash)
        groups: dict[tuple[int, str], list[tuple[str, float]]] = defaultdict(list)
        for size, members in to_hash:
            for path, mtime in members:
                if self.cancel.is_set():
                    prog.phase = "cancelled"
                    return
                prog.done += 1
                if size <= 2 * SAMPLE:
                    full = "s:" + sample_of[path]
                else:
                    full = cached(path, size, mtime, "full")
                    if full is None:
                        try:
                            full = _full_hash(path, self.cancel, prog)
                        except OSError:
                            continue
                        if full is None:
                            prog.phase = "cancelled"
                            return
                new_rows.append((path, size, mtime, sample_of[path], full))
                groups[(size, full)].append((path, mtime))
        # Remember sample hashes for files that didn't need a full hash, too.
        hashed = {r[0] for r in new_rows}
        for path, h in sample_of.items():
            if path not in hashed:
                size, mtime = meta[path]
                prev = cached(path, size, mtime, "full")
                new_rows.append((path, size, mtime, h, prev))

        prog.phase = "saving"
        with con:
            con.execute("DELETE FROM hashes")  # keep only current candidates: no stale paths pile up
            con.executemany("INSERT OR REPLACE INTO hashes VALUES (?,?,?,?,?)", new_rows)
            con.execute("DELETE FROM groups")
            con.execute("DELETE FROM members")
            for (size, full), members in groups.items():
                if len(members) < 2:
                    continue
                cur = con.execute("INSERT INTO groups (hash, size, count) VALUES (?,?,?)", (full, size, len(members)))
                con.executemany("INSERT INTO members VALUES (?,?,?)", [(cur.lastrowid, p, m) for p, m in members])
            con.execute("INSERT OR REPLACE INTO info VALUES ('finished', ?)", (str(time.time()),))
            con.execute("INSERT OR REPLACE INTO info VALUES ('min_size', ?)", (str(self.min_size),))
        con.close()
        prog.phase = "done"

    def results(self, offset: int = 0, limit: int = 100, min_size: int = 0) -> dict:
        con = self._db()
        try:
            info = {r["key"]: r["value"] for r in con.execute("SELECT * FROM info")}
            rows = con.execute(
                "SELECT g.*, (g.count - 1) * g.size AS wasted FROM groups g WHERE g.size >= ? "
                "ORDER BY wasted DESC LIMIT ? OFFSET ?", (min_size, limit * 2, offset)).fetchall()
            out = []
            for g in rows:
                members = [dict(m) for m in con.execute("SELECT path, mtime FROM members WHERE group_id=?", (g["id"],))]
                members = [m for m in members if os.path.exists(m["path"])]  # drop ones deleted since
                if len(members) < 2:
                    continue
                out.append({"id": g["id"], "size": g["size"], "count": len(members),
                            "wasted": (len(members) - 1) * g["size"], "members": members})
                if len(out) >= limit:
                    break
            totals = con.execute("SELECT COUNT(*) n, COALESCE(SUM((count - 1) * size), 0) w FROM groups WHERE size >= ?",
                                 (min_size,)).fetchone()
        finally:
            con.close()
        return {"groups": out, "group_count": totals["n"], "wasted": totals["w"],
                "finished": float(info["finished"]) if "finished" in info else None,
                "min_size": int(info.get("min_size", self.min_size))}
