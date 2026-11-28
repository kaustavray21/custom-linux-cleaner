import os
import tempfile
import unittest

from disk_cleaner.classify import Classifier
from disk_cleaner.scanner import Scanner
from disk_cleaner.store import Store, save_scan
from tests.helpers import build_fake_home


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = os.path.join(self.tmp.name, "home", "tester")
        build_fake_home(self.home)
        self.res = Scanner([self.home], Classifier([self.home]), classify_ancestors=False).run()
        self.db = os.path.join(self.tmp.name, "scan.db")
        save_scan(self.res, self.db)
        self.store = Store(self.db)

    def tearDown(self):
        self.store.con.close()
        self.tmp.cleanup()

    def test_roundtrip(self):
        meta = self.store.meta()
        self.assertEqual(meta["total_size"], self.res.total_size)
        self.assertEqual(meta["dir_count"], len(self.res.dirs))
        self.assertEqual(len(self.store.query("SELECT * FROM units")), len(self.res.units))
        root = self.store.dir_by_path(self.home)
        self.assertEqual(root["size"], self.res.total_size)

    def test_atomic_replace_keeps_old_until_done(self):
        # Writing a new scan leaves no temp file and replaces the old one.
        save_scan(self.res, self.db)
        self.assertFalse(os.path.exists(self.db + ".new"))
        self.store.reload()
        self.assertTrue(self.store.has_scan)

    def test_forget_folder(self):
        venv = os.path.join(self.home, "proj", ".venv")
        venv_size = self.store.dir_by_path(venv)["size"]
        proj_before = self.store.dir_by_path(os.path.join(self.home, "proj"))["size"]
        venv_total_before = self.store.one("SELECT bytes FROM owner_totals WHERE kind='venv'")["bytes"]
        freed = self.store.forget_path(venv)
        self.assertEqual(freed, venv_size)
        self.assertIsNone(self.store.dir_by_path(venv))
        self.assertEqual(self.store.query("SELECT * FROM units WHERE kind='venv'"), [])
        self.assertEqual(self.store.dir_by_path(os.path.join(self.home, "proj"))["size"], proj_before - venv_size)
        self.assertEqual(self.store.dir_by_path(self.home)["size"], self.res.total_size - venv_size)
        self.assertEqual(self.store.one("SELECT bytes FROM owner_totals WHERE kind='venv'")["bytes"],
                         venv_total_before - venv_size)
        self.assertEqual(self.store.meta()["freed"], venv_size)

    def test_forget_file(self):
        csv_path = os.path.join(self.home, "Downloads", "data", "train.csv")
        before = self.store.one("SELECT bytes, count FROM type_totals WHERE category='datasets'")
        freed = self.store.forget_path(csv_path)
        self.assertGreater(freed, 0)
        after = self.store.one("SELECT bytes, count FROM type_totals WHERE category='datasets'")
        self.assertEqual(after["count"], before["count"] - 1)
        self.assertEqual(self.store.query("SELECT * FROM files WHERE name='train.csv'"), [])
        self.assertEqual(self.store.dir_by_path(self.home)["size"], self.res.total_size - freed)


if __name__ == "__main__":
    unittest.main()
