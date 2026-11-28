"""Command line: ``python3 -m disk_cleaner [scan|gui]``."""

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
    defaults = {"roots": ["/"], "exclude": [], "auto_scan": True, "interval_hours": 24, "dup_min_size": 1024}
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


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="disk-cleaner", description="See and clean up disk usage.")
    sub = parser.add_subparsers(dest="cmd")
    p_scan = sub.add_parser("scan", help="scan the system now (used by the background service)")
    p_scan.add_argument("--root", action="append", help="folder to scan (default: from settings, '/')")
    p_scan.add_argument("--quiet", action="store_true", help="no progress output")
    sub.add_parser("gui", help="open the desktop window (default)")
    args = parser.parse_args(argv)
    if args.cmd == "scan":
        return cmd_scan(args)
    from .app import main as gui_main
    return gui_main()
