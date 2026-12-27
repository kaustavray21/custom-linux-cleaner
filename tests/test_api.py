import json
import os
import tempfile
import unittest
import urllib.error
import urllib.request
from unittest import mock

from disk_cleaner.api import ApiError, App, serve
from disk_cleaner.classify import Classifier
from disk_cleaner.scanner import Scanner
from disk_cleaner.store import save_scan
from tests.helpers import build_fake_home, write


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = mock.patch.dict(os.environ, {
            "XDG_DATA_HOME": os.path.join(self.tmp.name, "data"),
            "DISK_CLEANER_TRASH_DIRS": "",  # never touch real Trash folders
            "XDG_STATE_HOME": os.path.join(self.tmp.name, "state"),
            "DISK_CLEANER_DATA": os.path.join(self.tmp.name, "app"),
        })
        self.env.start()
        from disk_cleaner import trash
        for d in trash.all_trash_dirs():  # safety net: never real Trash folders
            assert d.startswith(self.tmp.name + os.sep), f"real Trash visible in tests: {d}"
        self.home = os.path.join(self.tmp.name, "home", "tester")
        build_fake_home(self.home)
        res = Scanner([self.home], Classifier([self.home]), classify_ancestors=False).run()
        db = os.path.join(self.tmp.name, "scan.db")
        save_scan(res, db)
        self.app = App(db)

    def tearDown(self):
        self.app.store.con.close()
        self.env.stop()
        self.tmp.cleanup()

    def test_summary_and_tree(self):
        s = self.app.summary({}, {})
        self.assertTrue(s["by_owner"])
        self.assertTrue(any(i["kind"] == "venv" for i in s["top_items"]))
        t = self.app.tree({"path": os.path.join(self.home, "proj")}, {})
        names = {c["name"] for c in t["children"]}
        self.assertIn(".venv", names)
        venv = next(c for c in t["children"] if c["name"] == ".venv")
        self.assertEqual(venv["unit"]["kind"], "venv")
        self.assertEqual(venv["warn"], "")  # deleting a whole venv is fine
        sp = os.path.join(self.home, "proj", ".venv", "lib", "python3.12")
        inner = self.app.tree({"path": sp}, {})["children"][0]
        self.assertTrue(inner["warn"])  # deleting part of a venv needs confirmation

    def test_theme_setting(self):
        self.assertEqual(self.app.status({}, {})["theme"], "auto")
        self.app.set_settings({}, {"theme": "dark"})
        self.assertEqual(self.app.status({}, {})["theme"], "dark")
        self.app.set_settings({}, {"theme": "neon"})  # unknown values are ignored
        self.assertEqual(self.app.status({}, {})["theme"], "dark")

    def test_trash_then_restore(self):
        csv = os.path.join(self.home, "Downloads", "data", "train.csv")
        r = self.app.delete({}, {"paths": [csv], "mode": "trash"})
        self.assertTrue(r["results"][0]["ok"], r)
        self.assertFalse(os.path.exists(csv))
        self.assertGreater(r["freed"], 0)
        # Undo restores with the id that delete returned.
        undo_id = r["results"][0]["trash_id"]
        self.assertEqual(undo_id, self.app.trash_list({}, {})["items"][0]["id"])
        self.assertEqual(self.app.store.query("SELECT * FROM files WHERE name='train.csv'"), [])
        items = self.app.trash_list({}, {})["items"]
        self.assertEqual(items[0]["original"], csv)
        rr = self.app.trash_restore({}, {"ids": [items[0]["id"]]})
        self.assertTrue(rr["results"][0]["ok"])
        self.assertTrue(os.path.exists(csv))
        self.assertEqual(self.app.history({}, {})["items"][0]["action"], "restore")

    def test_risky_delete_needs_confirmation(self):
        inside = os.path.join(self.home, "proj", ".venv", "lib")
        with self.assertRaises(ApiError) as ctx:
            self.app.delete({}, {"paths": [inside], "mode": "permanent"})
        self.assertEqual(ctx.exception.status, 428)
        self.assertTrue(os.path.exists(inside))
        r = self.app.delete({}, {"paths": [inside], "mode": "permanent", "confirm": "DELETE"})
        self.assertTrue(r["results"][0]["ok"])
        self.assertFalse(os.path.exists(inside))

    def test_unscanned_path_refused(self):
        new = write(os.path.join(self.tmp.name, "elsewhere", "x.bin"), 100)
        r = self.app.delete({}, {"paths": [new], "mode": "permanent"})
        self.assertFalse(r["results"][0]["ok"])
        self.assertTrue(os.path.exists(new))

    def test_empty_trash(self):
        self.app.delete({}, {"paths": [os.path.join(self.home, "Pictures", "cat.jpg")], "mode": "trash"})
        r = self.app.trash_empty({}, {})
        self.assertGreater(r["freed"], 0)
        self.assertEqual(self.app.trash_list({}, {})["items"], [])

    def test_http_token_required(self):
        srv = serve(self.app)
        try:
            port = srv.server_address[1]
            req = urllib.request.Request(f"http://127.0.0.1:{port}/api/delete", method="POST",
                                         data=json.dumps({"paths": ["/x"]}).encode(),
                                         headers={"Content-Type": "application/json"})
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(req)
            self.assertEqual(ctx.exception.code, 403)
            # Form posts (what a malicious web page could send) are refused even with a token.
            req = urllib.request.Request(f"http://127.0.0.1:{port}/api/delete", method="POST", data=b"a=b",
                                         headers={"X-Token": self.app.token,
                                                  "Content-Type": "application/x-www-form-urlencoded"})
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(req)
            self.assertEqual(ctx.exception.code, 415)
        finally:
            srv.shutdown()
            srv.server_close()

    def test_ai_endpoints(self):
        from tests.ai_fake import FakeGemini
        fake = FakeGemini()
        env = mock.patch.dict(os.environ, {"DISK_CLEANER_GEMINI_URL": fake.url, "GEMINI_API_KEY": "k",
                                           "DISK_CLEANER_ENV_FILE": os.path.join(self.tmp.name, ".env")})
        env.start()
        try:
            st = self.app.ai_status({}, {})
            self.assertTrue(st["key_found"])
            self.assertNotIn("k", [str(v) for v in st.values()])  # key itself is never returned
            self.assertIsNone(st["latest"])
            fake.answer({"summary": "All good.", "highlights": [], "suggestions": [], "inspect": []})
            self.app.ai_review({}, {})
            self.app.ai.thread.join(10)
            st = self.app.ai_status({}, {})
            self.assertEqual(st["error"], "")
            self.assertEqual(st["latest"]["summary"], "All good.")
            self.assertEqual(st["budget"]["used"], 1)
            self.assertEqual(self.app.ai_report({"id": st["last_id"]}, {})["summary"], "All good.")
            with self.assertRaises(ApiError):
                self.app.ai_report({"id": "../../etc/passwd"}, {})
            with self.assertRaises(ApiError):
                self.app.ai_review({}, {"folder": "/not/scanned"})
            keep = self.app.ai_keep({}, {"path": os.path.join(self.home, "Videos"), "keep": True})["keep"]
            self.assertEqual(keep, [os.path.join(self.home, "Videos")])
            s = self.app.ai_settings({}, {"daily_cap": 5, "auto_review": False})["settings"]
            self.assertEqual((s["daily_cap"], s["auto_review"]), (5, False))
            with self.assertRaises(ApiError):
                self.app.ai_settings({}, {"model": "a/b"})
        finally:
            env.stop()
            fake.close()

    def test_changes_refresh_everything_and_ai_reports_hide_deleted(self):
        v0 = self.app.status({}, {})["version"]
        csv = os.path.join(self.home, "Downloads", "data", "train.csv")
        report = {"suggestions": [{"path": csv, "size": 5, "action": "trash"},
                                  {"path": os.path.join(self.home, "Documents", "report.pdf"), "size": 7, "action": "review"}],
                  "apps": []}
        self.assertEqual(self.app.live_report(dict(report))["trash_bytes"], 5)
        self.app.delete({}, {"paths": [csv], "mode": "trash"})
        self.assertNotEqual(self.app.status({}, {})["version"], v0)
        live = self.app.live_report(dict(report))
        self.assertEqual([s["action"] for s in live["suggestions"]], ["review"])
        self.assertEqual((live["gone"], live["trash_bytes"]), (1, 0))

    def test_apps_endpoints(self):
        from disk_cleaner import api as apimod
        icon = os.path.join(self.tmp.name, "icon.png")
        write(icon, 20)
        app = {"id": "snap:spotify", "name": "Spotify", "source": "snap", "package": "spotify", "size": 10,
               "cache_size": 1, "data_size": 2, "blocked": "", "icon_path": icon, "data": [], "cache": [],
               "desktop_files": []}
        data = {"apps": [app], "packages": {"apt": [], "snap": [app], "flatpak": []},
                "system": {"apt_cache": 5, "snap_old": [], "snap_old_size": 0}, "collected": 0}

        class FakeApps:
            def __init__(self, store):
                pass

            def collect(self):
                return dict(data, collected=__import__("time").time())

        ran = []

        def fake_execute(plan, admin=None, log=lambda l: None, run=None):
            ran.append(plan)
            return {"ok": True, "moved": []}

        with mock.patch.object(apimod.appsmod, "Apps", FakeApps), \
                mock.patch.object(apimod.appsmod, "execute", fake_execute), \
                mock.patch.object(self.app.scans, "start", lambda: None):
            r = self.app.apps_list({}, {})
            self.assertEqual(r["apps"][0]["name"], "Spotify")
            self.assertTrue(r["apps"][0]["has_icon"])
            self.assertNotIn("icon_path", r["apps"][0])
            plan = self.app.apps_plan({}, {"id": "snap:spotify"})
            self.assertEqual(plan["packages"], ["spotify"])
            self.assertNotIn("root_ops", plan)  # commands never leave the backend
            self.assertTrue(plan["needs_password"])
            with self.assertRaises(ApiError):
                self.app.apps_plan({}, {"id": "snap:not-installed"})
            with self.assertRaises(ApiError):
                self.app.apps_plan({}, {"id": "system:rm-rf"})
            self.app.apps_run({}, {"id": "snap:spotify"})
            self.app.apps.thread.join(5)
            job = self.app.apps_job({}, {})
            self.assertTrue(job["ok"], job)
            self.assertEqual(ran[0]["root_ops"], [{"op": "snap_remove", "name": "spotify", "purge": False}])
            # Icons: token may come in the query string (for <img src>), CSP forbids scripts.
            srv = serve(self.app)
            try:
                port = srv.server_address[1]
                url = f"http://127.0.0.1:{port}/api/apps/icon?id=snap%3Aspotify"
                with self.assertRaises(urllib.error.HTTPError):
                    urllib.request.urlopen(url)
                with urllib.request.urlopen(url + f"&token={self.app.token}") as res:
                    self.assertEqual(res.headers["Content-Type"], "image/png")
                    self.assertIn("sandbox", res.headers["Content-Security-Policy"])
                    self.assertEqual(len(res.read()), 20)
                with self.assertRaises(urllib.error.HTTPError) as ctx:  # query token only for icons
                    urllib.request.urlopen(f"http://127.0.0.1:{port}/api/apps?token={self.app.token}")
                self.assertEqual(ctx.exception.code, 403)
            finally:
                srv.shutdown()
                srv.server_close()


if __name__ == "__main__":
    unittest.main()
