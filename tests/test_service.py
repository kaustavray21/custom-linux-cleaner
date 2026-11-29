import os
import subprocess
import tempfile
import unittest
from unittest import mock

from disk_cleaner import service


class ServiceTests(unittest.TestCase):
    def test_units_written_and_enabled(self):
        calls = []

        def fake(*args):
            calls.append(args)
            return subprocess.CompletedProcess(args, 0, "", "")

        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": tmp}), \
                mock.patch.object(service, "_systemctl", side_effect=fake):
            service.install(12)
            d = os.path.join(tmp, "systemd", "user")
            with open(os.path.join(d, "disk-cleaner-scan.timer")) as fh:
                timer = fh.read()
            with open(os.path.join(d, "disk-cleaner-scan.service")) as fh:
                svc = fh.read()
            self.assertIn("OnCalendar=*-*-* 00/12:00:00", timer)
            self.assertIn("Persistent=true", timer)
            self.assertIn("OnBootSec=10min", timer)
            self.assertIn("-m disk_cleaner scan --quiet", svc)
            self.assertIn("ExecStartPost=-", svc)
            self.assertIn("-m disk_cleaner ai-review --daily --quiet", svc)
            self.assertIn(f'Environment="PYTHONPATH={service.PACKAGE_ROOT}"', svc)
            self.assertIn("IOSchedulingClass=idle", svc)
            self.assertIn(("enable", "--now", "disk-cleaner-scan.timer"), calls)
            service.install(24, enable=False)
            self.assertIn(("disable", "--now", "disk-cleaner-scan.timer"), calls)
            service.uninstall()
            self.assertEqual(os.listdir(d), [])


    def test_schedule_uses_wall_clock(self):
        self.assertEqual(service.schedule(24), "OnCalendar=daily")
        self.assertEqual(service.schedule(6), "OnCalendar=*-*-* 00/6:00:00")
        self.assertEqual(service.schedule(168), "OnCalendar=weekly")
        self.assertEqual(service.schedule(72), "OnCalendar=*-*-1/3 00:00:00")
        self.assertEqual(service.schedule(5), "OnUnitActiveSec=5h")

    def test_paths_with_spaces_and_percent(self):
        text = service.service_text("/home/u/my projects/100% clean")
        self.assertIn('Environment="PYTHONPATH=/home/u/my projects/100%% clean"', text)


if __name__ == "__main__":
    unittest.main()
