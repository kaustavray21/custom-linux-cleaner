import os
import stat
import tempfile
import unittest
from unittest import mock

from disk_cleaner import trash
from tests.helpers import write


class TrashTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        self.env = mock.patch.dict(os.environ, {
            "XDG_DATA_HOME": os.path.join(self.root, "data"),
            "DISK_CLEANER_TRASH_DIRS": "",  # never touch real Trash folders
            "XDG_STATE_HOME": os.path.join(self.root, "state"),
        })
        self.env.start()
        self.trash_dir = os.path.join(self.root, "data", "Trash")
        # Safety net: tests must only ever see their own temporary Trash.
        for d in trash.all_trash_dirs():
            assert d.startswith(self.root + os.sep), f"real Trash visible in tests: {d}"

    def tearDown(self):
        self.env.stop()
        # make everything writable again so cleanup works
        for d, dirs, _ in os.walk(self.root):
            for x in dirs:
                os.chmod(os.path.join(d, x), 0o755)
        self.tmp.cleanup()

    def test_move_and_restore_file(self):
        f = write(os.path.join(self.root, "work", "video.mp4"), 5000)
        name = trash.move_to_trash(f)
        self.assertFalse(os.path.exists(f))
        self.assertTrue(os.path.exists(os.path.join(self.trash_dir, "files", name)))
        with open(os.path.join(self.trash_dir, "info", name + ".trashinfo")) as fh:
            info = fh.read()
        self.assertIn("[Trash Info]", info)
        self.assertIn("Path=" + f.replace(" ", "%20"), info)
        items = trash.list_trash()
        self.assertEqual([i.original for i in items], [f])
        self.assertGreater(items[0].size, 0)
        restored = trash.restore(items[0].id)
        self.assertEqual(restored, f)
        self.assertTrue(os.path.exists(f))
        self.assertEqual(trash.list_trash(), [])

    def test_name_collisions_and_restore_conflict(self):
        f = os.path.join(self.root, "a", "same.txt")
        write(f, 2000)
        n1 = trash.move_to_trash(f)
        write(f, 2000)
        n2 = trash.move_to_trash(f)
        self.assertNotEqual(n1, n2)
        write(f, 10)  # something new now lives at the original location
        item = trash.list_trash()[0]
        with self.assertRaises(trash.DeleteError):
            trash.restore(item.id)
        dest = trash.restore(item.id, overwrite_name=True)
        self.assertIn("(restored 1)", dest)

    def test_folder_with_spaces(self):
        d = os.path.join(self.root, "my project", "old env")
        write(os.path.join(d, "lib", "x.py"), 3000)
        trash.move_to_trash(d)
        item = trash.list_trash()[0]
        self.assertTrue(item.is_dir)
        self.assertEqual(item.original, d)
        trash.restore(item.id)
        self.assertTrue(os.path.exists(os.path.join(d, "lib", "x.py")))

    def test_delete_from_trash_and_empty(self):
        for i in range(3):
            trash.move_to_trash(write(os.path.join(self.root, f"f{i}.bin"), 4096))
        items = trash.list_trash()
        freed = trash.delete_from_trash(items[0].id)
        self.assertGreater(freed, 0)
        self.assertEqual(len(trash.list_trash()), 2)
        freed, errors = trash.empty_trash()
        self.assertEqual(errors, [])
        self.assertGreater(freed, 0)
        self.assertEqual(trash.list_trash(), [])
        self.assertEqual(os.listdir(os.path.join(self.trash_dir, "info")), [])

    def test_permanent_delete_read_only_tree(self):
        d = os.path.join(self.root, "gomod")
        write(os.path.join(d, "pkg", "a.go"), 100)
        os.chmod(os.path.join(d, "pkg", "a.go"), 0o444)
        os.chmod(os.path.join(d, "pkg"), 0o555)
        trash.delete_permanently(d)
        self.assertFalse(os.path.exists(d))

    def test_symlink_deletes_only_link(self):
        target = write(os.path.join(self.root, "real", "keep.txt"), 100)
        link = os.path.join(self.root, "link")
        os.symlink(os.path.dirname(target), link)
        trash.delete_permanently(link)
        self.assertFalse(os.path.lexists(link))
        self.assertTrue(os.path.exists(target))

    def test_protected_paths(self):
        for p in ["/", "/usr", "/etc/passwd", "/boot/vmlinuz", trash.HOME, os.path.join(trash.HOME, ".ssh", "id_rsa"),
                  "/usr/bin/python3", "/proc/1"]:
            with self.subTest(p=p), self.assertRaises(trash.DeleteError):
                trash.check_deletable(p)

    def test_trash_folder_itself_is_protected(self):
        write(os.path.join(self.root, "x.txt"), 10)
        trash.move_to_trash(os.path.join(self.root, "x.txt"))
        with self.assertRaises(trash.DeleteError):
            trash.check_deletable(self.trash_dir, [self.trash_dir])

    def test_missing_path(self):
        with self.assertRaises(trash.DeleteError):
            trash.check_deletable(os.path.join(self.root, "nope"))

    def test_bad_trash_ids_rejected(self):
        for bad in ["nope", f"{self.trash_dir}::../../etc", "/etc::passwd"]:
            with self.subTest(bad=bad), self.assertRaises(trash.DeleteError):
                trash.restore(bad)

    def test_log(self):
        trash.log_action("trash", path="/x", size=5)
        self.assertEqual(trash.read_log()[0]["path"], "/x")


if __name__ == "__main__":
    unittest.main()
