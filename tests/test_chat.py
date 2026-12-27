import json
import os
import unittest
import urllib.error
import urllib.request
from unittest import mock

from disk_cleaner.api import ApiError, serve
from tests.ai_fake import FakeGemini
from tests import test_api


class ChatTests(unittest.TestCase):
    """The chat endpoint and the local server's access checks."""

    def setUp(self):
        test_api.ApiTests.setUp(self)
        self.fake = FakeGemini()
        self.ai_env = mock.patch.dict(os.environ, {
            "DISK_CLEANER_GEMINI_URL": self.fake.url, "GEMINI_API_KEY": "test-key-0000000000",
            "DISK_CLEANER_ENV_FILE": os.path.join(self.tmp.name, "none.env")})
        self.ai_env.start()

    def tearDown(self):
        self.ai_env.stop()
        self.fake.close()
        test_api.ApiTests.tearDown(self)

    def test_question_is_redacted_and_answered(self):
        self.fake.answer({"answer": "Videos are biggest.", "items": ["f1", "nope"], "followups": ["And caches?"]})
        secret = "ghp_" + "z" * 36
        r = self.app.ai_chat({}, {"message": "my token is " + secret + " what is big?",
                                  "history": [{"role": "user", "text": "password=swordfish99"}]})
        self.assertEqual(r["answer"], "Videos are biggest.")
        self.assertEqual(len(r["items"]), 1)  # unknown ids are ignored
        self.assertTrue(r["redacted"])
        sent = json.dumps(self.fake.requests[-1]["body"])
        self.assertNotIn(secret, sent)
        self.assertNotIn("swordfish99", sent)
        self.assertEqual(r["budget"]["used"], 1)

    def test_private_files_are_not_listed(self):
        self.assertNotIn(".ssh", self.app.ai_context({}, {})["text"])

    def test_empty_question_refused(self):
        with self.assertRaises(ApiError):
            self.app.ai_chat({}, {"message": "  "})
        self.assertEqual(self.fake.requests, [])

    def test_other_hosts_and_pages_are_refused(self):
        srv = serve(self.app)
        base = "http://127.0.0.1:%d" % srv.server_address[1]

        def status(headers, data=None):
            req = urllib.request.Request(base + "/api/status" if data is None else base + "/api/scan/cancel",
                                         data=data, headers={"X-Token": self.app.token,
                                                             "Content-Type": "application/json", **headers})
            try:
                with urllib.request.urlopen(req, timeout=10) as res:
                    return res.status
            except urllib.error.HTTPError as exc:
                return exc.code

        try:
            self.assertEqual(status({}), 200)
            self.assertEqual(status({"Host": "evil.example"}), 403)
            self.assertEqual(status({"Origin": "http://evil.example"}, b"{}"), 403)
            self.assertEqual(status({"Origin": base}, b"{}"), 200)
        finally:
            srv.shutdown()
            srv.server_close()
