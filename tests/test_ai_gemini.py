import os
import tempfile
import unittest
from unittest import mock

from disk_cleaner.ai.budget import Budget
from disk_cleaner.ai.gemini import Gemini, GeminiError, QuotaError
from tests.ai_fake import FakeGemini

SCHEMA = {"type": "OBJECT", "properties": {"ok": {"type": "BOOLEAN"}}}


class GeminiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.fake = FakeGemini()
        self.env = mock.patch.dict(os.environ, {"DISK_CLEANER_GEMINI_URL": self.fake.url})
        self.env.start()
        self.budget = Budget(5, os.path.join(self.tmp.name, "usage.json"))
        self.client = Gemini("secret-key", "gemini-test", self.budget)

    def tearDown(self):
        self.env.stop()
        self.fake.close()
        self.tmp.cleanup()

    def test_structured_call(self):
        self.fake.answer({"ok": True})
        data, _ = self.client.generate_json("sys", [{"role": "user", "parts": [{"text": "hi"}]}], SCHEMA)
        self.assertEqual(data, {"ok": True})
        req = self.fake.requests[-1]
        self.assertEqual(req["path"], "/models/gemini-test:generateContent")
        self.assertEqual(req["key"], "secret-key")
        self.assertNotIn("key=", req["path"])  # key only in the header
        self.assertEqual(req["body"]["generationConfig"]["responseMimeType"], "application/json")
        self.assertEqual(self.budget.status()["used"], 1)

    def test_retry_on_server_error_counts_twice(self):
        self.fake.fail(503)
        self.fake.answer({"ok": True})
        self.client.generate_json("s", [], SCHEMA)
        self.assertEqual(self.budget.status()["used"], 2)

    def test_429_marks_day_exhausted(self):
        self.fake.fail(429, "quota")
        with self.assertRaises(QuotaError):
            self.client.generate_json("s", [], SCHEMA)
        self.assertTrue(self.budget.status()["exhausted"])
        with self.assertRaises(QuotaError):  # no more network calls today
            self.client.generate_json("s", [], SCHEMA)
        self.assertEqual(len(self.fake.requests), 1)

    def test_budget_blocks_before_network(self):
        b = Budget(1, os.path.join(self.tmp.name, "u2.json"))
        c = Gemini("k", "m", b)
        self.fake.answer({"ok": True})
        c.generate_json("s", [], SCHEMA)
        with self.assertRaises(QuotaError):
            c.generate_json("s", [], SCHEMA)
        self.assertEqual(len(self.fake.requests), 1)

    def test_errors_never_contain_key(self):
        self.fake.fail(400, "API key secret-key not valid")
        with self.assertRaises(GeminiError) as ctx:
            self.client.generate_json("s", [], SCHEMA)
        self.assertNotIn("secret-key", str(ctx.exception))

    def test_check_model_and_missing_key(self):
        self.assertTrue(self.client.check_model())
        self.assertFalse(Gemini("k", "missing-model", self.budget).check_model())
        self.assertEqual(self.budget.status()["used"], 0)
        with self.assertRaises(GeminiError):
            Gemini("", "m", self.budget)


if __name__ == "__main__":
    unittest.main()
