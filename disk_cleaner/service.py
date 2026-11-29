"""Background scan service: a systemd *user* timer (no root needed).

Writes two unit files into ~/.config/systemd/user:

* disk-cleaner-scan.service - runs ``python3 -m disk_cleaner scan`` once, at idle priority,
  then ``ai-review --daily`` (a no-op when the AI Advisor is off or already ran today)
* disk-cleaner-scan.timer   - starts it 10 minutes after login/boot and then every N hours
"""

from __future__ import annotations

import os
import subprocess
import sys

UNIT = "disk-cleaner-scan"
PACKAGE_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def unit_dir() -> str:
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    return os.path.join(base, "systemd", "user")


def python_bin() -> str:
    # The system Python is the one with GTK; any Python 3 works for headless scans.
    return "/usr/bin/python3" if os.path.exists("/usr/bin/python3") else sys.executable


def _quote(value: str) -> str:
    """Quote a value for a systemd unit file (paths may contain spaces or '%')."""
    value = value.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%")
    return f'"{value}"'


def service_text(package_root: str = PACKAGE_ROOT) -> str:
    return f"""[Unit]
Description=Disk Cleaner background scan

[Service]
Type=oneshot
Environment={_quote("PYTHONPATH=" + package_root)}
ExecStart={_quote(python_bin())} -m disk_cleaner scan --quiet
ExecStartPost=-{_quote(python_bin())} -m disk_cleaner ai-review --daily --quiet
Nice=19
IOSchedulingClass=idle
CPUSchedulingPolicy=idle
TimeoutStartSec=2h
"""


def schedule(hours: int) -> str:
    """Wall-clock schedule for the timer.

    A monotonic ``OnUnitActiveSec=`` stops counting while a laptop is suspended,
    so "every 24 h" drifted by the time spent asleep. Calendar times plus
    ``Persistent=true`` run on schedule, and right after wake-up/boot if missed.
    """
    if hours < 24 and 24 % hours == 0:
        return f"OnCalendar=*-*-* 00/{hours}:00:00"
    if hours == 24:
        return "OnCalendar=daily"
    if hours == 168:
        return "OnCalendar=weekly"
    if hours % 24 == 0:
        return f"OnCalendar=*-*-1/{hours // 24} 00:00:00"
    return f"OnUnitActiveSec={hours}h"  # odd intervals: no calendar equivalent


def timer_text(hours: int) -> str:
    return f"""[Unit]
Description=Run Disk Cleaner scan every {hours} hours

[Timer]
OnBootSec=10min
{schedule(hours)}
Persistent=true
RandomizedDelaySec=5min
Unit={UNIT}.service

[Install]
WantedBy=timers.target
"""


def _systemctl(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["systemctl", "--user", *args], capture_output=True, text=True, timeout=30)


def install(hours: int = 24, enable: bool = True) -> str:
    hours = max(1, min(int(hours), 24 * 30))
    d = unit_dir()
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, f"{UNIT}.service"), "w", encoding="utf-8") as fh:
        fh.write(service_text())
    with open(os.path.join(d, f"{UNIT}.timer"), "w", encoding="utf-8") as fh:
        fh.write(timer_text(hours))
    _systemctl("daemon-reload")
    res = _systemctl("enable", "--now", f"{UNIT}.timer") if enable else _systemctl("disable", "--now", f"{UNIT}.timer")
    if res.returncode != 0:
        raise RuntimeError(res.stderr.strip() or "systemctl failed")
    return "enabled" if enable else "disabled"


def uninstall() -> None:
    _systemctl("disable", "--now", f"{UNIT}.timer")
    for ext in ("service", "timer"):
        try:
            os.unlink(os.path.join(unit_dir(), f"{UNIT}.{ext}"))
        except FileNotFoundError:
            pass
    _systemctl("daemon-reload")


def run_now() -> None:
    res = _systemctl("start", "--no-block", f"{UNIT}.service")
    if res.returncode != 0:
        raise RuntimeError(res.stderr.strip() or "systemctl failed")


def _show(unit: str, *props: str) -> dict:
    res = _systemctl("show", unit, *[f"--property={p}" for p in props])
    out = {}
    for line in res.stdout.splitlines():
        k, _, v = line.partition("=")
        out[k] = v
    return out


def status() -> dict:
    installed = os.path.exists(os.path.join(unit_dir(), f"{UNIT}.timer"))
    if not installed:
        return {"installed": False}
    t = _show(f"{UNIT}.timer", "ActiveState", "UnitFileState", "NextElapseUSecRealtime", "LastTriggerUSec")
    s = _show(f"{UNIT}.service", "ActiveState", "Result", "ExecMainExitTimestamp", "ExecMainStatus")
    return {
        "installed": True,
        "enabled": t.get("UnitFileState") == "enabled",
        "active": t.get("ActiveState") == "active",
        "next_run": t.get("NextElapseUSecRealtime", ""),
        "last_run": t.get("LastTriggerUSec", ""),
        "running": s.get("ActiveState") == "activating",
        "last_result": s.get("Result", ""),
        "last_exit": s.get("ExecMainExitTimestamp", ""),
        "log_command": f"journalctl --user -u {UNIT}.service -n 50",
    }
