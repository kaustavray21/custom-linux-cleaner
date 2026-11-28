"""The AI Advisor workflow.

1. collect candidates locally (tools.py, free)
2. one Gemini call with a compact brief, structured JSON answer
3. up to two follow-up calls if the model asks to inspect specific candidates
4. validate every suggestion against the scan and the safety rules
5. save the report (ai/reports/<id>.json); daily runs also save a size snapshot
"""

from __future__ import annotations

import datetime as dt
import fcntl
import json
import os
import shutil
import subprocess
import time

from .. import trash
from ..cli import load_settings
from ..scanner import human
from ..store import Store
from . import tools
from .budget import Budget
from .config import ai_dir, ai_settings, api_key
from .gemini import Gemini, GeminiError, QuotaError

MAX_FOLLOWUPS = 2
MAX_INSPECT = 8
KEEP_REPORT_DAYS = 30

SYSTEM = """You are the AI Advisor inside "Disk Cleaner", a Linux disk clean-up app.
You get a JSON brief: disk usage, what grew since the last review, and a list of
candidate files/folders (each with an id like "c12") that local checks flagged.

Your job:
1. Write a short, concrete summary (3-6 sentences) of the disk's state today:
   free space, the biggest wins, and anything that grew unusually.
2. For candidates worth acting on, return a suggestion with its id:
   - "trash": confident it can go (caches, build output, broken/stale envs,
     duplicate copies, installers already extracted, very old huge downloads).
   - "review": might be deletable but the user should look first (personal
     videos, datasets, models, anything ambiguous).
   - "keep": only when it's important to explicitly say it should stay.
   Give a specific one-sentence reason that mentions the evidence (age, signals).
3. Be conservative with personal files: documents, photos, code and anything with
   "IN USE" or uncommitted git work is never "trash". Never invent ids or paths;
   only use ids from the brief. Omit candidates you have nothing useful to say about.
4. If you truly need to see inside a few folders before deciding, list their ids
   in "inspect" (max 8). Otherwise return an empty "inspect" list.
Sizes in the brief are exact; don't restate them in reasons unless useful."""

SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "summary": {"type": "STRING"},
        "highlights": {"type": "ARRAY", "items": {"type": "STRING"}},
        "suggestions": {"type": "ARRAY", "items": {
            "type": "OBJECT",
            "properties": {
                "id": {"type": "STRING"},
                "action": {"type": "STRING", "enum": ["trash", "review", "keep"]},
                "reason": {"type": "STRING"},
                "confidence": {"type": "STRING", "enum": ["high", "medium", "low"]},
                "risk": {"type": "STRING", "enum": ["safe", "caution"]},
            },
            "required": ["id", "action", "reason", "confidence", "risk"],
        }},
        "inspect": {"type": "ARRAY", "items": {"type": "STRING"}},
    },
    "required": ["summary", "highlights", "suggestions", "inspect"],
}


class AdvisorError(Exception):
    pass


# -- storage --------------------------------------------------------------------
def reports_dir() -> str:
    d = os.path.join(ai_dir(), "reports")
    os.makedirs(d, exist_ok=True)
    return d


def keep_path() -> str:
    return os.path.join(ai_dir(), "keep.json")


def keep_list() -> list[str]:
    return tools.load_json(keep_path(), [])


def set_keep(path: str, keep: bool) -> list[str]:
    items = [p for p in keep_list() if p != path]
    if keep:
        items.append(path)
    tools.save_json(keep_path(), sorted(items))
    return items


def list_reports() -> list[dict]:
    out = []
    for name in os.listdir(reports_dir()):
        if name.endswith(".json"):
            r = tools.load_json(os.path.join(reports_dir(), name), None)
            if r and r.get("created"):
                out.append({k: r.get(k) for k in ("id", "created", "kind", "focus", "summary", "trash_bytes")}
                           | {"count": len(r.get("suggestions", []))})
    out.sort(key=lambda r: -r["created"])
    return out


def load_report(report_id: str | None = None) -> dict | None:
    if report_id:
        if not all(c.isalnum() or c in "-_" for c in report_id):
            return None
        return tools.load_json(os.path.join(reports_dir(), report_id + ".json"), None)
    latest = next((r for r in list_reports() if r["kind"] != "folder"), None)
    return load_report(latest["id"]) if latest else None


def daily_done_today() -> bool:
    today = dt.date.today().isoformat()
    return any(r["kind"] == "daily" and dt.date.fromtimestamp(r["created"]).isoformat() == today
               for r in list_reports())


def prune_reports(days: int = KEEP_REPORT_DAYS) -> None:
    cutoff = time.time() - days * 86400
    for name in os.listdir(reports_dir()):
        p = os.path.join(reports_dir(), name)
        if name.endswith(".json") and os.path.getmtime(p) < cutoff:
            os.unlink(p)


def notify(report: dict) -> None:
    if not shutil.which("notify-send"):
        return
    n = sum(1 for s in report["suggestions"] if s["action"] == "trash")
    title = f"Disk Cleaner: {n} suggestion{'s' if n != 1 else ''}" + (f" · {human(report['trash_bytes'])}" if n else "")
    body = report["summary"][:300]
    try:
        subprocess.run(["notify-send", "--app-name=Disk Cleaner", "--icon=drive-harddisk", title, body],
                       timeout=10, capture_output=True)
    except (OSError, subprocess.SubprocessError):
        pass


class ReviewLock:
    def __init__(self):
        self.fh = None

    def __enter__(self):
        self.fh = open(os.path.join(ai_dir(), "review.lock"), "w")
        try:
            fcntl.flock(self.fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            self.fh.close()
            raise AdvisorError("An AI review is already running.") from None
        return self

    def __exit__(self, *exc):
        fcntl.flock(self.fh, fcntl.LOCK_UN)
        self.fh.close()


# -- the workflow -------------------------------------------------------------------
class Advisor:
    def __init__(self, store: Store, home: str | None = None, client: Gemini | None = None):
        self.store = store
        self.home = home or os.path.expanduser("~")
        self.settings = ai_settings()
        self.client = client
        self.log: list[str] = []

    def budget(self) -> Budget:
        return Budget(self.settings["daily_cap"])

    def _client(self) -> Gemini:
        if self.client is None:
            self.client = Gemini(api_key(), self.settings["model"], self.budget())
        return self.client

    def review(self, kind: str = "manual", focus: str | None = None) -> dict:
        if not self.settings["enabled"]:
            raise AdvisorError("The AI Advisor is turned off in Settings.")
        if not self.store.has_scan:
            raise AdvisorError("No scan yet.")
        with ReviewLock():
            return self._review(kind, focus)

    def _review(self, kind: str, focus: str | None) -> dict:
        client = self._client()
        start_requests = client.requests
        exclude = load_settings().get("exclude", [])
        col = tools.Collector(self.store, home=self.home, exclude=exclude, keep=keep_list())
        if focus:
            focus = os.path.abspath(focus)
            try:
                candidates = col.collect_folder(focus)
            except ValueError as exc:
                raise AdvisorError(str(exc)) from None
        else:
            candidates = col.collect()
        by_id = {c["id"]: c for c in candidates}

        snap_path = os.path.join(ai_dir(), "snapshot.json")
        current = tools.snapshot(self.store)
        grew = [] if focus else tools.growth(tools.load_json(snap_path, {}), current)
        previous = load_report()
        brief = {
            "date": dt.date.today().isoformat(),
            "mode": f"folder review of {col.short(focus)}" if focus else "daily review of the whole system",
            "context": tools.context(self.store, self.home),
            "grew_since_last_review": [{"path": col.short(g["path"]), "grew_by": human(g["grew_by"]),
                                        "now": human(g["now"]), "new_folder": g["new"]} for g in grew],
            "previous_summary": (previous or {}).get("summary", ""),
            "user_marked_keep": [col.short(p) for p in keep_list()][:50],
            "candidates": [col.brief_item(c) for c in candidates],
        }
        contents = [{"role": "user", "parts": [{"text": "Disk report (JSON):\n" + json.dumps(brief, separators=(",", ":"))}]}]
        data, raw = client.generate_json(SYSTEM, contents, SCHEMA)

        for _ in range(MAX_FOLLOWUPS):
            ids = [i for i in data.get("inspect") or [] if i in by_id][:MAX_INSPECT]
            if not ids or client.budget.status()["left"] <= 0:
                break
            details = {i: self.inspect(by_id[i], col) for i in ids}
            contents += [{"role": "model", "parts": [{"text": raw}]},
                         {"role": "user", "parts": [{"text":
                             "Inspection results (JSON):\n" + json.dumps(details, separators=(",", ":")) +
                             "\nNow give your complete final answer in the same format, with an empty inspect list."}]}]
            try:
                data, raw = client.generate_json(SYSTEM, contents, SCHEMA)
            except (QuotaError, GeminiError) as exc:
                self.log.append(f"follow-up skipped: {exc}")
                break

        report = self.build_report(kind, focus, data, by_id, grew)
        report["requests"] = client.requests - start_requests
        tools.save_json(os.path.join(reports_dir(), report["id"] + ".json"), report)
        if not focus:
            tools.save_json(snap_path, current)
        prune_reports()
        return report

    def inspect(self, item: dict, col: tools.Collector) -> dict:
        path = item["path"]
        if item.get("is_dir"):
            d = self.store.dir_by_path(path)
            if d is None:
                return {"error": "no longer in scan"}
            subs = self.store.query("SELECT path, size, newest FROM dirs WHERE parent=? ORDER BY size DESC LIMIT 15",
                                    (d["id"],))
            files = self.store.query("SELECT name, disk, mtime FROM files WHERE dir_id=? ORDER BY disk DESC LIMIT 15",
                                     (d["id"],))
            return {"files_total": d["count"], "newest_change_days": col.age_days(d["newest"]),
                    "subfolders": [{"name": os.path.basename(s["path"]) + "/", "size": human(s["size"]),
                                    "age_days": col.age_days(s["newest"])} for s in subs],
                    "files": [{"name": f["name"], "size": human(f["disk"]), "age_days": col.age_days(f["mtime"])}
                              for f in files]}
        try:
            st = os.lstat(path)
            siblings = sorted(os.listdir(os.path.dirname(path)))[:30]
        except OSError:
            return {"error": "no longer exists"}
        return {"size": human(st.st_size), "age_days": col.age_days(st.st_mtime),
                "atime_days": col.age_days(st.st_atime), "same_folder": siblings}

    def build_report(self, kind: str, focus: str | None, data: dict, by_id: dict, grew: list) -> dict:
        suggestions, dropped, seen = [], 0, set()
        keep = keep_list()
        for s in data.get("suggestions") or []:
            cid = str(s.get("id", ""))
            c = by_id.get(cid)
            if s.get("action") not in ("trash", "review") or cid in seen:
                continue
            if c is None or tools.under(c["path"], keep) or not os.path.lexists(c["path"]):
                dropped += 1
                continue
            try:
                trash.check_deletable(c["path"])
            except trash.DeleteError:
                dropped += 1
                continue
            seen.add(cid)
            action, risk = s["action"], s.get("risk", "caution")
            if c.get("in_use") or c.get("git_dirty"):
                action, risk = "review", "caution"
            elif action == "trash" and c.get("owner") == "user" and not c.get("proof"):
                action = "review"  # personal files need hard evidence (kept duplicate, already extracted)
            if c.get("warn"):
                risk = "caution"
            suggestions.append({
                "id": cid, "path": c["path"], "size": c["size"], "kind": c["kind"], "is_dir": c.get("is_dir", False),
                "mtime": c["mtime"], "signals": c["signals"], "warn": c.get("warn", ""),
                "action": action, "risk": risk, "confidence": s.get("confidence", "low"),
                "reason": str(s.get("reason", ""))[:500],
            })
        order = {"trash": 0, "review": 1}
        conf = {"high": 0, "medium": 1, "low": 2}
        suggestions.sort(key=lambda s: (order[s["action"]], conf.get(s["confidence"], 3), -s["size"]))
        now = time.time()
        return {
            "id": dt.datetime.fromtimestamp(now).strftime("%Y%m%d-%H%M%S-%f") + ("-folder" if focus else f"-{kind}"),
            "created": now, "kind": "folder" if focus else kind, "focus": focus, "model": self.settings["model"],
            "summary": str(data.get("summary", "")).strip(),
            "highlights": [str(h) for h in data.get("highlights") or []][:8],
            "suggestions": suggestions, "dropped": dropped, "candidates": len(by_id),
            "trash_bytes": sum(s["size"] for s in suggestions if s["action"] == "trash"),
            "growth": [{"path": g["path"], "grew_by": g["grew_by"], "now": g["now"], "new": g["new"]} for g in grew],
            "log": self.log,
        }
