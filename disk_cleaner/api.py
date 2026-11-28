"""Local JSON API used by the desktop window.

Listens on 127.0.0.1 only; every /api/ call must carry the session token
(``X-Token`` header), so other programs or web pages can't drive it.
"""

from __future__ import annotations

import json
import mimetypes
import os
import secrets
import shutil
import threading
import time
import traceback
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from .classify import CATEGORY_LABELS, KINDS
from .cli import ScanLock, load_settings, run_scan
from .scanner import Progress
from .store import Store, scan_db_path

STATIC_DIR = os.path.join(os.path.dirname(__file__), "static")


class ApiError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


class ScanManager:
    """Runs scans in a background thread and reloads the store when done."""

    def __init__(self, store: Store):
        self.store = store
        self.progress = Progress()
        self.cancel = threading.Event()
        self.thread: threading.Thread | None = None
        self.error = ""
        self.db_mtime = self._db_mtime()

    def _db_mtime(self) -> float:
        try:
            return os.path.getmtime(self.store.path)
        except OSError:
            return 0.0

    @property
    def running(self) -> bool:
        return self.thread is not None and self.thread.is_alive()

    def start(self) -> None:
        if self.running:
            raise ApiError(409, "A scan is already running.")
        lock = ScanLock()
        if not lock.acquire():
            raise ApiError(409, "The background service is scanning right now. Results will appear when it finishes.")
        self.cancel.clear()
        self.error = ""
        self.progress = Progress()
        settings = load_settings()

        def work():
            try:
                _, path = run_scan(settings["roots"], settings["exclude"], self.progress, self.cancel,
                                   self.store.path)
                if path:
                    self.store.reload()
                    self.db_mtime = self._db_mtime()
            except Exception as exc:  # surfaced to the UI
                self.error = str(exc)
                traceback.print_exc()
            finally:
                lock.release()

        self.thread = threading.Thread(target=work, name="scan", daemon=True)
        self.thread.start()

    def check_external_update(self) -> None:
        """Pick up a scan saved by the background service."""
        if self.running:
            return
        mtime = self._db_mtime()
        if mtime and mtime != self.db_mtime:
            self.store.reload()
            self.db_mtime = mtime

    def service_scanning(self) -> bool:
        if self.running:
            return False
        lock = ScanLock()
        if lock.acquire():
            lock.release()
            return False
        return True


class App:
    """Holds shared state and implements the API endpoints."""

    def __init__(self, db_path: str | None = None):
        self.token = secrets.token_urlsafe(24)
        self.store = Store(db_path or scan_db_path())
        self.scans = ScanManager(self.store)
        self.routes = {
            ("GET", "/api/status"): self.status,
            ("POST", "/api/scan"): self.start_scan,
            ("POST", "/api/scan/cancel"): self.cancel_scan,
            ("GET", "/api/summary"): self.summary,
            ("GET", "/api/tree"): self.tree,
        }

    # -- helpers ---------------------------------------------------------
    def need_scan(self):
        if not self.store.has_scan:
            raise ApiError(404, "No scan yet")

    @staticmethod
    def live_mounts(meta: dict) -> list[dict]:
        out = []
        for m in meta.get("mounts", []):
            try:
                du = shutil.disk_usage(m["path"])
                out.append({"path": m["path"], "fstype": m["fstype"], "total": du.total,
                            "used": du.used, "free": du.free})
            except OSError:
                pass
        return out

    @staticmethod
    def drop_containers(items: list[dict], share: float = 0.5) -> list[dict]:
        """Drop a folder when a listed sub-folder accounts for most of its size."""
        out = []
        for item in items:
            prefix = item["path"].rstrip("/") + "/"
            inner = sum(o["size"] for o in items if o["path"].startswith(prefix)
                        and not any(o["path"].startswith(x["path"].rstrip("/") + "/") for x in items
                                    if x is not o and x["path"].startswith(prefix)))
            if inner < share * item["size"]:
                out.append(item)
        return out

    @staticmethod
    def warn_for(owner: str, is_unit_root: bool) -> str:
        """Short warning shown before deleting something that may break software."""
        if owner == "system":
            return "System software"
        if owner == "toolchain":
            return "Part of a compiler/interpreter"
        if owner in ("venv", "conda_env", "pylib", "node_modules", "lang_lib") and not is_unit_root:
            return "Inside an environment/library: deleting part of it can break it"
        return ""

    # -- endpoints -------------------------------------------------------
    def status(self, q, body):
        self.scans.check_external_update()
        meta = self.store.meta()
        return {
            "has_scan": self.store.has_scan,
            "scanning": self.scans.running,
            "service_scanning": self.scans.service_scanning(),
            "progress": self.scans.progress.snapshot(),
            "error": self.scans.error,
            "last_scan": meta.get("finished"),
            "now": time.time(),
        }

    def start_scan(self, q, body):
        self.scans.start()
        return {"ok": True}

    def cancel_scan(self, q, body):
        self.scans.cancel.set()
        return {"ok": True}

    def summary(self, q, body):
        self.need_scan()
        meta = self.store.meta()
        s = self.store
        by_type = [{"key": r["category"], "label": CATEGORY_LABELS.get(r["category"], r["category"]),
                    "bytes": r["bytes"], "count": r["count"]}
                   for r in s.query("SELECT * FROM type_totals WHERE bytes > 0 ORDER BY bytes DESC")]
        by_owner = [{"key": r["kind"], "label": KINDS.get(r["kind"], r["kind"]), "bytes": r["bytes"]}
                    for r in s.query("SELECT * FROM owner_totals WHERE bytes > 0 ORDER BY bytes DESC")]
        top_items = s.query(
            "SELECT d.path, d.size, d.newest, u.kind, u.label, u.detail FROM units u JOIN dirs d ON d.id = u.dir_id "
            "WHERE u.owner_dir = u.dir_id AND u.kind NOT IN ('system', 'temp') AND u.label != '~/.cache' "
            "ORDER BY d.size DESC LIMIT 80")
        top_items = self.drop_containers(top_items)[:25]
        for item in top_items:
            item["kind_label"] = KINDS.get(item["kind"], item["kind"])
        top_files = s.query(
            "SELECT d.path || '/' || f.name AS path, f.disk AS size, f.mtime, f.category, f.owner "
            "FROM files f JOIN dirs d ON d.id = f.dir_id ORDER BY f.disk DESC LIMIT 25")
        for f in top_files:
            f["category_label"] = CATEGORY_LABELS.get(f["category"], f["category"])
            f["owner_label"] = KINDS.get(f["owner"], f["owner"])

        def total(kind):
            r = s.one("SELECT bytes FROM owner_totals WHERE kind=?", (kind,))
            return r["bytes"] if r else 0

        venvs = s.one("SELECT COUNT(*) n, COALESCE(SUM(d.size),0) b FROM units u JOIN dirs d ON d.id=u.dir_id "
                      "WHERE u.kind IN ('venv','conda_env') AND u.owner_dir = u.dir_id")
        quick = {
            "cache": total("cache"), "build": total("build"), "trash": total("trash"),
            "node_modules": total("node_modules"), "logs": total("logs"),
            "venvs": {"count": venvs["n"], "bytes": venvs["b"]},
        }
        return {
            "scan": {k: meta.get(k) for k in ("roots", "started", "finished", "total_size", "file_count",
                                              "dir_count", "unreadable_count", "errors", "freed")},
            "mounts": self.live_mounts(meta),
            "by_type": by_type, "by_owner": by_owner,
            "top_items": top_items, "top_files": top_files, "quick": quick,
        }

    def tree(self, q, body):
        self.need_scan()
        s = self.store
        path = q.get("path") or ""
        node = s.dir_by_path(path) if path else s.one("SELECT * FROM dirs WHERE parent=-1 ORDER BY id LIMIT 1")
        if node is None:
            raise ApiError(404, f"Folder not in the saved scan: {path}")
        units = {u["dir_id"]: u for u in s.query(
            "SELECT u.* FROM units u JOIN dirs d ON d.id=u.dir_id WHERE d.parent=? OR d.id=?", (node["id"], node["id"]))}

        def describe(d):
            u = units.get(d["id"])
            unit_root = bool(u and u["owner_dir"] == u["dir_id"])
            return {
                "path": d["path"], "name": os.path.basename(d["path"]) or "/", "size": d["size"], "count": d["count"],
                "newest": d["newest"], "owner": d["owner"], "owner_label": KINDS.get(d["owner"], d["owner"]),
                "unit": ({"kind": u["kind"], "label": u["label"], "detail": u["detail"],
                          "kind_label": KINDS.get(u["kind"], u["kind"])} if u else None),
                "unreadable": bool(d["unreadable"]), "warn": self.warn_for(d["owner"], unit_root),
            }

        children = [describe(d) for d in s.query("SELECT * FROM dirs WHERE parent=? ORDER BY size DESC", (node["id"],))]
        more_dirs = 0
        if len(children) > 300:
            more_dirs = len(children) - 300
            children = children[:300]
        files = s.query("SELECT name, size, disk, mtime, category, owner FROM files WHERE dir_id=? ORDER BY disk DESC LIMIT 300",
                        (node["id"],))
        listed = sum(f["disk"] for f in files)
        for f in files:
            f["path"] = os.path.join(node["path"], f["name"])
            f["category_label"] = CATEGORY_LABELS.get(f["category"], f["category"])
            f["warn"] = self.warn_for(f["owner"], False)
        rest = max(0, node["direct_size"] - listed)
        crumbs = []
        p = node["path"]
        while True:
            crumbs.append({"path": p, "name": os.path.basename(p) or "/"})
            parent = os.path.dirname(p)
            if parent == p or s.dir_by_path(parent) is None:
                break
            p = parent
        me = describe(node)
        return {"node": me, "crumbs": crumbs[::-1], "children": children, "more_dirs": more_dirs,
                "files": files, "other_files": {"size": rest, "count": max(0, node["direct_count"] - len(files))}}


def make_handler(app: App):
    class Handler(BaseHTTPRequestHandler):
        server_version = "DiskCleaner"

        def log_message(self, fmt, *args):  # keep the terminal quiet
            if os.environ.get("DISK_CLEANER_DEBUG"):
                super().log_message(fmt, *args)

        def _send(self, status: int, payload: bytes, ctype: str):
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(payload)

        def _json(self, status: int, obj):
            self._send(status, json.dumps(obj).encode(), "application/json")

        def _handle(self, method: str):
            url = urlparse(self.path)
            if not url.path.startswith("/api/"):
                return self._static(url.path)
            if not secrets.compare_digest(self.headers.get("X-Token", ""), app.token):
                return self._json(403, {"error": "bad token"})
            fn = app.routes.get((method, url.path))
            if fn is None:
                return self._json(404, {"error": "not found"})
            body = {}
            if method == "POST":
                if self.headers.get("Content-Type", "").split(";")[0] != "application/json":
                    return self._json(415, {"error": "JSON required"})
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n) or b"{}") if n else {}
            q = {k: v[-1] for k, v in parse_qs(url.query).items()}
            try:
                self._json(200, fn(q, body))
            except ApiError as exc:
                self._json(exc.status, {"error": str(exc)})
            except Exception as exc:
                traceback.print_exc()
                self._json(500, {"error": f"{type(exc).__name__}: {exc}"})

        def _static(self, path: str):
            if path in ("", "/"):
                path = "/index.html"
            full = os.path.realpath(os.path.join(STATIC_DIR, path.lstrip("/")))
            if not full.startswith(os.path.realpath(STATIC_DIR) + os.sep) or not os.path.isfile(full):
                return self._send(404, b"not found", "text/plain")
            with open(full, "rb") as fh:
                data = fh.read()
            ctype = mimetypes.guess_type(full)[0] or "application/octet-stream"
            self._send(200, data, ctype)

        def do_GET(self):
            self._handle("GET")

        def do_POST(self):
            self._handle("POST")

    return Handler


def serve(app: App, port: int = 0) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer(("127.0.0.1", port), make_handler(app))
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, name="api", daemon=True).start()
    return server


__all__ = ["App", "ApiError", "serve", "HTTPStatus"]
