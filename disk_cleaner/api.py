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
import subprocess
import threading
import time
import traceback
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, urlparse

from .classify import CATEGORY_LABELS, KINDS
from .cli import ScanLock, load_settings, run_scan, save_settings
from .scanner import Progress
from . import apps as appsmod
from .admin import AdminError, AdminSession
from . import desktop, models, service, trash
from .ai import advisor as ai_advisor
from .ai import chat as ai_chat_mod
from .ai import guard as ai_guard
from .ai import config as ai_config
from .ai.budget import Budget
from .ai.gemini import Gemini, GeminiError
from .ai.tools import warn_for as _warn_for
from .duplicates import DuplicateFinder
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


class AiManager:
    """Runs AI reviews in a background thread (one at a time)."""

    def __init__(self, store: Store):
        self.store = store
        self.thread: threading.Thread | None = None
        self.error = ""
        self.last_id = ""
        self.focus = ""

    @property
    def running(self) -> bool:
        return self.thread is not None and self.thread.is_alive()

    def start(self, focus: str | None) -> None:
        if self.running:
            raise ApiError(409, "An AI review is already running.")
        if not ai_config.api_key():
            raise ApiError(400, "No Gemini API key. Add GEMINI_API_KEY=... to the .env file.")
        self.error = ""
        self.focus = focus or ""

        def work():
            try:
                report = ai_advisor.Advisor(self.store).review(kind="manual", focus=focus)
                self.last_id = report["id"]
            except (ai_advisor.AdvisorError, GeminiError) as exc:
                self.error = str(exc)
            except Exception as exc:  # surfaced to the UI
                self.error = f"{type(exc).__name__}: {exc}"
                traceback.print_exc()

        self.thread = threading.Thread(target=work, name="ai-review", daemon=True)
        self.thread.start()


class Raw:
    """A non-JSON response (e.g. an icon)."""

    def __init__(self, data: bytes, ctype: str):
        self.data, self.ctype = data, ctype


class AppsManager:
    """Caches the installed-apps listing and runs uninstall/clean-up jobs."""

    TTL = 120

    def __init__(self, store: Store, scans: "ScanManager", admin: AdminSession, on_change=lambda: None):
        self.store = store
        self.scans = scans
        self.admin = admin
        self.on_change = on_change
        self.lock = threading.Lock()
        self.data: dict | None = None
        self.job: dict = {"running": False}
        self.thread: threading.Thread | None = None

    def get(self, fresh: bool = False) -> dict:
        with self.lock:
            if fresh or self.data is None or time.time() - self.data["collected"] > self.TTL:
                self.data = appsmod.Apps(self.store).collect()
            return self.data

    def invalidate(self) -> None:
        with self.lock:
            self.data = None

    def find(self, item_id: str) -> dict:
        data = self.get()
        for a in data["apps"]:
            if a["id"] == item_id:
                return a
        for items in data["packages"].values():
            for p in items:
                if p["id"] == item_id:
                    return p
        raise ApiError(404, "That app or package is no longer installed. Refresh the list.")

    def plan(self, item_id: str, remove_data: bool) -> dict:
        try:
            if item_id.startswith("system:"):
                return appsmod.plan_system(item_id.split(":", 1)[1], self.get()["system"])
            data = self.get()
            debs = {p["name"]: p for p in data["packages"]["apt"]}
            return appsmod.plan_uninstall(self.find(item_id), remove_data, apps_debs=debs)
        except appsmod.PlanError as exc:
            raise ApiError(400, str(exc)) from exc

    def start(self, plan: dict) -> None:
        if self.thread is not None and self.thread.is_alive():
            raise ApiError(409, "Another install/clean-up action is still running.")
        self.job = {"running": True, "id": plan["id"], "name": plan["name"], "status": "Starting…",
                    "started": time.time(), "ok": None, "error": ""}

        def log(line):
            self.job["status"] = line

        def work():
            try:
                res = appsmod.execute(plan, admin=self.admin, log=log)
                self.job.update(ok=res["ok"], error=res.get("error", ""), errors=res.get("errors", []))
                if res["ok"]:
                    trash.log_action("uninstall" if not plan["id"].startswith("system:") else plan["id"].replace(":", "_"),
                                     path=f"{plan['source']}:{plan['name']}", size=plan.get("size", 0))
                    for p in res.get("moved", []):
                        try:
                            self.store.forget_path(trash.real_target(p))
                        except Exception:
                            pass
            except Exception as exc:  # surfaced to the UI
                self.job.update(ok=False, error=f"{type(exc).__name__}: {exc}")
                traceback.print_exc()
            finally:
                self.job["running"] = False
                self.job["status"] = "Done" if self.job.get("ok") else "Failed"
                self.invalidate()
                self.on_change()
                if self.job.get("ok"):
                    try:
                        self.scans.start()  # refresh sizes in the background
                    except ApiError:
                        pass

        self.thread = threading.Thread(target=work, name="apps-job", daemon=True)
        self.thread.start()


APP_PUBLIC_DROP = ("icon_path",)


def public_app(a: dict) -> dict:
    out = {k: v for k, v in a.items() if k not in APP_PUBLIC_DROP}
    out["has_icon"] = bool(a.get("icon_path"))
    return out


class App:
    """Holds shared state and implements the API endpoints."""

    def __init__(self, db_path: str | None = None):
        self.token = secrets.token_urlsafe(24)
        self.store = Store(db_path or scan_db_path())
        self.scans = ScanManager(self.store)
        self.dups: DuplicateFinder | None = None
        self.auto = None  # AutoScanner, attached by the desktop app
        self.ai = AiManager(self.store)
        self.chat_lock = threading.Lock()
        self.admin = AdminSession()
        self.admin_error = ""
        self.changes = 0  # bumped whenever something is deleted/uninstalled; every screen re-renders
        self.apps = AppsManager(self.store, self.scans, self.admin, on_change=self.changed)
        self.routes = {
            ("GET", "/api/status"): self.status,
            ("POST", "/api/scan"): self.start_scan,
            ("POST", "/api/scan/cancel"): self.cancel_scan,
            ("GET", "/api/summary"): self.summary,
            ("GET", "/api/tree"): self.tree,
            ("GET", "/api/files"): self.files,
            ("GET", "/api/envs"): self.envs,
            ("GET", "/api/libs"): self.libs,
            ("GET", "/api/toolchains"): self.toolchains,
            ("GET", "/api/caches"): self.caches,
            ("GET", "/api/models"): self.models,
            ("POST", "/api/models/ollama/delete"): self.ollama_delete,
            ("GET", "/api/settings"): self.get_settings,
            ("POST", "/api/settings"): self.set_settings,
            ("POST", "/api/service/run"): self.service_run,
            ("GET", "/api/duplicates"): self.duplicates,
            ("POST", "/api/duplicates/start"): self.duplicates_start,
            ("POST", "/api/duplicates/cancel"): self.duplicates_cancel,
            ("POST", "/api/delete"): self.delete,
            ("GET", "/api/trash"): self.trash_list,
            ("POST", "/api/trash/restore"): self.trash_restore,
            ("POST", "/api/trash/delete"): self.trash_delete,
            ("POST", "/api/trash/empty"): self.trash_empty,
            ("GET", "/api/history"): self.history,
            ("POST", "/api/open"): self.open_path,
            ("GET", "/api/ai/status"): self.ai_status,
            ("GET", "/api/ai/report"): self.ai_report,
            ("GET", "/api/ai/reports"): self.ai_reports,
            ("POST", "/api/ai/review"): self.ai_review,
            ("POST", "/api/ai/keep"): self.ai_keep,
            ("POST", "/api/ai/settings"): self.ai_settings,
            ("POST", "/api/ai/chat"): self.ai_chat,
            ("GET", "/api/ai/context"): self.ai_context,
            ("GET", "/api/apps"): self.apps_list,
            ("GET", "/api/apps/icon"): self.apps_icon,
            ("GET", "/api/apps/packages"): self.apps_packages,
            ("POST", "/api/apps/plan"): self.apps_plan,
            ("POST", "/api/apps/run"): self.apps_run,
            ("GET", "/api/apps/job"): self.apps_job,
            ("GET", "/api/admin"): self.admin_status,
            ("POST", "/api/admin/unlock"): self.admin_unlock,
            ("POST", "/api/admin/lock"): self.admin_lock,
        }

    # -- helpers ---------------------------------------------------------
    def changed(self) -> None:
        """Something on disk changed (deleted, restored, uninstalled): all screens refresh."""
        self.changes += 1
        self.apps.invalidate()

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

    warn_for = staticmethod(_warn_for)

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
            "auto": self.auto.status() if self.auto else None,
            "now": time.time(),
            # Any change -> the UI re-renders whatever screen is open (scan, delete, uninstall, AI review).
            "theme": load_settings().get("theme", "auto"),
            "version": f"{self.changes}-{self.scans.db_mtime}-{self.ai.last_id}-{int(self.ai.running)}",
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
            "WHERE u.owner_dir = u.dir_id AND u.kind NOT IN ('system', 'temp') "
            "AND u.label NOT IN ('~/.cache', '~/.config', '~/.local', '~/.var') "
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


    SORTS = {"size": "f.disk DESC", "mtime": "f.mtime ASC", "newest": "f.mtime DESC", "name": "f.name COLLATE NOCASE"}

    def files(self, q, body):
        """Personal files, by category, with filters and paging."""
        self.need_scan()
        where, args = ["f.owner = 'user'"], []
        category = q.get("category", "")
        if category:
            where.append("f.category = ?")
            args.append(category)
        exts = [e.strip().lower().lstrip(".") for e in q.get("ext", "").split(",") if e.strip()]
        if exts:
            where.append(f"f.ext IN ({','.join('?' * len(exts))})")
            args += exts
        if q.get("q"):
            where.append("instr(lower(d.path || '/' || f.name), ?) > 0")
            args.append(q["q"].lower())
        if q.get("min_size"):
            where.append("f.disk >= ?")
            args.append(int(q["min_size"]))
        if q.get("older_than_days"):
            where.append("f.mtime < ?")
            args.append(time.time() - 86400 * int(q["older_than_days"]))
        sql_where = " AND ".join(where)
        order = self.SORTS.get(q.get("sort", "size"), "f.disk DESC")
        limit = min(int(q.get("limit", 200)), 1000)
        offset = int(q.get("offset", 0))
        rows = self.store.query(
            f"SELECT d.path || '/' || f.name AS path, f.name, f.disk AS size, f.mtime, f.ext, f.category "
            f"FROM files f JOIN dirs d ON d.id = f.dir_id WHERE {sql_where} ORDER BY {order} LIMIT ? OFFSET ?",
            (*args, limit, offset))
        agg = self.store.one(f"SELECT COUNT(*) n, COALESCE(SUM(f.disk),0) b FROM files f JOIN dirs d ON d.id = f.dir_id "
                             f"WHERE {sql_where}", args)
        exts_where = "f.owner = 'user'" + (" AND f.category = ?" if category else "")
        ext_rows = self.store.query(
            f"SELECT f.ext, COUNT(*) n, SUM(f.disk) b FROM files f WHERE {exts_where} GROUP BY f.ext ORDER BY b DESC LIMIT 40",
            (category,) if category else ())
        cats = [{"key": r["category"], "label": CATEGORY_LABELS.get(r["category"], r["category"]),
                 "bytes": r["bytes"], "count": r["count"]}
                for r in self.store.query("SELECT * FROM type_totals WHERE count > 0 ORDER BY bytes DESC")]
        return {"rows": rows, "count": agg["n"], "bytes": agg["b"], "offset": offset, "limit": limit,
                "exts": ext_rows, "categories": cats}

    # -- environments, libraries, toolchains, caches ---------------------------
    def _units(self, where: str, args=()) -> list[dict]:
        rows = self.store.query(
            "SELECT u.id, u.kind, u.label, u.detail, u.dir_id, u.owner_dir, d.path, d.size, d.count, d.newest "
            f"FROM units u JOIN dirs d ON d.id = u.dir_id WHERE {where} ORDER BY d.size DESC", args)
        for r in rows:
            r["kind_label"] = KINDS.get(r["kind"], r["kind"])
        return rows

    @staticmethod
    def _venv_python(path: str) -> tuple[str, bool]:
        """(base interpreter folder, whether it still exists) from pyvenv.cfg."""
        try:
            with open(os.path.join(path, "pyvenv.cfg"), encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    k, _, v = line.partition("=")
                    if k.strip() == "home":
                        home = v.strip()
                        return home, os.path.isdir(home)
        except OSError:
            pass
        return "", True

    def envs(self, q, body):
        self.need_scan()
        now = time.time()
        out = []
        for r in self._units("u.kind IN ('venv', 'conda_env', 'node_modules') AND u.owner_dir = u.dir_id"):
            r["project"] = os.path.dirname(r["path"])
            r["stale"] = bool(r["newest"]) and now - r["newest"] > 90 * 86400
            r["broken"] = False
            if r["kind"] == "venv":
                home, ok = self._venv_python(r["path"])
                r["base_python"] = home
                r["broken"] = not ok
            out.append(r)
        counts = {k: sum(1 for r in out if r["kind"] == k) for k in ("venv", "conda_env", "node_modules")}
        sizes = {k: sum(r["size"] for r in out if r["kind"] == k) for k in ("venv", "conda_env", "node_modules")}
        return {"items": out, "counts": counts, "sizes": sizes}

    def libs(self, q, body):
        self.need_scan()
        pkgs = self._units("u.kind = 'pylib' AND u.label != '(bytecode)'")
        envs = {r["dir_id"]: r for r in self._units("u.kind IN ('venv', 'conda_env', 'toolchain')")}
        groups: dict[str, dict] = {}
        for p in pkgs:
            g = groups.setdefault(p["label"], {"name": p["label"], "size": 0, "locations": {}})
            g["size"] += p["size"]
            site = p["detail"]  # the site-packages folder
            env = envs.get(p["owner_dir"])
            loc = g["locations"].setdefault(site, {"site": site, "size": 0, "paths": [],
                                                   "env": env["label"] if env else "",
                                                   "env_kind": env["kind_label"] if env else "System / user Python"})
            loc["size"] += p["size"]
            loc["paths"].append(p["path"])
        out = []
        for g in groups.values():
            g["locations"] = sorted(g["locations"].values(), key=lambda l: -l["size"])
            g["copies"] = len(g["locations"])
            out.append(g)
        out.sort(key=lambda g: -g["size"])
        other = self._units("u.kind = 'lang_lib' AND u.owner_dir = u.dir_id")
        total = sum(g["size"] for g in out)
        return {"packages": out[:600], "package_count": len(out), "total": total, "other": other}

    def toolchains(self, q, body):
        self.need_scan()
        items = self._units("u.kind = 'toolchain'")
        paths = sorted((r["path"] for r in items), key=len)
        for r in items:
            parents = [p for p in paths if r["path"].startswith(p.rstrip("/") + "/")]
            r["parent"] = max(parents, key=len) if parents else None
        return {"items": items}

    def caches(self, q, body):
        self.need_scan()
        caches = [r for r in self._units("u.kind IN ('cache', 'model') AND u.owner_dir = u.dir_id AND u.label != '~/.cache'")
                  if r["kind"] == "cache"]
        caches = self.drop_containers(caches)
        build = self._units("u.kind = 'build' AND u.owner_dir = u.dir_id")
        groups: dict[str, dict] = {}
        for b in build:
            g = groups.setdefault(b["label"] if "/" not in b["label"] else "Project build folders",
                                  {"label": "", "size": 0, "items": []})
            g["label"] = b["label"] if "/" not in b["label"] else "Project build folders"
            g["size"] += b["size"]
            g["items"].append(b)
        logs = self._units("u.kind IN ('logs', 'temp')")
        return {"caches": caches, "build_groups": sorted(groups.values(), key=lambda g: -g["size"]),
                "logs": logs, "cache_total": sum(c["size"] for c in caches)}

    def models(self, q, body):
        self.need_scan()
        return models.all_models(self.store)

    def ollama_delete(self, q, body):
        name, root = body.get("name", ""), body.get("root", "")
        try:
            how = models.delete_ollama_model(name, root)
        except (ValueError, OSError, subprocess.SubprocessError) as exc:
            raise ApiError(400, str(exc)) from exc
        trash.log_action("ollama_rm", path=f"ollama:{name}", how=how)
        self.changed()
        return {"ok": True, "how": how}

    # -- settings & background service -----------------------------------------
    def get_settings(self, q, body):
        try:
            svc = service.status()
        except (OSError, subprocess.SubprocessError) as exc:
            svc = {"installed": False, "error": str(exc)}
        return {"settings": load_settings(), "service": svc}

    def set_settings(self, q, body):
        current = load_settings()
        new = dict(current)
        if "auto_scan" in body:
            new["auto_scan"] = bool(body["auto_scan"])
        if "interval_hours" in body:
            new["interval_hours"] = max(1, min(int(body["interval_hours"]), 24 * 30))
        if "dup_min_size" in body:
            new["dup_min_size"] = max(1, int(body["dup_min_size"]))
        if "admin_at_start" in body:
            new["admin_at_start"] = bool(body["admin_at_start"])
        if body.get("theme") in ("auto", "light", "dark"):
            new["theme"] = body["theme"]
        if "exclude" in body:
            new["exclude"] = [os.path.abspath(os.path.expanduser(p.strip())) for p in body["exclude"] if p.strip()]
        save_settings(new)
        svc_msg = ""
        if body.get("install_service") or (
                new["auto_scan"] != current["auto_scan"] or new["interval_hours"] != current["interval_hours"]):
            try:
                svc_msg = service.install(new["interval_hours"], enable=new["auto_scan"])
            except (RuntimeError, OSError, subprocess.SubprocessError) as exc:
                raise ApiError(500, f"Settings saved, but the background service could not be updated: {exc}")
        return {"settings": new, "service": svc_msg}

    def service_run(self, q, body):
        try:
            service.run_now()
        except (RuntimeError, OSError, subprocess.SubprocessError) as exc:
            raise ApiError(500, str(exc))
        return {"ok": True}

    def _finder(self, min_size: int | None = None) -> DuplicateFinder:
        if min_size is None:
            min_size = load_settings().get("dup_min_size", 1024)
        if self.dups is None or (not self.dups.running and self.dups.min_size != min_size):
            self.dups = DuplicateFinder(self.store, min_size=min_size)
        return self.dups

    def duplicates(self, q, body):
        self.need_scan()
        f = self._finder()
        res = f.results(offset=int(q.get("offset", 0)), limit=int(q.get("limit", 100)),
                        min_size=int(q.get("min_size") or 0))
        files = desktop.in_use()
        for g in res["groups"]:
            for m in g["members"]:
                m["in_use"] = desktop.used_by(m["path"], files)
        res["running"] = f.running
        res["progress"] = f.progress.snapshot()
        return res

    def duplicates_start(self, q, body):
        self.need_scan()
        f = self._finder(int(body["min_size"]) if body.get("min_size") else None)
        if f.running:
            raise ApiError(409, "Already searching for duplicates.")
        f.start()
        return {"ok": True}

    def duplicates_cancel(self, q, body):
        if self.dups:
            self.dups.cancel.set()
        return {"ok": True}

    # -- deleting ------------------------------------------------------------
    BIG_DELETE = 10 * 1024 ** 3

    def _scanned_info(self, path: str) -> dict | None:
        """Owner/size info for a path from the saved scan (None if never scanned)."""
        s = self.store
        d = s.dir_by_path(path)
        if d is not None:
            u = s.one("SELECT * FROM units WHERE dir_id=?", (d["id"],))
            root = bool(u and u["owner_dir"] == u["dir_id"])
            return {"size": d["size"], "owner": d["owner"], "warn": self.warn_for(d["owner"], root)}
        parent = s.dir_by_path(os.path.dirname(path))
        if parent is None:
            return None
        f = s.one("SELECT disk FROM files WHERE dir_id=? AND name=?", (parent["id"], os.path.basename(path)))
        size = f["disk"] if f else trash.disk_usage(path)
        return {"size": size, "owner": parent["owner"], "warn": self.warn_for(parent["owner"], False)}

    def delete(self, q, body):
        self.need_scan()
        paths = body.get("paths") or []
        mode = body.get("mode", "trash")
        if mode not in ("trash", "permanent") or not isinstance(paths, list) or not paths:
            raise ApiError(400, "Bad request")
        infos = {p: self._scanned_info(os.path.abspath(p)) for p in paths}
        total = sum(i["size"] for i in infos.values() if i)
        risky = total > self.BIG_DELETE or any(i and i["warn"] for i in infos.values())
        if risky and body.get("confirm") != "DELETE":
            raise ApiError(428, "Type DELETE to confirm this deletion.")
        results, freed = [], 0
        desktop_files = desktop.in_use()
        for p in paths:
            info = infos[p]
            entry = {"path": p, "ok": False}
            try:
                used = desktop.used_by(p, desktop_files)
                if used:
                    raise trash.DeleteError(f"This is {used}. Choose another one first, then delete it.")
                if info is None:
                    raise trash.DeleteError("Not part of the saved scan; rescan first.")
                if mode == "trash":
                    entry["trash_id"] = trash.trash_item(p)
                else:
                    trash.delete_permanently(p)
                self.store.forget_path(trash.real_target(p))
                freed += info["size"]
                entry["ok"] = True
                trash.log_action(mode, path=p, size=info["size"])
            except trash.DeleteError as exc:
                entry["error"] = str(exc)
                if "administrator" in entry["error"]:
                    hint = appsmod.owner_hint(p)
                    if hint:
                        entry["error"] += " " + hint
            except OSError as exc:
                entry["error"] = exc.strerror or str(exc)
            results.append(entry)
        if freed or any(r["ok"] for r in results):
            self.changed()
        return {"results": results, "freed": freed}

    def trash_list(self, q, body):
        items = [i.__dict__ for i in trash.list_trash()]
        return {"items": items, "total": sum(i["size"] for i in items), "dirs": trash.all_trash_dirs()}

    def trash_restore(self, q, body):
        results = []
        for item_id in body.get("ids", []):
            try:
                dest = trash.restore(item_id, overwrite_name=bool(body.get("rename")))
                trash.log_action("restore", path=dest)
                results.append({"id": item_id, "ok": True, "path": dest})
            except (trash.DeleteError, OSError) as exc:
                results.append({"id": item_id, "ok": False, "error": str(exc)})
        self.changed()
        return {"results": results}

    def trash_delete(self, q, body):
        freed, results = 0, []
        for item_id in body.get("ids", []):
            try:
                size = trash.delete_from_trash(item_id)
                freed += size
                trash.log_action("delete_from_trash", item=item_id, size=size)
                results.append({"id": item_id, "ok": True})
            except (trash.DeleteError, OSError) as exc:
                results.append({"id": item_id, "ok": False, "error": str(exc)})
        self.changed()
        return {"results": results, "freed": freed}

    def trash_empty(self, q, body):
        freed, errors = trash.empty_trash()
        trash.log_action("empty_trash", size=freed, errors=len(errors))
        if self.store.has_scan:
            for t in trash.all_trash_dirs():
                for sub in ("files", "info"):
                    d = self.store.dir_by_path(os.path.join(t, sub))
                    if d:
                        for child in self.store.query("SELECT path FROM dirs WHERE parent=?", (d["id"],)):
                            self.store.forget_path(child["path"])
        self.changed()
        return {"freed": freed, "errors": errors[:20]}

    def history(self, q, body):
        return {"items": trash.read_log()}

    def open_path(self, q, body):
        path = body.get("path", "")
        if not path or not os.path.lexists(path):
            raise ApiError(404, "It no longer exists.")
        uri = "file://" + quote(path)
        try:
            subprocess.Popen(["dbus-send", "--session", "--dest=org.freedesktop.FileManager1", "--type=method_call",
                              "/org/freedesktop/FileManager1", "org.freedesktop.FileManager1.ShowItems",
                              f"array:string:{uri}", "string:"],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError:
            target = path if os.path.isdir(path) else os.path.dirname(path)
            subprocess.Popen(["xdg-open", target], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return {"ok": True}

    # -- AI Advisor -------------------------------------------------------------
    def live_report(self, report: dict | None) -> dict | None:
        """Hide suggestions for things deleted or uninstalled since the report was written."""
        if not report:
            return report
        before = len(report.get("suggestions", [])) + len(report.get("apps", []))
        report["suggestions"] = [s for s in report.get("suggestions", []) if os.path.lexists(s["path"])]
        if report.get("apps"):
            try:
                installed = {a["id"] for a in self.apps.get()["apps"]}
                report["apps"] = [a for a in report["apps"] if a["app_id"] in installed]
            except Exception:
                pass
        report["trash_bytes"] = sum(s["size"] for s in report["suggestions"] if s["action"] == "trash")
        report["gone"] = before - len(report["suggestions"]) - len(report.get("apps", []))
        return report

    def ai_status(self, q, body):
        settings = ai_config.ai_settings()
        latest = self.live_report(ai_advisor.load_report())
        return {
            "settings": settings,
            "key_found": bool(ai_config.api_key()),
            "key_source": ai_config.key_source(),
            "budget": Budget(settings["daily_cap"]).status(),
            "running": self.ai.running, "focus": self.ai.focus, "error": self.ai.error, "last_id": self.ai.last_id,
            "latest": latest,
            "keep": ai_advisor.keep_list(),
        }

    def ai_report(self, q, body):
        report = ai_advisor.load_report(q.get("id") or None)
        if report is None:
            raise ApiError(404, "Report not found.")
        return self.live_report(report)

    def ai_reports(self, q, body):
        return {"items": ai_advisor.list_reports()}

    def ai_review(self, q, body):
        self.need_scan()
        folder = body.get("folder") or None
        if folder and self.store.dir_by_path(os.path.abspath(folder)) is None:
            raise ApiError(404, "That folder is not in the saved scan.")
        self.ai.start(folder)
        return {"ok": True}

    def ai_keep(self, q, body):
        if body.get("app_id"):
            return {"keep": ai_advisor.set_keep("app:" + str(body["app_id"]), bool(body.get("keep", True)))}
        path = body.get("path", "")
        if not path or not os.path.isabs(path):
            raise ApiError(400, "Bad path")
        return {"keep": ai_advisor.set_keep(os.path.normpath(path), bool(body.get("keep", True)))}

    def ai_settings(self, q, body):
        try:
            return {"settings": ai_config.save_ai_settings(body)}
        except (ValueError, TypeError) as exc:
            raise ApiError(400, str(exc)) from exc

    def ai_chat(self, q, body):
        self.need_scan()
        settings = ai_config.ai_settings()
        if not settings["enabled"]:
            raise ApiError(409, "The AI Advisor is turned off in Settings.")
        if not self.chat_lock.acquire(blocking=False):
            raise ApiError(409, "Still answering the previous question.")
        try:
            client = Gemini(ai_config.api_key(), settings["model"], Budget(settings["daily_cap"]), timeout=60)
            history = body.get("history")
            out = ai_chat_mod.ask(self.store, client, body.get("message", ""),
                                  history if isinstance(history, list) else [])
        except ValueError as exc:
            raise ApiError(400, str(exc)) from exc
        except GeminiError as exc:
            raise ApiError(429 if exc.status == 429 else 502, str(exc)) from exc
        finally:
            self.chat_lock.release()
        out["budget"] = Budget(settings["daily_cap"]).status()
        return out

    def ai_context(self, q, body):
        """Exactly what a question sends about the disk, so the user can check it."""
        self.need_scan()
        data, _ = ai_chat_mod.context(self.store)
        return {"text": ai_guard.redact(json.dumps(data, indent=1))[0]}

    # -- Applications ------------------------------------------------------------
    def apps_list(self, q, body):
        data = self.apps.get(fresh=q.get("refresh") == "1")
        apps = [public_app(a) for a in data["apps"]]
        return {"apps": apps, "system": data["system"], "collected": data["collected"],
                "usage_known": data.get("usage_known", False),
                "counts": {k: len(v) for k, v in data["packages"].items()},
                "totals": {"size": sum(a["size"] for a in apps), "cache": sum(a["cache_size"] for a in apps),
                           "data": sum(a["data_size"] for a in apps)},
                "job": self.apps.job, "admin": self.admin_status({}, {})}

    def apps_packages(self, q, body):
        source = q.get("source", "apt")
        data = self.apps.get()
        if source not in data["packages"]:
            raise ApiError(400, "Unknown source")
        return {"items": data["packages"][source]}

    def apps_icon(self, q, body):
        a = next((x for x in self.apps.get()["apps"] if x["id"] == q.get("id")), None)
        path = a and a.get("icon_path")
        if not path:
            raise ApiError(404, "No icon")
        try:
            if os.path.getsize(path) > 2 * 1024 * 1024:
                raise ApiError(404, "Icon too big")
            with open(path, "rb") as fh:
                data = fh.read()
        except OSError:
            raise ApiError(404, "No icon") from None
        return Raw(data, "image/svg+xml" if path.lower().endswith(".svg") else "image/png")

    def apps_plan(self, q, body):
        plan = self.apps.plan(str(body.get("id", "")), bool(body.get("remove_data")))
        return {k: plan[k] for k in ("id", "name", "source", "packages", "warnings", "needs_admin", "size",
                                     "trash_paths", "confirm")} | {"data_bytes": plan.get("data_bytes", 0),
                                                                    "needs_password": plan["needs_admin"] and not self.admin.active}

    def apps_run(self, q, body):
        plan = self.apps.plan(str(body.get("id", "")), bool(body.get("remove_data")))
        if plan["confirm"] and body.get("confirm") != "DELETE":
            raise ApiError(428, "Type DELETE to confirm.")
        self.apps.start(plan)
        return {"ok": True}

    def apps_job(self, q, body):
        return self.apps.job

    # -- administrator session (one password per app session) -------------------
    def admin_status(self, q, body):
        return self.admin.status() | {"error": self.admin_error}

    def unlock_in_background(self) -> None:
        if self.admin.active or self.admin.unlocking:
            return
        self.admin_error = ""
        self.admin.unlocking = True  # shown right away; start() resets it

        def work():
            try:
                self.admin.start()
            except AdminError as exc:
                self.admin_error = str(exc)
            finally:
                self.admin.unlocking = False

        threading.Thread(target=work, name="admin-unlock", daemon=True).start()

    def admin_unlock(self, q, body):
        self.unlock_in_background()
        return self.admin_status({}, {})

    def admin_lock(self, q, body):
        if self.apps.thread is not None and self.apps.thread.is_alive():
            raise ApiError(409, "Wait for the running action to finish.")
        self.admin.stop()
        return self.admin_status({}, {})


TOKEN_IN_QUERY = {"/api/apps/icon"}  # <img src> can't send headers


def make_handler(app: App):
    class Handler(BaseHTTPRequestHandler):
        server_version = "DiskCleaner"

        def log_message(self, fmt, *args):  # keep the terminal quiet
            if os.environ.get("DISK_CLEANER_DEBUG"):
                super().log_message(fmt, *args)

        def _local(self, method: str) -> bool:
            """Refuse other hosts (DNS rebinding) and requests made by other web pages."""
            port = self.server.server_address[1]
            allowed = {f"127.0.0.1:{port}", f"localhost:{port}"}
            if self.headers.get("Host", "") not in allowed:
                return False
            origin = self.headers.get("Origin")
            return method == "GET" or not origin or origin in {f"http://{h}" for h in allowed}

        def _send(self, status: int, payload: bytes, ctype: str, csp: str = ""):
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            if csp:
                self.send_header("Content-Security-Policy", csp)
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Referrer-Policy", "no-referrer")
            self.end_headers()
            self.wfile.write(payload)

        def _json(self, status: int, obj):
            self._send(status, json.dumps(obj).encode(), "application/json")

        def _handle(self, method: str):
            url = urlparse(self.path)
            if not self._local(method):
                return self._json(403, {"error": "forbidden"})
            if not url.path.startswith("/api/"):
                return self._static(url.path)
            q = {k: v[-1] for k, v in parse_qs(url.query).items()}
            token = self.headers.get("X-Token", "")
            if not token and method == "GET" and url.path in TOKEN_IN_QUERY:
                token = q.get("token", "")
            if not secrets.compare_digest(token, app.token):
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
            try:
                result = fn(q, body)
                if isinstance(result, Raw):
                    return self._send(200, result.data, result.ctype, "default-src 'none'; style-src 'unsafe-inline'; sandbox")
                self._json(200, result)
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
            # Our own files only: no outside scripts, images or connections.
            self._send(200, data, ctype, "default-src 'self'; style-src 'self' 'unsafe-inline'; "
                                         "object-src 'none'; base-uri 'none'; frame-ancestors 'none'")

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
