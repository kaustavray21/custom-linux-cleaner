import datetime as dt
import os
import tempfile
import unittest
from unittest import mock

from disk_cleaner.ai import config
from disk_cleaner.ai.budget import PACIFIC, Budget, quota_day


class ConfigTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.envfile = os.path.join(self.tmp.name, ".env")
        self.env = mock.patch.dict(os.environ, {
            "DISK_CLEANER_DATA": os.path.join(self.tmp.name, "app"),
            "DISK_CLEANER_ENV_FILE": self.envfile,
        })
        self.env.start()
        os.environ.pop("GEMINI_API_KEY", None)
        os.environ.pop("GEMINI_MODEL", None)

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def test_key_from_env_file(self):
        self.assertEqual(config.api_key(), "")
        with open(self.envfile, "w") as fh:
            fh.write("# comment\nOTHER=1\nexport GEMINI_API_KEY=\"abc123\"\n")
        self.assertEqual(config.api_key(), "abc123")
        self.assertEqual(config.key_source(), self.envfile)

    def test_environment_wins(self):
        with open(self.envfile, "w") as fh:
            fh.write("GEMINI_API_KEY=file\n")
        with mock.patch.dict(os.environ, {"GEMINI_API_KEY": "env"}):
            self.assertEqual(config.api_key(), "env")
            self.assertEqual(config.key_source(), "environment")

    def test_settings_defaults_and_save(self):
        s = config.ai_settings()
        self.assertEqual(s["model"], config.DEFAULT_MODEL)
        self.assertEqual(s["daily_cap"], 15)
        s = config.save_ai_settings({"daily_cap": 99, "model": "models/gemini-x", "notify": False})
        self.assertEqual(s["daily_cap"], 20)
        self.assertEqual(s["model"], "gemini-x")
        self.assertFalse(s["notify"])
        with self.assertRaises(ValueError):
            config.save_ai_settings({"model": "../evil"})


class BudgetTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.now = dt.datetime(2026, 11, 29, 23, 30, tzinfo=PACIFIC)
        self.budget = Budget(3, os.path.join(self.tmp.name, "usage.json"), clock=lambda: self.now)

    def tearDown(self):
        self.tmp.cleanup()

    def test_cap_and_reset_at_pacific_midnight(self):
        self.assertTrue(all(self.budget.reserve() for _ in range(3)))
        self.assertFalse(self.budget.reserve())
        self.assertEqual(self.budget.status()["left"], 0)
        self.now = self.now + dt.timedelta(hours=1)  # 00:30 Pacific next day
        self.assertEqual(quota_day(self.now), "2026-11-30")
        self.assertTrue(self.budget.reserve())
        self.assertEqual(self.budget.status()["used"], 1)

    def test_exhausted_blocks_until_reset(self):
        self.budget.mark_exhausted()
        self.assertFalse(self.budget.reserve())
        self.assertTrue(self.budget.status()["exhausted"])
        self.now = self.now + dt.timedelta(hours=1)
        self.assertTrue(self.budget.reserve())


if __name__ == "__main__":
    unittest.main()
