"""Local "tools" for the AI Advisor: find and check delete candidates.

All of this runs on the saved scan plus a few live checks, so it costs no API
requests. The model only sees the results.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time

from .. import desktop, models, trash
from ..classify import CATEGORY_LABELS, KINDS
from ..duplicates import DuplicateFinder, hashes_db_path
from ..scanner import human
from ..store import Store
from . import guard

MB = 1024 ** 2
DAY = 86400
MAX_CANDIDATES = 120
ENV_KINDS = ("venv", "conda_env", "node_modules", "pylib", "lang_lib")
ARCHIVE_SUFFIXES = (".tar.gz", ".tar.xz", ".tar.bz2", ".tar.zst", ".tgz", ".txz", ".zip", ".7z", ".rar", ".tar",
                    ".deb", ".rpm", ".appimage", ".iso", ".run", ".exe", ".msi", ".dmg")


def warn_for(owner: str, is_unit_root: bool) -> str:
    """Short warning shown before deleting something that may break software."""
    if owner == "system":
        return "System software"
    if owner == "toolchain":
        return "Part of a compiler/interpreter"
    if owner in ENV_KINDS and not is_unit_root:
        return "Inside an environment/library: deleting part of it can break it"
    return ""


def under(path: str, roots) -> bool:
    return any(path == r or path.startswith(r.rstrip("/") + "/") for r in roots)


def scanned_info(store: Store, path: str) -> dict | None:
    """Size/owner/warning for a path from the saved scan (None if never scanned)."""
    d = store.dir_by_path(path)
    if d is not None:
        u = store.one("SELECT * FROM units WHERE dir_id=? ORDER BY (owner_dir = dir_id) DESC LIMIT 1", (d["id"],))
        root = bool(u and u["owner_dir"] == u["dir_id"])
        return {"size": d["size"], "owner": d["owner"], "is_dir": True, "mtime": d["newest"],
                "warn": warn_for(d["owner"], root), "unit_kind": u["kind"] if root else ""}
    parent = store.dir_by_path(os.path.dirname(path))
    if parent is None:
        return None
    f = store.one("SELECT disk, mtime, owner FROM files WHERE dir_id=? AND name=?", (parent["id"], os.path.basename(path)))
    if f is None:
        return None
    return {"size": f["disk"], "owner": f["owner"], "is_dir": False, "mtime": f["mtime"],
            "warn": warn_for(parent["owner"], False), "unit_kind": ""}


class Collector:
    """Builds the candidate list for one review."""

    def __init__(self, store: Store, home: str | None = None, exclude: list[str] | None = None,
                 keep: list[str] | None = None, now: float | None = None):
        self.store = store
        self.home = (home or os.path.expanduser("~")).rstrip("/")
        self.exclude = exclude or []
        self.keep = keep or []
        self.now = now or time.time()
        self.items: dict[str, dict] = {}
        self.desktop_files = desktop.in_use()

    # -- helpers ---------------------------------------------------------------
    def short(self, path: str) -> str:
        return "~" + path[len(self.home):] if path == self.home or path.startswith(self.home + "/") else path

    def age_days(self, ts) -> int | None:
        return int((self.now - ts) // DAY) if ts else None

    def add(self, path: str, size: int, mtime, kind: str, source: str, *signals: str, proof: bool = False) -> None:
        """Add a candidate. ``proof`` = hard evidence it is redundant (kept duplicate, already extracted);
        personal files can only be suggested for Trash with proof."""
        if under(path, self.exclude) or under(path, self.keep) or guard.is_private(path):
            return
        if desktop.used_by(path, self.desktop_files):
            return  # e.g. the current wallpaper
        try:
            trash.check_deletable(path)
        except trash.DeleteError:
            return
        item = self.items.get(path)
        if item is None:
            self.items[path] = {"path": path, "size": int(size or 0), "mtime": mtime, "kind": kind,
                                "sources": [source], "signals": [s for s in signals if s], "proof": proof}
        else:
            item["proof"] = item["proof"] or proof
            item["sources"].append(source)
            item["signals"] += [s for s in signals if s and s not in item["signals"]]

    # -- collectors --------------------------------------------------------------
    def big_user_files(self, min_size: int = 100 * MB, limit: int = 40) -> None:
        for r in self.store.query(
                "SELECT d.path || '/' || f.name AS path, f.disk, f.mtime, f.category FROM files f "
                "JOIN dirs d ON d.id=f.dir_id WHERE f.owner='user' AND f.disk >= ? ORDER BY f.disk DESC LIMIT ?",
                (min_size, limit)):
            age = self.age_days(r["mtime"])
            self.add(r["path"], r["disk"], r["mtime"], CATEGORY_LABELS.get(r["category"], r["category"]),
                     "big_user_files", f"not modified for {age} days" if age and age >= 90 else "")

    def downloads_leftovers(self, min_size: int = 5 * MB, limit: int = 30) -> None:
        dl = os.path.join(self.home, "Downloads")
        for r in self.store.query(
                "SELECT d.path || '/' || f.name AS path, d.path AS dir, f.name, f.disk, f.mtime, f.category FROM files f "
                "JOIN dirs d ON d.id=f.dir_id WHERE (d.path = ? OR (d.path >= ? AND d.path < ?)) "
                "AND f.category IN ('archives', 'disk_images') AND f.disk >= ? ORDER BY f.disk DESC LIMIT ?",
                (dl, dl + "/", dl + "0", min_size, limit)):
            signals = ["installer/archive in Downloads"]
            lower = r["name"].lower()
            stem = next((r["name"][:-len(s)] for s in ARCHIVE_SUFFIXES if lower.endswith(s)), "")
            extracted = bool(stem) and os.path.isdir(os.path.join(r["dir"], stem))
            if extracted:
                signals.append(f"already extracted next to it: {stem}/")
            self.add(r["path"], r["disk"], r["mtime"], CATEGORY_LABELS.get(r["category"], r["category"]),
                     "downloads", *signals, proof=extracted)

    def duplicates(self, min_size: int = 10 * MB, limit: int = 20) -> None:
        if not os.path.exists(hashes_db_path()):
            return
        try:
            res = DuplicateFinder(self.store).results(limit=limit, min_size=min_size)
        except Exception:
            return
        for g in res["groups"]:
            # Only your own files: a copy inside an app/extension/library is part of that software.
            members = [m for m in g["members"] if (scanned_info(self.store, m["path"]) or {}).get("owner") == "user"]
            if len(members) < 2:
                continue
            members.sort(key=lambda m: (m["mtime"] or 0, len(m["path"])))
            original = members[0]["path"]
            for m in members[1:]:
                self.add(m["path"], g["size"], m["mtime"], "Duplicate file", "duplicates",
                         f"byte-identical copy of {self.short(original)} (that one is kept)", proof=True)

    def stale_envs(self, stale_days: int = 90, limit: int = 30) -> None:
        rows = self.store.query(
            "SELECT u.kind, u.label, u.detail, d.path, d.size, d.newest FROM units u JOIN dirs d ON d.id=u.dir_id "
            "WHERE u.kind IN ('venv', 'conda_env', 'node_modules') AND u.owner_dir = u.dir_id "
            "ORDER BY d.size DESC")
        n = 0
        for r in rows:
            signals = []
            age = self.age_days(r["newest"])
            if age is not None and age >= stale_days:
                signals.append(f"nothing inside changed for {age} days")
            if r["kind"] == "venv":
                base = _venv_base(r["path"])
                if base and not os.path.isdir(base):
                    signals.append(f"broken: its Python ({base}) no longer exists")
            if r["kind"] == "node_modules":
                signals.append("reinstallable with npm install")
            if len(signals) <= (1 if r["kind"] == "node_modules" else 0):
                continue
            self.add(r["path"], r["size"], r["newest"], KINDS.get(r["kind"], r["kind"]), "stale_envs",
                     *signals, f"python {r['detail']}" if r["kind"] == "venv" and r["detail"] else "")
            n += 1
            if n >= limit:
                break

    def caches_and_build(self, min_size: int = 50 * MB, limit: int = 30) -> None:
        for kind, signal in (("cache", "cache: re-created automatically when needed"),
                             ("build", "build output/bytecode: re-created on next build"),
                             ("logs", "log files")):
            for r in self.store.query(
                    "SELECT u.label, d.path, d.size, d.newest FROM units u JOIN dirs d ON d.id=u.dir_id "
                    "WHERE u.kind=? AND u.owner_dir = u.dir_id AND u.label != '~/.cache' AND d.size >= ? "
                    "ORDER BY d.size DESC LIMIT ?", (kind, min_size, limit)):
                age = self.age_days(r["newest"])
                self.add(r["path"], r["size"], r["newest"], KINDS.get(kind, kind), kind, signal,
                         f"{r['label']}" if r["label"] and "/" not in r["label"] else "",
                         f"last change {age} days ago" if age is not None else "")

    def unused_models(self, stale_days: int = 60, min_size: int = 200 * MB, limit: int = 25) -> None:
        try:
            groups = models.all_models(self.store)["groups"]
        except Exception:
            return
        items = [(g["source"], m) for g in groups for m in g["items"]
                 if m.get("delete", {}).get("kind") == "path" and m["size"] >= min_size]
        items.sort(key=lambda x: -x[1]["size"])
        for source, m in items[:limit]:
            age = self.age_days(m.get("mtime"))
            if age is None or age < stale_days:
                continue
            self.add(m["path"], m["size"], m.get("mtime"), f"AI model ({source})", "models",
                     f"{m['name']} {m.get('detail') or ''}".strip(), f"not used/changed for {age} days")

    def collect(self) -> list[dict]:
        self.big_user_files()
        self.downloads_leftovers()
        self.duplicates()
        self.stale_envs()
        self.caches_and_build()
        self.unused_models()
        return self.finish()

    def collect_folder(self, folder: str, limit: int = 40) -> list[dict]:
        """Candidates for "ask AI about this folder": its biggest children."""
        d = self.store.dir_by_path(folder)
        if d is None:
            raise ValueError(f"Folder not in the saved scan: {folder}")
        units = {u["dir_id"]: u for u in self.store.query(
            "SELECT u.* FROM units u JOIN dirs d ON d.id=u.dir_id WHERE d.parent=?", (d["id"],))}
        for c in self.store.query("SELECT * FROM dirs WHERE parent=? ORDER BY size DESC LIMIT ?", (d["id"], limit)):
            u = units.get(c["id"])
            kind = KINDS.get(u["kind"], u["kind"]) if u else KINDS.get(c["owner"], c["owner"])
            age = self.age_days(c["newest"])
            self.add(c["path"], c["size"], c["newest"], f"folder · {kind}", "folder",
                     f"{c['count']} files", f"newest change {age} days ago" if age is not None else "",
                     f"{u['label']} {u['detail'] or ''}".strip() if u else "")
        for f in self.store.query("SELECT name, disk, mtime, category, owner FROM files WHERE dir_id=? "
                                  "ORDER BY disk DESC LIMIT ?", (d["id"], limit // 2)):
            age = self.age_days(f["mtime"])
            self.add(os.path.join(folder, f["name"]), f["disk"], f["mtime"],
                     CATEGORY_LABELS.get(f["category"], f["category"]) if f["owner"] == "user" else KINDS.get(f["owner"], f["owner"]),
                     "folder", f"modified {age} days ago" if age is not None else "")
        return self.finish()

    def finish(self) -> list[dict]:
        """Drop nested duplicates, run live checks, assign ids."""
        paths = sorted(self.items, key=len)
        kept: list[str] = []
        for p in paths:
            if not any(p.startswith(k.rstrip("/") + "/") for k in kept):
                kept.append(p)
        items = sorted((self.items[p] for p in kept), key=lambda i: -i["size"])[:MAX_CANDIDATES]
        opened = open_paths()
        git_cache: dict[str, str | None] = {}
        out = []
        for item in items:
            path = item["path"]
            if not os.path.lexists(path):
                continue
            info = scanned_info(self.store, path)
            if info is None:
                continue
            item["warn"] = info["warn"]
            item["owner"] = info["owner"]
            item["is_dir"] = info["is_dir"]
            if any(o == path or o.startswith(path.rstrip("/") + "/") for o in opened):
                item["signals"].append("IN USE: a running program has files here open")
                item["in_use"] = True
            dirty = git_changes(path, git_cache, self.home)
            if dirty:
                item["signals"].append(f"git: {dirty}")
                item["git_dirty"] = True
            out.append(item)
        for i, item in enumerate(out, 1):
            item["id"] = f"c{i}"
        return out

    def brief_item(self, item: dict) -> dict:
        """What the model sees for one candidate."""
        return {"id": item["id"], "path": self.short(item["path"]) + ("/" if item.get("is_dir") else ""),
                "size": human(item["size"]), "bytes": item["size"], "kind": item["kind"],
                "age_days": self.age_days(item["mtime"]), "signals": item["signals"],
                **({"warning": item["warn"]} if item.get("warn") else {})}


def _venv_base(path: str) -> str:
    try:
        with open(os.path.join(path, "pyvenv.cfg"), encoding="utf-8", errors="replace") as fh:
            for line in fh:
                k, _, v = line.partition("=")
                if k.strip() == "home":
                    return v.strip()
    except OSError:
        pass
    return ""


def open_paths() -> set[str]:
    """Files currently open by this user's processes (from /proc/*/fd)."""
    out: set[str] = set()
    try:
        pids = [p for p in os.listdir("/proc") if p.isdigit()]
    except OSError:
        return out
    for pid in pids:
        fd_dir = f"/proc/{pid}/fd"
        try:
            fds = os.listdir(fd_dir)
        except OSError:
            continue
        for fd in fds:
            try:
                target = os.readlink(f"{fd_dir}/{fd}")
            except OSError:
                continue
            if target.startswith("/"):
                out.add(target.removesuffix(" (deleted)"))
    return out


def git_root(path: str, stop: str) -> str | None:
    p = path if os.path.isdir(path) else os.path.dirname(path)
    while p and p != "/" and len(p) >= len(stop):
        if os.path.exists(os.path.join(p, ".git")):
            return p
        p = os.path.dirname(p)
    return None


def git_changes(path: str, cache: dict, home: str) -> str:
    """Short description of uncommitted/untracked git work at ``path`` ("" if none)."""
    if not shutil.which("git"):
        return ""
    root = git_root(path, home)
    if root is None:
        return ""
    key = path
    if key in cache:
        return cache[key] or ""
    try:
        res = subprocess.run(["git", "-C", root, "status", "--porcelain", "--", os.path.relpath(path, root)],
                             capture_output=True, text=True, timeout=10)
        lines = [ln for ln in res.stdout.splitlines() if ln.strip()] if res.returncode == 0 else []
    except (OSError, subprocess.SubprocessError):
        lines = []
    msg = ""
    if lines:
        untracked = sum(1 for ln in lines if ln.startswith("??"))
        changed = len(lines) - untracked
        parts = [f"{changed} uncommitted change(s)" if changed else "", f"{untracked} untracked file(s)" if untracked else ""]
        msg = " and ".join(p for p in parts if p) + f" in repo {os.path.basename(root)}"
    cache[key] = msg
    return msg


# -- disk-level context and growth since the last review ------------------------
def context(store: Store, home: str) -> dict:
    meta = store.meta()
    disks = []
    for m in meta.get("mounts", []):
        try:
            du = shutil.disk_usage(m["path"])
        except OSError:
            continue
        disks.append({"mount": m["path"], "size": human(du.total), "used": human(du.used), "free": human(du.free),
                      "used_pct": round(100 * du.used / du.total) if du.total else 0})
    owners = {KINDS.get(r["kind"], r["kind"]): human(r["bytes"]) for r in
              store.query("SELECT * FROM owner_totals WHERE bytes > 0 ORDER BY bytes DESC")}
    types = {CATEGORY_LABELS.get(r["category"], r["category"]): f"{human(r['bytes'])} in {r['count']} files" for r in
             store.query("SELECT * FROM type_totals WHERE bytes > 0 ORDER BY bytes DESC LIMIT 10")}
    return {"disks": disks, "space_by_kind": owners, "your_files_by_type": types,
            "last_scan_age_hours": round((time.time() - meta["finished"]) / 3600, 1) if meta.get("finished") else None}


def snapshot(store: Store, min_size: int = 200 * MB, max_depth: int = 6) -> dict[str, int]:
    rows = store.query("SELECT path, size FROM dirs WHERE size >= ? ORDER BY size DESC LIMIT 3000", (min_size,))
    return {r["path"]: r["size"] for r in rows if r["path"].count("/") <= max_depth}


def growth(previous: dict[str, int], current: dict[str, int], min_delta: int = 200 * MB, limit: int = 15) -> list[dict]:
    if not previous:
        return []
    out = []
    for path, size in current.items():
        before = previous.get(path, 0)
        if size - before >= min_delta:
            out.append({"path": path, "grew_by": size - before, "now": size, "new": path not in previous})
    out.sort(key=lambda g: -g["grew_by"])
    # Keep the deepest folder that explains the growth, not every ancestor.
    kept: list[dict] = []
    for g in out:
        if any(k["path"].startswith(g["path"].rstrip("/") + "/") and k["grew_by"] >= 0.8 * g["grew_by"] for k in out):
            continue
        kept.append(g)
    return kept[:limit]


def load_json(path: str, default):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return default


def save_json(path: str, data) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=1)
    os.replace(tmp, path)


SAFE_ID = re.compile(r"^c\d{1,4}$")
