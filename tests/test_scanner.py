import os
import tempfile
import unittest

from disk_cleaner.classify import Classifier
from disk_cleaner.scanner import Scanner, read_mounts
from tests.helpers import build_fake_home


class ScannerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.home = os.path.join(cls.tmp.name, "home", "tester")
        build_fake_home(cls.home)
        cls.res = Scanner([cls.home], Classifier([cls.home]), classify_ancestors=False).run()
        cls.by_path = {d.path: d for d in cls.res.dirs}

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def personal(self):
        return {(self.by_dir(f.dir_id), f.name): f for f in self.res.files if f.owner == "user"}

    def by_dir(self, dir_id):
        return os.path.relpath(self.res.dirs[dir_id].path, self.home)

    def test_personal_files_listed(self):
        names = {name for (_, name) in self.personal()}
        self.assertTrue(names & {"report.pdf", "report-hardlink.pdf"})
        self.assertIn("cat.jpg", names)
        self.assertIn("train.csv", names)
        self.assertIn("backup.tar.gz", names)
        self.assertNotIn("tiny.txt", names)  # below 1 KB

    def test_library_files_not_listed(self):
        names = {name for (_, name) in self.personal()}
        self.assertNotIn("manual.pdf", names)
        self.assertNotIn("core.so", names)
        self.assertNotIn("index.js", names)
        self.assertNotIn("blob", names)
        self.assertNotIn("old.mp4", names)

    def test_hardlink_counted_once(self):
        pdfs = [f for f in self.res.files if f.name.startswith("report")]
        self.assertEqual(len(pdfs), 1)

    def test_symlink_not_followed(self):
        self.assertNotIn(os.path.join(self.home, "Documents", "pictures-link"), self.by_path)

    def test_units(self):
        kinds = {(u.kind, u.label) for u in self.res.units}
        self.assertIn(("venv", "proj"), kinds)
        self.assertIn(("pylib", "numpy"), kinds)
        self.assertIn(("node_modules", "web"), kinds)
        self.assertIn(("git", "proj"), kinds)
        self.assertIn(("build", "Python bytecode"), kinds)
        self.assertIn(("cache", "pip"), kinds)
        self.assertIn(("model", "org/tiny"), kinds)
        self.assertIn(("trash", "Trash"), kinds)
        self.assertIn(("app_data", "SomeApp"), kinds)
        # Nested node_modules is part of the outer one, not a second unit.
        self.assertEqual(sum(1 for u in self.res.units if u.kind == "node_modules"), 1)

    def test_numpy_recorded_inside_venv(self):
        venv_dir = self.by_path[os.path.join(self.home, "proj", ".venv")].id
        numpy = [u for u in self.res.units if u.kind == "pylib" and u.label == "numpy"]
        self.assertEqual(len(numpy), 2)  # package folder + dist-info
        self.assertTrue(all(u.owner_dir == venv_dir for u in numpy))

    def test_sizes_add_up(self):
        root = self.res.dirs[0]
        self.assertEqual(root.size, sum(d.direct_size for d in self.res.dirs))
        self.assertEqual(root.size, self.res.total_size)
        venv = self.by_path[os.path.join(self.home, "proj", ".venv")]
        self.assertGreater(venv.size, 100_000)
        self.assertGreater(self.res.owner_totals["venv"], 100_000)
        self.assertGreater(self.res.owner_totals["model"], 0)
        self.assertGreater(self.res.type_totals["pdfs"][0], 0)

    def test_type_totals_exclude_libraries(self):
        # Only report.pdf (once) is a personal PDF.
        self.assertEqual(self.res.type_totals["pdfs"][1], 1)


class MountTests(unittest.TestCase):
    def test_parse_mountinfo(self):
        sample = (
            "22 1 259:2 / / rw,relatime shared:1 - ext4 /dev/nvme0n1p2 rw\n"
            "23 22 0:21 / /proc rw - proc proc rw\n"
            "24 22 259:1 / /boot/efi rw - vfat /dev/nvme0n1p1 rw\n"
            "25 22 7:1 / /snap/core/1 ro - squashfs /dev/loop1 ro\n"
            "26 22 259:2 / /mnt/bind rw - ext4 /dev/nvme0n1p2 rw\n"
        )
        with tempfile.NamedTemporaryFile("w", delete=False) as fh:
            fh.write(sample)
        try:
            real, skip = read_mounts(fh.name)
        finally:
            os.unlink(fh.name)
        self.assertEqual([m.path for m in real], ["/", "/boot/efi"])
        self.assertEqual(skip, {"/proc", "/snap/core/1", "/mnt/bind"})


if __name__ == "__main__":
    unittest.main()
