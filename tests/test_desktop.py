import os
import subprocess
import tempfile
import unittest
from unittest import mock

from disk_cleaner import desktop
from disk_cleaner.api import App
from disk_cleaner.classify import Classifier
from disk_cleaner.scanner import Scanner
from disk_cleaner.store import save_scan
from tests.helpers import build_fake_home, write


def fake_dconf(values):
    def run(args, **kw):
        return subprocess.CompletedProcess(args, 0, values.get(args[2], "") + "\n", "")
    return run


class DesktopInUseTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = mock.patch.dict(os.environ, {
            "XDG_DATA_HOME": os.path.join(self.tmp.name, "data"), "DISK_CLEANER_TRASH_DIRS": "",
            "XDG_STATE_HOME": os.path.join(self.tmp.name, "state"),
            "DISK_CLEANER_DATA": os.path.join(self.tmp.name, "app")})
        self.env.start()
        self.home = os.path.join(self.tmp.name, "home", "tester")
        build_fake_home(self.home)
        self.wallpaper = write(os.path.join(self.home, ".config", "background"), 50_000, b"c")
        write(os.path.join(self.home, "Pictures", "same-as-wallpaper.jpg"), 50_000, b"c")

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def test_reads_wallpaper_and_lock_screen(self):
        files = desktop.in_use(run=fake_dconf({
            "/org/gnome/desktop/background/picture-uri": f"'file://{self.wallpaper}'",
            "/org/gnome/desktop/screensaver/picture-uri": "'file:///usr/share/backgrounds/My%20Pic.png'"}))
        self.assertEqual(files[os.path.realpath(self.wallpaper)], "your wallpaper")
        self.assertIn("/usr/share/backgrounds/My Pic.png", files)
        self.assertEqual(desktop.used_by(os.path.join(self.home, ".config"), files), "your wallpaper")
        self.assertEqual(desktop.used_by(os.path.join(self.home, "Pictures"), files), "")

    def test_loose_config_files_are_app_settings_not_your_files(self):
        res = Scanner([self.home], Classifier([self.home]), classify_ancestors=False).run()
        db = os.path.join(self.tmp.name, "scan.db")
        save_scan(res, db)
        app = App(db)
        try:
            rows = app.store.query("SELECT f.owner FROM files f JOIN dirs d ON d.id=f.dir_id "
                                   "WHERE d.path=? AND f.name='background'", (os.path.join(self.home, ".config"),))
            self.assertFalse([r for r in rows if r["owner"] == "user"])  # not listed among your files
            pic = app.store.query("SELECT f.owner FROM files f JOIN dirs d ON d.id=f.dir_id WHERE f.name='same-as-wallpaper.jpg'")
            self.assertEqual(pic[0]["owner"], "user")
            # The overview doesn't list ~/.config itself as one big item
            self.assertFalse([i for i in app.summary({}, {})["top_items"] if i["label"] in ("~/.config", "~/.local")])
            # Deleting the wallpaper (or a folder holding it) is refused
            with mock.patch.object(desktop, "in_use", return_value={os.path.realpath(self.wallpaper): "your wallpaper"}):
                r = app.delete({}, {"paths": [self.wallpaper], "mode": "permanent", "confirm": "DELETE"})
            self.assertFalse(r["results"][0]["ok"])
            self.assertIn("your wallpaper", r["results"][0]["error"])
            self.assertTrue(os.path.exists(self.wallpaper))
        finally:
            app.store.con.close()


if __name__ == "__main__":
    unittest.main()
