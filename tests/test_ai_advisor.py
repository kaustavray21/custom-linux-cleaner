import json
import os
import tempfile
import time
import unittest
from unittest import mock

from disk_cleaner.ai import advisor
from disk_cleaner.ai.budget import Budget
from disk_cleaner.ai.gemini import Gemini
from disk_cleaner.classify import Classifier
from disk_cleaner.scanner import Scanner
from disk_cleaner.store import Store, save_scan
from tests.ai_fake import FakeGemini
from tests.helpers import build_fake_home, write


class AdvisorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.fake = FakeGemini()
        self.env = mock.patch.dict(os.environ, {
            "DISK_CLEANER_DATA": os.path.join(self.tmp.name, "app"),
            "DISK_CLEANER_GEMINI_URL": self.fake.url,
            "DISK_CLEANER_ENV_FILE": os.path.join(self.tmp.name, ".env"),
        })
        self.env.start()
        self.home = os.path.join(self.tmp.name, "home", "tester")
        build_fake_home(self.home)
        write(f"{self.home}/.cache/big/blob", 60 * 1024 * 1024, b"z")  # a 60 MB cache
        res = Scanner([self.home], Classifier([self.home]), classify_ancestors=False).run()
        save_scan(res, os.path.join(self.tmp.name, "scan.db"))
        self.store = Store(os.path.join(self.tmp.name, "scan.db"))
        self.budget = Budget(10, os.path.join(self.tmp.name, "usage.json"))
        self.client = Gemini("k", "gemini-test", self.budget)

    def tearDown(self):
        self.store.con.close()
        self.env.stop()
        self.fake.close()
        self.tmp.cleanup()

    def fake_apps(self, store):
        now = time.time()
        def app(i, name, opened, **kw):
            return {"id": f"snap:{name}", "name": name, "source": "snap", "comment": "", "size": 100 * i,
                    "cache_size": 10, "data_size": 20, "last_opened": opened, "usage_score": 1.0, "running": False,
                    "blocked": "", "icon_path": None, **kw}
        return {"usage_known": True, "system": {"apt_cache": 5, "snap_old_size": 7, "autoremove": []}, "apps": [
            app(5, "oldapp", now - 200 * 86400),
            app(4, "recent", now - 3 * 86400),
            app(3, "neverused", None),
            app(2, "busy", now - 300 * 86400, running=True),
            app(1, "core", None, blocked="Core system snap"),
        ]}

    def advisor(self):
        return advisor.Advisor(self.store, home=self.home, client=self.client, apps_provider=self.fake_apps)

    def brief(self, request_index=0) -> dict:
        text = self.fake.requests[request_index]["body"]["contents"][0]["parts"][0]["text"]
        return json.loads(text.split("\n", 1)[1])

    def cache_id(self, brief: dict) -> str:
        return next(c["id"] for c in brief["candidates"] if c["path"] == "~/.cache/big/")

    def test_review_validates_and_saves(self):
        # Answer is queued before we know ids, so peek with a dry first run.
        self.fake.answer({"summary": "s", "highlights": [], "suggestions": [], "inspect": []})
        self.advisor().review()
        cid = self.cache_id(self.brief())
        self.fake.answer({"summary": "Disk is fine.", "highlights": ["cache is big"], "inspect": [], "suggestions": [
            {"id": cid, "action": "trash", "reason": "cache", "confidence": "high", "risk": "safe"},
            {"id": "c999", "action": "trash", "reason": "made up", "confidence": "high", "risk": "safe"},
            {"id": cid, "action": "trash", "reason": "dup", "confidence": "high", "risk": "safe"},
        ]})
        r = self.advisor().review(kind="daily")
        self.assertEqual(len(r["suggestions"]), 1)
        s = r["suggestions"][0]
        self.assertEqual(s["path"], f"{self.home}/.cache/big")
        self.assertGreaterEqual(s["size"], 60 * 1024 * 1024)  # size from our scan
        self.assertEqual(r["dropped"], 1)
        self.assertEqual(r["trash_bytes"], s["size"])
        self.assertEqual(advisor.load_report()["id"], r["id"])
        self.assertTrue(advisor.daily_done_today())
        # Home folder is never sent to Google.
        self.assertNotIn(self.home, json.dumps(self.fake.requests[-1]["body"]))

    def test_followup_inspection(self):
        self.fake.answer({"summary": "s", "highlights": [], "suggestions": [], "inspect": []})
        self.advisor().review()
        cid = self.cache_id(self.brief())
        self.fake.answer({"summary": "need a look", "highlights": [], "suggestions": [], "inspect": [cid, "c999"]})
        self.fake.answer({"summary": "final", "highlights": [], "inspect": [], "suggestions": [
            {"id": cid, "action": "trash", "reason": "ok", "confidence": "high", "risk": "safe"}]})
        r = self.advisor().review()
        self.assertEqual(r["summary"], "final")
        self.assertEqual(r["requests"], 2)
        follow = self.fake.requests[-1]["body"]["contents"]
        self.assertEqual([c["role"] for c in follow], ["user", "model", "user"])
        self.assertIn("blob", follow[2]["parts"][0]["text"])

    def test_keep_list_excludes_and_in_use_downgrades(self):
        advisor.set_keep(f"{self.home}/.cache/big", True)
        self.fake.answer({"summary": "s", "highlights": [], "suggestions": [], "inspect": []})
        self.advisor().review()
        self.assertFalse(any(c["path"] == "~/.cache/big/" for c in self.brief(0)["candidates"]))
        self.assertIn("~/.cache/big", self.brief(0)["user_marked_keep"])
        advisor.set_keep(f"{self.home}/.cache/big", False)
        self.fake.answer({"summary": "s", "highlights": [], "suggestions": [], "inspect": []})
        self.advisor().review()
        cid = self.cache_id(self.brief(1))
        self.fake.answer({"summary": "s", "highlights": [], "inspect": [], "suggestions": [
            {"id": cid, "action": "trash", "reason": "x", "confidence": "high", "risk": "safe"}]})
        with open(f"{self.home}/.cache/big/blob", "rb"):
            r = self.advisor().review()
        self.assertEqual(r["suggestions"][0]["action"], "review")
        self.assertEqual(r["suggestions"][0]["risk"], "caution")

    def test_personal_files_need_proof_for_trash(self):
        # A folder review makes personal files candidates; the first run just reveals the ids.
        self.fake.answer({"summary": "s", "highlights": [], "suggestions": [], "inspect": []})
        self.advisor().review(focus=f"{self.home}/Downloads")
        b = self.brief(0)
        cid = next(c["id"] for c in b["candidates"] if c["path"] == "~/Downloads/backup.tar.gz")
        self.fake.answer({"summary": "s", "highlights": [], "inspect": [], "suggestions": [
            {"id": cid, "action": "trash", "reason": "old", "confidence": "high", "risk": "safe"}]})
        r = self.advisor().review(focus=f"{self.home}/Downloads")
        self.assertEqual(r["suggestions"][0]["action"], "review")

    def test_folder_review_and_disabled(self):
        self.fake.answer({"summary": "proj", "highlights": [], "suggestions": [], "inspect": []})
        r = self.advisor().review(focus=f"{self.home}/proj")
        self.assertEqual(r["kind"], "folder")
        self.assertIn("folder review", self.brief()["mode"])
        self.assertIsNone(advisor.load_report())  # folder reports aren't "the latest daily report"
        from disk_cleaner.ai.config import save_ai_settings
        save_ai_settings({"enabled": False})
        with self.assertRaises(advisor.AdvisorError):
            self.advisor().review()

    def test_app_suggestions_only_for_long_unused_apps(self):
        self.fake.answer({"summary": "s", "highlights": [], "suggestions": [], "inspect": [], "apps": []})
        self.advisor().review()
        b = self.brief()
        ids = {a["name"]: a["id"] for a in b["applications"]}
        self.assertNotIn("core", ids)  # protected apps are never offered
        self.assertEqual(next(a for a in b["applications"] if a["name"] == "neverused")["last_opened_days_ago"],
                         "never (no record)")
        self.assertIn("old_snap_versions", b["system_cleanup"])
        self.fake.answer({"summary": "s", "highlights": [], "suggestions": [], "inspect": [], "apps": [
            {"id": ids["oldapp"], "action": "remove", "reason": "unused 200 days", "confidence": "high"},
            {"id": ids["neverused"], "action": "remove", "reason": "never opened", "confidence": "medium"},
            {"id": ids["recent"], "action": "remove", "reason": "big", "confidence": "low"},
            {"id": ids["busy"], "action": "remove", "reason": "old", "confidence": "low"},
            {"id": ids["recent"], "action": "keep", "reason": "dup", "confidence": "low"},
            {"id": "a99", "action": "remove", "reason": "made up", "confidence": "high"},
        ]})
        r = self.advisor().review()
        got = {(a["name"], a["action"]) for a in r["apps"]}
        self.assertEqual(got, {("oldapp", "remove"), ("neverused", "remove")})
        self.assertEqual(r["apps_dropped"], 3)  # used recently, running, invented id
        advisor.set_keep("app:snap:oldapp", True)
        self.fake.answer({"summary": "s", "highlights": [], "suggestions": [], "inspect": [], "apps": []})
        self.advisor().review()
        self.assertNotIn("oldapp", [a["name"] for a in self.brief(2)["applications"]])

    def test_prune_old_reports(self):
        old = os.path.join(advisor.reports_dir(), "20200101-000000-daily.json")
        with open(old, "w") as fh:
            json.dump({"id": "x"}, fh)
        t = time.time() - 40 * 86400
        os.utime(old, (t, t))
        advisor.prune_reports()
        self.assertFalse(os.path.exists(old))



class CliTests(unittest.TestCase):
    def test_daily_review_is_noop_when_disabled(self):
        from disk_cleaner import cli
        from disk_cleaner.ai.config import save_ai_settings
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.dict(os.environ, {"DISK_CLEANER_DATA": tmp, "DISK_CLEANER_GEMINI_URL": "http://127.0.0.1:9"}):
            save_ai_settings({"auto_review": False})
            self.assertEqual(cli.main(["ai-review", "--daily", "--quiet"]), 0)
            self.assertEqual(os.listdir(advisor.reports_dir()), [])


if __name__ == "__main__":
    unittest.main()
