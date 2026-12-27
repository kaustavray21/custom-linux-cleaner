import os
import tempfile
import unittest
from unittest import mock

from disk_cleaner.ai import guard
from disk_cleaner.ai.gemini import BASE_URL, base_url


class GuardTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        env = os.path.join(self.tmp.name, ".env")
        with open(env, "w") as fh:
            fh.write("DB_URL=very-private-value-123\n")
        self.env = mock.patch.dict(os.environ, {"DISK_CLEANER_ENV_FILE": env})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def test_private_paths(self):
        for p in ("/home/a/.ssh/config", "/home/a/proj/.env", "/home/a/proj/prod.env", "/x/server.pem",
                  "/x/client_secret.json", "/x/passwords.txt", "/home/a/.aws/x"):
            self.assertTrue(guard.is_private(p), p)
        for p in ("/home/a/Videos/holiday.mp4", "/home/a/proj/.venv", "/home/a/envs/ml"):
            self.assertFalse(guard.is_private(p), p)

    def test_secrets_are_blanked(self):
        secrets = ["AIza" + "a" * 35, "ghp_" + "b" * 36, "sk-" + "c" * 30, "hunter2pass", "me@example.com",
                   "very-private-value-123"]
        text = ("key %s gh %s ai %s password=%s mail %s env %s size 4 GB" % tuple(secrets))
        out, n = guard.redact(text)
        for s in secrets:
            self.assertNotIn(s, out)
        self.assertEqual(n, len(secrets))
        self.assertIn("size 4 GB", out)

    def test_key_only_goes_to_google_or_this_computer(self):
        for url, expected in (("https://evil.example/v1", BASE_URL), ("http://127.0.0.1:9/x", "http://127.0.0.1:9/x")):
            with mock.patch.dict(os.environ, {"DISK_CLEANER_GEMINI_URL": url}):
                self.assertEqual(base_url(), expected)
