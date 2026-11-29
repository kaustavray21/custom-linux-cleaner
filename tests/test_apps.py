import os
import tempfile
import unittest
from unittest import mock

from disk_cleaner import apps
from tests.helpers import write

SNAP_LIST = """Name      Version   Rev   Tracking       Publisher   Notes
core22    2026      3129  latest/stable  canonical** base
spotify   1.2.95    99    latest/stable  spotify**   -
spotify   1.2.92    97    latest/stable  spotify**   disabled
"""
DPKG = ("ii \tgimp\t2.10\t20000\tno\toptional\tGNU Image Manipulation Program\n"
        "ii \tlibgimp2.0\t2.10\t30000\tno\toptional\tlibs\n"
        "ii \tbash\t5.2\t1800\tyes\trequired\tshell\n"
        "rc \told-thing\t1\t10\tno\toptional\tremoved\n")
GNOME_STATE = """<?xml version="1.0"?>
<application-state><context id="">
<application id="gimp.desktop" score="12.5" last-seen="1700000000"/>
<application id="spotify_spotify.desktop" score="900" last-seen="1790000000"/>
</context></application-state>"""


class FakeRun:
    def __init__(self, tmp):
        self.calls = []
        self.tmp = tmp

    def __call__(self, args, timeout=120):
        self.calls.append(args)
        cmd = " ".join(args[:3])
        if args[0] == "dpkg-query" and args[1] == "-W":
            return 0, DPKG, ""
        if args[0] == "dpkg-query" and args[1] == "-S":
            return 0, "".join(f"gimp: {p}\n" for p in args[2:] if p.endswith("gimp.desktop")), ""
        if args[:2] == ["apt-mark", "showauto"]:
            return 0, "libgimp2.0\n", ""
        if cmd.startswith("snap list"):
            return 0, SNAP_LIST, ""
        if args[0] == "flatpak":
            return 0, "", ""
        if args[:3] == ["apt-get", "-s", "autoremove"]:
            return 0, "Remv libgimp2.0 [2.10]\n", ""
        if args[:3] in (["apt-get", "-s", "remove"], ["apt-get", "-s", "purge"]):
            return 0, f"Remv {args[3]} [1]\n", ""
        if args[0] == "pkexec":
            return 0, "done", ""
        return 1, "", "unexpected"


class AppsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = self.tmp.name
        self.home = os.path.join(t, "home", "u")
        self.env_patch = mock.patch.dict(os.environ, {"XDG_STATE_HOME": os.path.join(t, "state"),
                                                      "XDG_DATA_HOME": os.path.join(t, "data"),
                                                      "DISK_CLEANER_TRASH_DIRS": ""})
        self.env_patch.start()
        sysd, snapd, userd = (os.path.join(t, d) for d in ("sys-apps", "snap-apps", "user-apps"))
        for d in (sysd, snapd, userd):
            os.makedirs(d)
        icons = os.path.join(t, "icons")
        write(os.path.join(icons, "hicolor", "48x48", "apps", "gimp.png"), 10)
        with open(os.path.join(sysd, "gimp.desktop"), "w") as fh:
            fh.write("[Desktop Entry]\nType=Application\nName=GIMP\nComment=Edit images\nExec=gimp %U\nIcon=gimp\n"
                     "[Desktop Action new]\nName=Ignored\n")
        with open(os.path.join(sysd, "helper.desktop"), "w") as fh:
            fh.write("[Desktop Entry]\nType=Application\nName=Helper\nExec=helper\nNoDisplay=true\n")
        write(os.path.join(t, "snap-icon.png"), 10)
        with open(os.path.join(snapd, "spotify_spotify.desktop"), "w") as fh:
            fh.write(f"[Desktop Entry]\nName=Spotify\nExec=/snap/bin/spotify\nIcon={t}/snap-icon.png\n"
                     "X-SnapInstanceName=spotify\n")
        self.opt = os.path.join(t, "fake-opt")
        tool = os.path.join(self.home, "Applications", "Tool", "bin", "tool")
        write(tool, 100)
        os.chmod(tool, 0o755)
        with open(os.path.join(userd, "tool.desktop"), "w") as fh:
            fh.write(f"[Desktop Entry]\nName=Tool\nExec=\"{tool}\" --x\nStartupWMClass=ToolApp\n")
        with open(os.path.join(userd, "chrome-abc-Default.desktop"), "w") as fh:
            fh.write("[Desktop Entry]\nName=Some Web App\nExec=/opt/google/chrome --app-id=abc\n")
        # Data folders
        write(os.path.join(self.home, ".config", "GIMP", "2.10", "gimprc"), 100)
        write(os.path.join(self.home, ".cache", "gimp", "thumbs"), 100)
        write(os.path.join(self.home, "snap", "spotify", "97", ".cache", "x"), 100)
        write(os.path.join(self.home, ".config", "toolapp", "s"), 100)
        state = os.path.join(t, "application_state")
        with open(state, "w") as fh:
            fh.write(GNOME_STATE)
        snaps_dir = os.path.join(t, "snaps")
        write(os.path.join(snaps_dir, "spotify_99.snap"), 5000)
        write(os.path.join(snaps_dir, "spotify_97.snap"), 4000)
        self.env = apps.Env(home=self.home, desktop_dirs=[(sysd, "system"), (snapd, "snap"), (userd, "user")],
                            snaps_dir=snaps_dir, apt_cache=os.path.join(t, "nope"), gnome_state=state,
                            icon_dirs=[icons], pixmaps=os.path.join(t, "pix"), proc=os.path.join(t, "proc"),
                            ollama_bin=(os.path.join(t, "no-ollama"),), ollama_lib=(), ollama_service=os.path.join(t, "none"))
        self.run = FakeRun(t)
        self.apps = apps.Apps(None, self.env, self.run)

    def tearDown(self):
        self.env_patch.stop()
        self.tmp.cleanup()

    def collect(self):
        r = self.apps.collect()
        return r, {a["name"]: a for a in r["apps"]}

    def test_discovers_apps_from_every_source(self):
        r, by = self.collect()
        self.assertEqual(set(by), {"GIMP", "Spotify", "Tool", "Some Web App"})  # NoDisplay skipped
        gimp, spotify, tool, web = by["GIMP"], by["Spotify"], by["Tool"], by["Some Web App"]
        self.assertEqual((gimp["source"], gimp["package"], gimp["size"]), ("apt", "gimp", 20000 * 1024))
        self.assertEqual(gimp["comment"], "Edit images")
        self.assertTrue(gimp["icon_path"].endswith("gimp.png"))
        self.assertEqual(gimp["last_opened"], 1700000000)
        self.assertEqual(spotify["source"], "snap")
        self.assertEqual(spotify["size"], 5000)
        self.assertEqual(len(spotify["old_revisions"]), 1)
        self.assertTrue(spotify["icon_path"].endswith("snap-icon.png"))
        self.assertEqual(tool["source"], "manual")
        self.assertEqual(tool["install_dir"], os.path.join(self.home, "Applications", "Tool"))
        self.assertEqual(web["source"], "webapp")
        # Data folders matched by name, WM class and snap folder
        self.assertIn(os.path.join(self.home, ".config", "GIMP"), [d["path"] for d in gimp["data"]])
        self.assertIn(os.path.join(self.home, ".cache", "gimp"), [c["path"] for c in gimp["cache"]])
        self.assertIn(os.path.join(self.home, "snap", "spotify", "97", ".cache"), [c["path"] for c in spotify["cache"]])
        self.assertIn(os.path.join(self.home, ".config", "toolapp"), [d["path"] for d in tool["data"]])
        # Packages and system clean-up
        names = [p["name"] for p in r["packages"]["apt"]]
        self.assertNotIn("old-thing", names)
        bash = next(p for p in r["packages"]["apt"] if p["name"] == "bash")
        self.assertTrue(bash["blocked"])
        self.assertEqual(r["packages"]["snap"][0]["name"], "spotify")
        core = next(p for p in r["packages"]["snap"] if p["name"] == "core22")
        self.assertTrue(core["blocked"])
        self.assertEqual(r["system"]["snap_old_size"], 4000)
        self.assertEqual(r["system"]["autoremove"][0]["name"], "libgimp2.0")

    def test_plans(self):
        r, by = self.collect()
        p = apps.plan_uninstall(by["GIMP"], remove_data=True, run=self.run)
        self.assertEqual(p["packages"], ["gimp"])
        self.assertTrue(p["needs_admin"])
        self.assertEqual(p["root_ops"], [{"op": "apt_remove", "pkg": "gimp", "purge": True}])
        self.assertIn(os.path.join(self.home, ".config", "GIMP"), p["trash_paths"])
        p = apps.plan_uninstall(by["Spotify"], remove_data=False, run=self.run)
        self.assertEqual(p["root_ops"], [{"op": "snap_remove", "name": "spotify", "purge": False}])
        self.assertTrue(any("31 days" in w for w in p["warnings"]))
        self.assertEqual(p["trash_paths"], [])
        p = apps.plan_uninstall(by["Tool"], remove_data=False, run=self.run, home=self.home)
        self.assertFalse(p["needs_admin"])
        self.assertIn(os.path.join(self.home, "Applications", "Tool"), p["trash_paths"])
        self.assertTrue(any(t.endswith("tool.desktop") for t in p["trash_paths"]))
        bash = next(x for x in r["packages"]["apt"] if x["name"] == "bash")
        with self.assertRaises(apps.PlanError):
            apps.plan_uninstall(bash, False, run=self.run)
        evil = dict(by["GIMP"], package="gimp; rm -rf /", blocked="")
        with self.assertRaises(apps.PlanError):
            apps.plan_uninstall(evil, False, run=self.run)
        p = apps.plan_system("snap_old", r["system"], run=self.run)
        self.assertEqual(p["root_ops"], [{"op": "snap_remove", "name": "spotify", "revision": "97"}])

    def test_apt_plan_refuses_system_removals(self):
        def run(args, timeout=120):
            return 0, "Remv gimp [1]\nRemv gnome-shell [1]\n", ""
        r, by = self.collect()
        with self.assertRaises(apps.PlanError):
            apps.plan_uninstall(by["GIMP"], False, run=run)

    def test_execute_sends_root_steps_to_session_and_trashes(self):
        class FakeAdmin:
            active = True
            def __init__(self):
                self.ops = []
            def request(self, op):
                self.ops.append(op)
                return {"ok": True, "out": ""}
        r, by = self.collect()
        p = apps.plan_uninstall(by["Tool"], remove_data=True, run=self.run, home=self.home)
        p["root_ops"] = [{"op": "snap_remove", "name": "a"}, {"op": "snap_remove", "name": "b"}]
        admin = FakeAdmin()
        res = apps.execute(p, admin=admin, run=self.run)
        self.assertTrue(res["ok"], res)
        self.assertEqual([o["name"] for o in admin.ops], ["a", "b"])
        self.assertFalse([c for c in self.run.calls if c[0] == "pkexec"])  # no per-action password prompt
        self.assertFalse(os.path.exists(os.path.join(self.home, "Applications", "Tool")))
        self.assertFalse(os.path.exists(os.path.join(self.home, ".config", "toolapp")))

    def test_cancelled_password(self):
        from disk_cleaner.admin import AdminError

        class NoAdmin:
            active = False
            def request(self, op):
                raise AdminError("Cancelled: the password dialog was closed.")
        p = {"source": "snap", "root_ops": [{"op": "x"}], "user_cmds": [], "trash_paths": []}
        res = apps.execute(p, admin=NoAdmin())
        self.assertFalse(res["ok"])
        self.assertIn("Cancelled", res["error"])

    def test_parsers(self):
        self.assertEqual(apps.parse_human_size("2.9\xa0MB"), 2_900_000)
        self.assertEqual(apps.parse_human_size("1.1 GB"), 1_100_000_000)
        self.assertEqual(apps.exec_command("env FOO=1 /opt/x/run %U"), "/opt/x/run")
        self.assertEqual(apps.parse_dpkg_owners("a, b: /p\ndiversion by x from: /q\n"), {"/p": "a"})
        self.assertEqual(apps.parse_apt_sim("Purg a [1]\nRemv b [2]\nPurg a [1]\nInst c\n"), ["a", "b"])

    def test_ollama_script_install_detected_and_planned(self):
        t = self.tmp.name
        binary = write(os.path.join(t, "bin", "ollama"), 1000)
        os.makedirs(os.path.join(t, "lib", "ollama"))
        write(os.path.join(self.home, ".ollama", "history"), 10)
        self.env.ollama_bin = (binary,)
        self.env.ollama_lib = (os.path.join(t, "lib", "ollama"),)
        base_run = self.run

        def run(args, timeout=120):
            if args[:2] == ["dpkg-query", "-S"] and args[2:] == [binary]:
                return 1, "", "no path found"
            if args[:2] == ["systemctl", "is-active"]:
                return 0, "active\n", ""
            if args[:2] == ["ollama", "list"]:
                return 0, "NAME ID SIZE MODIFIED\nllama3:8b abc 4.7 GB 2 days ago\nx:cloud def - 1 day ago\n", ""
            return base_run(args, timeout)
        r = apps.Apps(None, self.env, run).collect()
        o = next(a for a in r["apps"] if a["id"] == "script:ollama")
        self.assertTrue(o["running"] and o["service"])
        self.assertEqual(o["models_size"], 4_700_000_000)
        self.assertIn(os.path.join(self.home, ".ollama"), [d["path"] for d in o["data"]])
        p = apps.plan_uninstall(o, True, run=run, home=self.home)
        self.assertEqual(p["root_ops"], [{"op": "ollama_uninstall", "remove_models": True}])
        self.assertEqual(p["trash_paths"], [os.path.join(self.home, ".ollama")])

    def test_owner_hint(self):
        self.assertIn("Ollama", apps.owner_hint("/usr/share/ollama/.ollama/models"))
        self.assertIn("/opt/Thing", apps.owner_hint("/opt/Thing/lib/x.so", run=lambda a, timeout=0: (1, "", "")))
        self.assertIn("package gimp", apps.owner_hint("/usr/share/gimp", run=lambda a, timeout=0: (0, "gimp: /usr/share/gimp\n", "")))
        self.assertEqual(apps.owner_hint("/srv/data", run=lambda a, timeout=0: (1, "", "")), "")

    def test_root_owned_manual_install_uses_password_prompt(self):
        item = {"id": "manual:/opt/SomeApp", "name": "SomeApp", "source": "manual", "install_dir": "/opt/SomeApp",
                "blocked": "", "desktop_files": [], "data": [], "cache": [], "size": 0}
        with mock.patch.object(apps.os.path, "islink", return_value=False):
            p = apps.plan_uninstall(item, False, run=self.run, home=self.home)
        self.assertTrue(p["needs_admin"])
        self.assertEqual(p["root_ops"], [{"op": "rm_opt_dir", "path": "/opt/SomeApp"}])
        item["install_dir"] = "/etc"
        with self.assertRaises(apps.PlanError):
            apps.plan_uninstall(item, False, run=self.run, home=self.home)


if __name__ == "__main__":
    unittest.main()
