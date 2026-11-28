import os
import tempfile
import unittest

from disk_cleaner.classify import Classifier
from disk_cleaner.duplicates import DuplicateFinder
from disk_cleaner.scanner import Scanner
from disk_cleaner.store import Store, save_scan
from tests.helpers import build_fake_home, write


class DuplicateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = os.path.join(self.tmp.name, "home")
        build_fake_home(self.home)
        # same size, same start and end, different middle -> must NOT be duplicates
        a = bytearray(b"m" * 20000)
        b = bytearray(a)
        b[10000] = ord("X")
        for name, data in (("a.bin", a), ("b.bin", b)):
            os.makedirs(os.path.join(self.home, "Downloads"), exist_ok=True)
            with open(os.path.join(self.home, "Downloads", name), "wb") as fh:
                fh.write(data)
        write(os.path.join(self.home, "Documents", "copy.pdf"), 20_000)  # same bytes as report.pdf
        res = Scanner([self.home], Classifier([self.home]), classify_ancestors=False).run()
        db = os.path.join(self.tmp.name, "scan.db")
        save_scan(res, db)
        self.store = Store(db)
        self.hdb = os.path.join(self.tmp.name, "hashes.db")

    def tearDown(self):
        self.store.con.close()
        self.tmp.cleanup()

    def groups(self, finder):
        return [sorted(os.path.basename(m["path"]) for m in g["members"]) for g in finder.results()["groups"]]

    def test_finds_real_duplicates_only(self):
        f = DuplicateFinder(self.store, self.hdb, min_size=1024)
        f.run()
        groups = self.groups(f)
        self.assertIn(["cat.jpg", "copy-of-cat.jpg"], groups)
        self.assertTrue(any("copy.pdf" in g for g in groups))
        self.assertNotIn(["a.bin", "b.bin"], groups)
        # Library files (numpy inside the venv) are never offered as duplicates.
        self.assertFalse(any("core.so" in g for g in groups))
        r = f.results()
        self.assertGreater(r["wasted"], 0)

    def test_deleted_member_drops_group(self):
        f = DuplicateFinder(self.store, self.hdb, min_size=1024)
        f.run()
        os.unlink(os.path.join(self.home, "Pictures", "copy-of-cat.jpg"))
        self.assertNotIn(["cat.jpg", "copy-of-cat.jpg"], self.groups(f))

    def test_cache_reused(self):
        DuplicateFinder(self.store, self.hdb, min_size=1024).run()
        f = DuplicateFinder(self.store, self.hdb, min_size=1024)
        f.run()
        self.assertEqual(f.progress.bytes, 0)  # nothing re-read in full

    def test_min_size(self):
        f = DuplicateFinder(self.store, self.hdb, min_size=45_000)
        f.run()
        self.assertEqual(self.groups(f), [["cat.jpg", "copy-of-cat.jpg"]])


if __name__ == "__main__":
    unittest.main()
