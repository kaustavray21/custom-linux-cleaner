import os
import tempfile
import time
import unittest

from disk_cleaner.watcher import Inotify


class InotifyTests(unittest.TestCase):
    def test_sees_new_file(self):
        with tempfile.TemporaryDirectory() as d:
            ino = Inotify()
            try:
                self.assertTrue(ino.add(d))
                with open(os.path.join(d, "new.txt"), "w") as fh:
                    fh.write("x")
                deadline = time.time() + 3
                events = []
                while time.time() < deadline and not events:
                    events = ino.read(0.5)
                self.assertIn((d, "new.txt"), events)
            finally:
                ino.close()


class ChangeCheckTests(unittest.TestCase):
    def test_changed_folders(self):
        from disk_cleaner.classify import Classifier
        from disk_cleaner.scanner import Scanner
        from disk_cleaner.store import Store, save_scan
        from disk_cleaner.watcher import AutoScanner
        from tests.helpers import build_fake_home, write

        with tempfile.TemporaryDirectory() as tmp:
            home = os.path.join(tmp, "home")
            build_fake_home(home)
            db = os.path.join(tmp, "scan.db")
            save_scan(Scanner([home], Classifier([home]), classify_ancestors=False).run(), db)

            class FakeApp:
                store = Store(db)
            auto = AutoScanner(FakeApp, home=home)
            self.assertEqual(auto.changed_folders(), [])
            time.sleep(0.01)
            write(os.path.join(home, "Downloads", "fresh.zip"), 2000)
            self.assertIn(os.path.join(home, "Downloads"), auto.changed_folders())
            FakeApp.store.con.close()


if __name__ == "__main__":
    unittest.main()
