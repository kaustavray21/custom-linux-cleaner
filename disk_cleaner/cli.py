"""Command line: ``python3 -m disk_cleaner [scan|ai-review|ai-status|gui]``."""

from __future__ import annotations

import argparse
import fcntl
import os
import sys
import threading
import time

from .classify import Classifier
from .scanner import Progress, Scanner, human
from .store import data_dir, save_scan, scan_db_path


class ScanLock:
    """Only one scan at a time (GUI and background service share the database)."""

    def __init__(self):
        self.path = os.path.join(data_dir(), "scan.lock")
        self.fh = None

    def acquire(self) -> bool:
        self.fh = open(self.path, "w")
        try:
            fcntl.flock(self.fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.fh.write(str(os.getpid()))
            self.fh.flush()
            return True
        except BlockingIOError:
            self.fh.close()
            self.fh = None
            return False

    def release(self) -> None:
        if self.fh:
            fcntl.flock(self.fh, fcntl.LOCK_UN)
            self.fh.close()
            self.fh = None


def load_settings() -> dict:
    import json
    path = os.path.join(data_dir(), "settings.json")
    defaults = {"roots": ["/"], "exclude": [], "auto_scan": True, "interval_hours": 24, "dup_min_size": 1024,
                "admin_at_start": True, "theme": "auto"}
    try:
        with open(path, encoding="utf-8") as fh:
            defaults.update(json.load(fh))
    except (OSError, ValueError):
        pass
    return defaults


def save_settings(settings: dict) -> None:
    import json
    path = os.path.join(data_dir(), "settings.json")
    with open(path + ".tmp", "w", encoding="utf-8") as fh:
        json.dump(settings, fh, indent=2)
    os.replace(path + ".tmp", path)


def run_scan(roots: list[str], exclude: list[str], progress: Progress | None = None,
             cancel: threading.Event | None = None, db_path: str | None = None):
    homes = [os.path.expanduser("~")]
    if os.path.isdir("/root"):
        homes.append("/root")
    scanner = Scanner(roots, Classifier(homes), exclude=exclude + [data_dir()], progress=progress, cancel=cancel)
    res = scanner.run()
    if res.cancelled:
        return res, None
    if progress:
        with progress.lock:
            progress.phase = "saving"
    path = save_scan(res, db_path or scan_db_path())
    return res, path


def cmd_scan(args) -> int:
    settings = load_settings()
    roots = args.root or settings["roots"]
    lock = ScanLock()
    if not lock.acquire():
        print("Another scan is already running.", file=sys.stderr)
        return 1
    try:
        prog = Progress()
        done = threading.Event()

        def report():
            while not done.wait(2.0):
                s = prog.snapshot()
                if not args.quiet:
                    print(f"\r{s['phase']}: {s['dirs']:,} folders, {s['files']:,} files, {human(s['bytes'])}   ",
                          end="", flush=True)

        t = threading.Thread(target=report, daemon=True)
        t.start()
        start = time.time()
        res, path = run_scan(roots, settings["exclude"], prog)
        done.set()
        elapsed = time.time() - start
        print(f"\nScanned {len(res.dirs):,} folders, {prog.files:,} files, {human(res.total_size)} "
              f"in {elapsed:.0f}s ({res.errors} unreadable). Saved to {path}")
        return 0
    finally:
        lock.release()


def cmd_ai_review(args) -> int:
    from .ai import advisor
    from .ai.config import ai_settings
    from .ai.gemini import GeminiError
    from .store import Store
    settings = ai_settings()
    if not settings["enabled"] or (args.daily and not settings["auto_review"]):
        if not args.quiet:
            print("AI Advisor is turned off in Settings.")
        return 0
    if args.daily and advisor.daily_done_today():
        if not args.quiet:
            print("Today's AI review already exists.")
        return 0
    store = Store()
    try:
        report = advisor.Advisor(store).review(kind="daily" if args.daily else "manual", focus=args.folder)
    except (advisor.AdvisorError, GeminiError) as exc:
        print(f"AI review failed: {exc}", file=sys.stderr)
        return 1
    trash_n = sum(1 for s in report["suggestions"] if s["action"] == "trash")
    review_n = len(report["suggestions"]) - trash_n
    print(f"AI review saved ({report['requests']} request(s)): {trash_n} to trash "
          f"({human(report['trash_bytes'])}), {review_n} to review.")
    if not args.quiet:
        print("\n" + report["summary"] + "\n")
        for s in report["suggestions"]:
            print(f"  [{s['action']:6}] {human(s['size']):>9}  {s['path']}\n             {s['reason']}")
        if report.get("apps"):
            print("\nApplications:")
            for a in report["apps"]:
                total = a["size"] + a["cache_size"] + a["data_size"]
                print(f"  [{a['action']:6}] {human(total):>9}  {a['name']} ({a['source']})\n             {a['reason']}")
    if args.daily and settings["notify"]:
        advisor.notify(report)
    return 0


def cmd_ai_status(args) -> int:
    from .ai import advisor
    from .ai.budget import Budget
    from .ai.config import ai_settings, api_key, key_source
    from .ai.gemini import Gemini, GeminiError
    settings = ai_settings()
    b = Budget(settings["daily_cap"])
    st = b.status()
    print(f"AI Advisor: {'on' if settings['enabled'] else 'off'} · daily review "
          f"{'on' if settings['auto_review'] else 'off'} · model {settings['model']}")
    print(f"API key: {'found in ' + key_source() if key_source() else 'MISSING (add GEMINI_API_KEY to .env)'}")
    print(f"Requests today: {st['used']}/{st['cap']}" + (" (quota exhausted)" if st["exhausted"] else ""))
    latest = advisor.load_report()
    print(f"Latest report: {time.strftime('%Y-%m-%d %H:%M', time.localtime(latest['created']))}" if latest
          else "Latest report: none yet")
    if args.check_model and api_key():
        try:
            ok = Gemini(api_key(), settings["model"], b).check_model()
            print(f"Model {settings['model']}: {'available' if ok else 'NOT FOUND'}")
        except GeminiError as exc:
            print(f"Model check failed: {exc}")
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="disk-cleaner", description="See and clean up disk usage.")
    sub = parser.add_subparsers(dest="cmd")
    p_scan = sub.add_parser("scan", help="scan the system now (used by the background service)")
    p_scan.add_argument("--root", action="append", help="folder to scan (default: from settings, '/')")
    p_scan.add_argument("--quiet", action="store_true", help="no progress output")
    p_ai = sub.add_parser("ai-review", help="ask the AI Advisor for delete suggestions and a summary")
    p_ai.add_argument("--daily", action="store_true", help="daily run: skip if already done today, notify")
    p_ai.add_argument("--folder", help="review one folder instead of the whole system")
    p_ai.add_argument("--quiet", action="store_true", help="only print a one-line result")
    p_st = sub.add_parser("ai-status", help="show AI Advisor settings, key and today's request count")
    p_st.add_argument("--check-model", action="store_true", help="verify the model id with Google (free)")
    sub.add_parser("gui", help="open the desktop window (default)")
    args = parser.parse_args(argv)
    if args.cmd == "scan":
        return cmd_scan(args)
    if args.cmd == "ai-review":
        return cmd_ai_review(args)
    if args.cmd == "ai-status":
        return cmd_ai_status(args)
    from .app import main as gui_main
    return gui_main()
