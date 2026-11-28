import os
import subprocess
import tempfile
import time
import unittest
from unittest import mock

from disk_cleaner.ai import tools
from disk_cleaner.classify import Classifier
from disk_cleaner.scanner import Scanner
from disk_cleaner.store import Store, save_scan
from tests.helpers import build_fake_home, write

KB = 1024


def age(path: str, days: int) -> None:
    t = time.time() - days * 86400
    os.utime(path, (t, t))


class ToolsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = mock.patch.dict(os.environ, {"DISK_CLEANER_DATA": os.path.join(self.tmp.name, "app")})
        self.env.start()
        self.home = os.path.join(self.tmp.name, "home", "tester")
        build_fake_home(self.home)
        h = self.home
        write(f"{h}/Videos/old-movie.mkv", 300 * KB)
        age(f"{h}/Videos/old-movie.mkv", 400)
        write(f"{h}/Downloads/tool.tar.gz", 200 * KB)
        os.makedirs(f"{h}/Downloads/tool", exist_ok=True)
        write(f"{h}/Downloads/tool/README", 10)
        # A stale venv
        write(f"{h}/old/.venv/pyvenv.cfg", 0)
        with open(f"{h}/old/.venv/pyvenv.cfg", "w") as fh:
            fh.write("home = /nonexistent/python/bin\nversion = 3.8.0\n")
        write(f"{h}/old/.venv/lib/python3.8/site-packages/x/a.so", 50 * KB)
        for root, dirs, files in os.walk(f"{h}/old"):
            for n in dirs + files:
                age(os.path.join(root, n), 200)
        res = Scanner([h], Classifier([h]), classify_ancestors=False).run()
        save_scan(res, os.path.join(self.tmp.name, "scan.db"))
        self.store = Store(os.path.join(self.tmp.name, "scan.db"))

    def tearDown(self):
        self.store.con.close()
        self.env.stop()
        self.tmp.cleanup()

    def collector(self, **kw):
        return tools.Collector(self.store, home=self.home, **kw)

    def test_collects_candidates_with_signals(self):
        c = self.collector()
        c.big_user_files(min_size=100 * KB)
        c.downloads_leftovers(min_size=100 * KB)
        c.stale_envs()
        c.caches_and_build(min_size=1)
        items = {i["path"]: i for i in c.finish()}
        movie = items[f"{self.home}/Videos/old-movie.mkv"]
        self.assertTrue(any("not modified for" in s for s in movie["signals"]))
        tarball = items[f"{self.home}/Downloads/tool.tar.gz"]
        self.assertTrue(any("already extracted" in s for s in tarball["signals"]))
        self.assertTrue(tarball["proof"])
        self.assertFalse(movie["proof"])
        venv = items[f"{self.home}/old/.venv"]
        self.assertTrue(any("broken" in s for s in venv["signals"]))
        self.assertIn(f"{self.home}/.cache/pip", items)
        ids = [i["id"] for i in items.values()]
        self.assertEqual(len(ids), len(set(ids)))
        brief = c.brief_item(movie)
        self.assertTrue(brief["path"].startswith("~/"))
        self.assertNotIn(self.home, str(brief))

    def test_exclude_keep_and_protected_are_never_candidates(self):
        c = self.collector(exclude=[f"{self.home}/Videos"], keep=[f"{self.home}/Downloads/tool.tar.gz"])
        c.big_user_files(min_size=1)
        c.downloads_leftovers(min_size=1)
        c.add(f"{self.home}/.ssh/id_rsa", 1, None, "x", "test")
        paths = [i["path"] for i in c.finish()]
        self.assertFalse(any(p.startswith(f"{self.home}/Videos") for p in paths))
        self.assertNotIn(f"{self.home}/Downloads/tool.tar.gz", paths)
        self.assertNotIn(f"{self.home}/.ssh/id_rsa", paths)

    def test_nested_candidates_collapse_to_outer(self):
        c = self.collector()
        c.add(f"{self.home}/proj/web/node_modules", 10, None, "nm", "t")
        c.add(f"{self.home}/proj/web/node_modules/react", 5, None, "nm", "t")
        self.assertEqual([i["path"] for i in c.finish()], [f"{self.home}/proj/web/node_modules"])

    def test_in_use_and_git_flags(self):
        path = f"{self.home}/Downloads/backup.tar.gz"
        subprocess.run(["git", "init", "-q", f"{self.home}/Downloads"], check=True)
        c = self.collector()
        c.add(path, 1, None, "x", "t")
        with open(path, "rb"):
            item = c.finish()[0]
        self.assertTrue(item.get("in_use"))
        self.assertTrue(item.get("git_dirty"))
        self.assertTrue(any("untracked" in s for s in item["signals"]))

    def test_folder_mode(self):
        items = self.collector().collect_folder(f"{self.home}/proj")
        names = {os.path.basename(i["path"]) for i in items}
        self.assertIn(".venv", names)
        with self.assertRaises(ValueError):
            self.collector().collect_folder("/definitely/not/scanned")

    def test_growth(self):
        prev = {"/a": 100, "/a/b": 50}
        cur = {"/a": 1000, "/a/b": 940, "/c": 500}
        g = tools.growth(prev, cur, min_delta=300)
        self.assertEqual([x["path"] for x in g], ["/a/b", "/c"])  # /a explained by /a/b
        self.assertTrue(g[1]["new"])
        self.assertEqual(tools.growth({}, cur), [])


if __name__ == "__main__":
    unittest.main()
