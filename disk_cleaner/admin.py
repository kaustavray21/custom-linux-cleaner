"""One administrator session per app run.

The first admin action (or app start, if enabled) launches ``privhelper.py``
through ``pkexec``: the password is asked once. The helper keeps running as
root, talks to us over a private pipe and exits when the app closes or the
user presses "Lock".
"""

from __future__ import annotations

import json
import os
import select
import subprocess
import sys
import threading
import time

HELPER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "privhelper.py")
PYTHON = "/usr/bin/python3" if os.path.exists("/usr/bin/python3") else sys.executable


class AdminError(Exception):
    pass


class AdminSession:
    def __init__(self, command: list[str] | None = None, password_timeout: float = 300):
        # pkexec clears the environment and asks for the password via the desktop's polkit agent.
        self.command = command or ["pkexec", PYTHON, "-I", HELPER]
        self.password_timeout = password_timeout
        self.proc: subprocess.Popen | None = None
        self.lock = threading.RLock()
        self.started_at: float | None = None
        self.unlocking = False
        self.seq = 0

    @property
    def active(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def status(self) -> dict:
        return {"active": self.active, "since": self.started_at if self.active else None, "unlocking": self.unlocking}

    def start(self) -> None:
        """Ask for the password once and start the helper (no-op if already running)."""
        with self.lock:
            if self.active:
                return
            self.unlocking = True
            try:
                self.proc = subprocess.Popen(self.command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                             stderr=subprocess.PIPE, text=True, bufsize=1, close_fds=True)
                line = self._readline(self.password_timeout)
            except OSError as exc:
                self.proc = None
                raise AdminError(f"Could not start the administrator helper: {exc}") from None
            finally:
                self.unlocking = False
            try:
                hello = json.loads(line) if line else {}
            except ValueError:
                hello = {}
            if not hello.get("ready"):
                err = ""
                if self.proc.poll() is None:
                    self.proc.kill()
                try:
                    err = self.proc.stderr.read() or ""
                except (OSError, ValueError):
                    pass
                rc = self.proc.wait()
                self._close_pipes(self.proc)
                self.proc = None
                if rc == 126 or "dismissed" in err.lower():
                    raise AdminError("Cancelled: the password dialog was closed.")
                if rc == 127 or "not authorized" in err.lower():
                    raise AdminError("Not authorized (wrong password or no permission).")
                raise AdminError(hello.get("error") or err.strip()[-300:] or "The administrator helper did not start.")
            self.started_at = time.time()

    def _readline(self, timeout: float) -> str:
        assert self.proc and self.proc.stdout
        ready, _, _ = select.select([self.proc.stdout], [], [], timeout)
        if not ready:
            raise AdminError("Timed out waiting for the password.")
        return self.proc.stdout.readline()

    def request(self, op: dict, timeout: float = 1900) -> dict:
        """Run one whitelisted operation as root. Starts the session if needed."""
        with self.lock:
            self.start()
            self.seq += 1
            msg = dict(op, seq=self.seq)
            try:
                self.proc.stdin.write(json.dumps(msg) + "\n")
                self.proc.stdin.flush()
                line = self._readline(timeout)
            except (OSError, ValueError, AdminError) as exc:
                self.stop()
                raise AdminError(f"The administrator helper stopped: {exc}") from None
            if not line:
                self.stop()
                raise AdminError("The administrator helper stopped unexpectedly.")
            reply = json.loads(line)
            if reply.get("seq") != self.seq:
                self.stop()
                raise AdminError("The administrator helper answered out of order.")
            return reply

    def stop(self) -> None:
        with self.lock:
            proc, self.proc = self.proc, None
            self.started_at = None
            if proc is None:
                return
            try:
                proc.stdin.close()  # helper exits on EOF
                proc.wait(timeout=5)
            except (OSError, subprocess.TimeoutExpired):
                proc.kill()
                proc.wait()
            self._close_pipes(proc)

    @staticmethod
    def _close_pipes(proc: subprocess.Popen) -> None:
        for f in (proc.stdin, proc.stdout, proc.stderr):
            try:
                if f:
                    f.close()
            except OSError:
                pass
