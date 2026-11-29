import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from disk_cleaner import admin, privhelper


def helper_cmd():
    return [sys.executable, "-I", admin.HELPER, "--dry-run"]


class HelperValidationTests(unittest.TestCase):
    """The root helper re-checks every request itself."""

    def refused(self, req):
        return privhelper.handle(req)["error"].startswith("Refused") if not privhelper.handle(req)["ok"] else False

    def setUp(self):
        self.dry = mock.patch.object(privhelper, "DRY_RUN", True)
        self.dry.start()

    def tearDown(self):
        self.dry.stop()

    def test_unknown_and_bad_names(self):
        self.assertEqual(privhelper.handle({"op": "shell", "cmd": "id"})["error"], "unknown operation")
        self.assertTrue(self.refused({"op": "apt_remove", "pkg": "gimp; rm -rf /"}))
        self.assertTrue(self.refused({"op": "snap_remove", "name": "../x"}))
        self.assertTrue(self.refused({"op": "flatpak_uninstall", "ref": "org.x --help"}))

    def test_protected_snaps_but_old_revisions_ok(self):
        self.assertTrue(self.refused({"op": "snap_remove", "name": "core22"}))
        self.assertTrue(self.refused({"op": "snap_remove", "name": "snapd"}))
        r = privhelper.handle({"op": "snap_remove", "name": "core22", "revision": "3129"})
        self.assertTrue(r["ok"])
        self.assertEqual(r["cmd"], ["snap", "remove", "core22", "--revision=3129"])
        self.assertEqual(privhelper.handle({"op": "snap_remove", "name": "spotify", "purge": True})["cmd"],
                         ["snap", "remove", "spotify", "--purge"])

    def test_apt_checks_simulation(self):
        with mock.patch.dict(os.environ, {"DISK_CLEANER_FAKE_APT_SIM": "Remv gimp [1]\n"}):
            self.assertEqual(privhelper.handle({"op": "apt_remove", "pkg": "gimp"})["cmd"], ["apt-get", "remove", "-y", "gimp"])
        with mock.patch.dict(os.environ, {"DISK_CLEANER_FAKE_APT_SIM": "Remv gimp [1]\nRemv gnome-shell [1]\n"}):
            self.assertTrue(self.refused({"op": "apt_remove", "pkg": "gimp"}))
        many = "".join(f"Remv p{i} [1]\n" for i in range(40))
        with mock.patch.dict(os.environ, {"DISK_CLEANER_FAKE_APT_SIM": many}):
            self.assertTrue(self.refused({"op": "apt_autoremove"}))

    def test_paths(self):
        with tempfile.TemporaryDirectory() as t:
            for bad in ("/etc", "/opt", "/opt/../etc", "/opt/a/b", "/home/x", "/opt/\0x"):
                self.assertTrue(self.refused({"op": "rm_opt_dir", "path": bad}), bad)
            for bad in ("/etc/passwd", "/usr/share/applications/../../../etc/x.desktop", "/usr/share/applications/x.txt",
                        os.path.join(t, "x.desktop")):
                self.assertTrue(self.refused({"op": "rm_launcher", "path": bad}), bad)


class OllamaHelperTests(unittest.TestCase):
    def test_uninstall_steps_use_fixed_paths(self):
        with tempfile.TemporaryDirectory() as t:
            binary, lib, home = os.path.join(t, "ollama"), os.path.join(t, "lib"), os.path.join(t, "share")
            open(binary, "w").close()
            os.makedirs(lib)
            os.makedirs(home)
            with mock.patch.object(privhelper, "DRY_RUN", True), \
                    mock.patch.object(privhelper, "OLLAMA_BIN", (binary,)), \
                    mock.patch.object(privhelper, "OLLAMA_LIB", (lib,)), \
                    mock.patch.object(privhelper, "OLLAMA_HOME", home), \
                    mock.patch.object(privhelper, "OLLAMA_SERVICE", os.path.join(t, "none.service")):
                keep = privhelper.handle({"op": "ollama_uninstall", "remove_models": False, "path": "/etc"})
                self.assertTrue(keep["ok"], keep)
                flat = [" ".join(c) for c in keep["cmd"]]
                self.assertIn("systemctl stop ollama", flat)
                self.assertIn(f"rm -f -- {binary}", flat)
                self.assertIn(f"rm -rf -- {lib}", flat)
                self.assertFalse(any(home in c or "userdel" in c for c in flat))  # models kept
                self.assertFalse(any("/etc" in c for c in flat))  # request paths are ignored
                full = privhelper.handle({"op": "ollama_uninstall", "remove_models": True})
                flat = [" ".join(c) for c in full["cmd"]]
                self.assertIn(f"rm -rf -- {home}", flat)
                self.assertIn("userdel ollama", flat)
            with mock.patch.object(privhelper, "OLLAMA_BIN", (os.path.join(t, "missing"),)):
                self.assertFalse(privhelper.handle({"op": "ollama_uninstall"})["ok"])

    def test_soft_failures_dont_abort(self):
        calls = []

        def fake_run(cmd, timeout=1800):
            calls.append(cmd)
            return (1, "", "not loaded") if cmd[:2] == ["systemctl", "stop"] else (0, "", "")
        with mock.patch.object(privhelper, "run", fake_run), \
                mock.patch.object(privhelper, "op_ollama_uninstall",
                                  lambda req: [["systemctl", "stop", "ollama"], ["rm", "-f", "--", "/x"]]), \
                mock.patch.dict(privhelper.OPS, {"ollama_uninstall": lambda req: [["systemctl", "stop", "ollama"], ["rm", "-f", "--", "/x"]]}):
            r = privhelper.handle({"op": "ollama_uninstall"})
        self.assertTrue(r["ok"], r)
        self.assertEqual(len(calls), 2)


class SessionTests(unittest.TestCase):
    def test_one_start_for_many_requests_then_stop(self):
        s = admin.AdminSession(command=helper_cmd())
        try:
            self.assertFalse(s.active)
            r1 = s.request({"op": "apt_clean"})
            pid = s.proc.pid
            r2 = s.request({"op": "snap_remove", "name": "spotify"})
            self.assertTrue(r1["ok"] and r2["ok"])
            self.assertEqual(s.proc.pid, pid)  # same helper: no second password prompt
            self.assertFalse(s.request({"op": "nope"})["ok"])
            self.assertTrue(s.active)
        finally:
            proc = s.proc
            s.stop()
        self.assertFalse(s.active)
        self.assertIsNotNone(proc.poll())  # helper exited when the pipe closed

    def test_cancelled_password_dialog(self):
        cmd = [sys.executable, "-c", "import sys; sys.stderr.write('Error executing command as another user: Request dismissed'); sys.exit(126)"]
        s = admin.AdminSession(command=cmd)
        with self.assertRaises(admin.AdminError) as ctx:
            s.start()
        self.assertIn("Cancelled", str(ctx.exception))
        self.assertFalse(s.active)

    def test_helper_refuses_to_run_without_root(self):
        if os.geteuid() == 0:
            self.skipTest("running as root")
        out = subprocess.run([sys.executable, "-I", admin.HELPER], input="", capture_output=True, text=True, timeout=10)
        self.assertFalse(json.loads(out.stdout.splitlines()[0])["ready"])


if __name__ == "__main__":
    unittest.main()
