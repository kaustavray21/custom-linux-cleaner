"""Installed applications and packages.

* Applications = launchable apps (.desktop entries) from apt, snap, Flatpak,
  manual installs (/opt, ~/...) and browser web apps, with their size, icon,
  caches, settings/data folders and when they were last opened (GNOME Shell's
  usage record).
* Packages = everything apt/snap/Flatpak has installed, apps or not.
* System clean-up = APT download cache, unused dependency packages, old snap
  revisions.

Removing software needs administrator rights for apt, snap and /opt; that goes
through ``pkexec`` (the normal password dialog), with all commands of one action
in a single prompt. Every name and path is validated before it reaches a command.
"""

from __future__ import annotations

import glob
import os
import re
import shlex
import shutil
import subprocess
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field

from . import trash
from .store import Store

HOME = os.path.expanduser("~")

# -- validation -----------------------------------------------------------------
DEB_RE = re.compile(r"^[a-z0-9][a-z0-9+.\-]*(:[a-z0-9]+)?$")
SNAP_RE = re.compile(r"^[a-z0-9][a-z0-9\-]*$")
FLATPAK_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.\-]*$")
REV_RE = re.compile(r"^x?\d+$")

PROTECTED_DEBS = {
    "apt", "dpkg", "systemd", "sudo", "pkexec", "polkitd", "policykit-1", "snapd", "network-manager",
    "gnome-shell", "gdm3", "mutter", "gnome-session", "gnome-settings-daemon", "gnome-control-center",
    "nautilus", "ptyxis", "gnome-terminal", "xwayland", "xorg", "ubuntu-session", "ubuntu-desktop",
    "ubuntu-desktop-minimal", "plymouth", "grub-common", "login", "bash", "coreutils", "python3",
}
PROTECTED_SNAP_RE = re.compile(r"^(core\d*|bare|snapd|snapd-desktop-integration|gtk-common-themes|gnome-.*|"
                               r"kf\d-.*|mesa-.*|desktop-security-center|firmware-updater|prompting-client)$")
GENERIC_TOKENS = {"app", "apps", "bin", "share", "desktop", "launcher", "snap", "flatpak", "google", "org", "com",
                  "gnome", "kde", "the", "and", "for", "linux", "settings", "config", "cache", "data", "local",
                  "default", "profile", "stable", "browser", "editor", "viewer", "player", "manager", "tool", "tools"}
# Where well-known apps keep data under a different name (globs relative to ~).
ALIASES = {
    "firefox": [".mozilla/firefox", ".cache/mozilla/firefox"],
    "thunderbird": [".thunderbird", ".cache/thunderbird"],
    "brave": [".config/BraveSoftware", ".cache/BraveSoftware"],
    "brave-browser": [".config/BraveSoftware", ".cache/BraveSoftware"],
    "code": [".vscode", ".config/Code"],
    "google-chrome-stable": [".config/google-chrome", ".cache/google-chrome"],
    "chromium": [".config/chromium", ".cache/chromium"],
    "intellij-idea": [".config/JetBrains/IntelliJIdea*", ".cache/JetBrains/IntelliJIdea*",
                      ".local/share/JetBrains/IntelliJIdea*"],
    "webstorm": [".config/JetBrains/WebStorm*", ".cache/JetBrains/WebStorm*", ".local/share/JetBrains/WebStorm*"],
    "pycharm": [".config/JetBrains/PyCharm*", ".cache/JetBrains/PyCharm*", ".local/share/JetBrains/PyCharm*"],
    "rstudio": [".config/rstudio", ".local/share/rstudio", ".cache/rstudio"],
    "postman": [".config/Postman", ".cache/postman"],
}
ICON_SIZES = ("scalable", "256x256", "128x128", "512x512", "96x96", "64x64", "48x48", "32x32")
ICON_THEMES = ("hicolor", "Yaru", "Adwaita", "breeze", "Papirus")
ICON_EXTS = (".svg", ".png")


# Software installed by an upstream install script (not apt/snap/Flatpak). Paths are fixed;
# privhelper.py has its own copy and only removes these.
OLLAMA_BIN = ("/usr/local/bin/ollama", "/usr/bin/ollama")
OLLAMA_LIB = ("/usr/local/lib/ollama", "/usr/lib/ollama")
OLLAMA_HOME = "/usr/share/ollama"
OLLAMA_SERVICE = "/etc/systemd/system/ollama.service"


@dataclass
class Env:
    """Filesystem locations (overridable in tests)."""
    home: str = HOME
    desktop_dirs: list = field(default_factory=lambda: [
        ("/usr/share/applications", "system"), ("/usr/local/share/applications", "local"),
        ("/var/lib/snapd/desktop/applications", "snap"),
        ("/var/lib/flatpak/exports/share/applications", "flatpak"),
        (os.path.join(HOME, ".local/share/flatpak/exports/share/applications"), "flatpak"),
        (os.path.join(HOME, ".local/share/applications"), "user"),
    ])
    snaps_dir: str = "/var/lib/snapd/snaps"
    apt_cache: str = "/var/cache/apt"
    gnome_state: str = os.path.join(HOME, ".local/share/gnome-shell/application_state")
    icon_dirs: list = field(default_factory=lambda: [
        os.path.join(HOME, ".local/share/icons"), os.path.join(HOME, ".local/share/flatpak/exports/share/icons"),
        "/var/lib/flatpak/exports/share/icons", "/usr/local/share/icons", "/usr/share/icons"])
    pixmaps: str = "/usr/share/pixmaps"
    proc: str = "/proc"
    ollama_bin: tuple = OLLAMA_BIN
    ollama_lib: tuple = OLLAMA_LIB
    ollama_service: str = OLLAMA_SERVICE


def default_run(args: list[str], timeout: float = 120) -> tuple[int, str, str]:
    env = dict(os.environ, LANG="C", LC_ALL="C")
    try:
        res = subprocess.run(args, capture_output=True, text=True, timeout=timeout, env=env)
        return res.returncode, res.stdout, res.stderr
    except FileNotFoundError:
        return 127, "", f"{args[0]} not installed"
    except subprocess.TimeoutExpired:
        return 124, "", "timed out"


# -- small parsers (pure functions, unit-tested) ----------------------------------
def parse_desktop(path: str) -> dict:
    out: dict[str, str] = {}
    section = ""
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                line = line.strip()
                if line.startswith("["):
                    section = line
                    continue
                if section != "[Desktop Entry]" or "=" not in line or line.startswith("#"):
                    continue
                k, _, v = line.partition("=")
                out.setdefault(k.strip(), v.strip())
    except OSError:
        pass
    return out


def parse_human_size(text: str) -> int:
    m = re.match(r"([\d.,]+)\s*([kKMGT]?)B?", text.replace("\xa0", " ").strip())
    if not m:
        return 0
    n = float(m.group(1).replace(",", ""))
    return int(n * {"": 1, "k": 1e3, "K": 1e3, "M": 1e6, "G": 1e9, "T": 1e12}[m.group(2)])


def parse_snap_list(text: str) -> list[dict]:
    out = []
    for line in text.splitlines()[1:]:
        parts = line.split()
        if len(parts) < 6:
            continue
        name, version, rev, tracking, publisher, notes = parts[:6]
        out.append({"name": name, "version": version, "rev": rev, "notes": [] if notes == "-" else notes.split(","),
                    "publisher": publisher.rstrip("*✓")})
    return out


def parse_apt_sim(text: str) -> list[str]:
    """Package names an ``apt-get -s remove/autoremove`` would remove."""
    out = []
    for line in text.splitlines():
        parts = line.split()
        if len(parts) > 1 and parts[0] in ("Remv", "Purg") and parts[1] not in out:
            out.append(parts[1])
    return out


def parse_dpkg_owners(text: str) -> dict[str, str]:
    """``dpkg-query -S`` output -> {path: package}."""
    out = {}
    for line in text.splitlines():
        if line.startswith("diversion") or ": " not in line:
            continue
        pkgs, _, path = line.partition(": ")
        out[path.strip()] = pkgs.split(",")[0].strip()
    return out


def parse_gnome_usage(path: str) -> dict[str, dict]:
    """GNOME Shell's record of app usage: {desktop id: {score, last_seen}}."""
    try:
        root = ET.parse(path).getroot()
    except (OSError, ET.ParseError):
        return {}
    out = {}
    for el in root.iter("application"):
        did = el.get("id", "")
        try:
            score, seen = float(el.get("score", 0)), int(el.get("last-seen", 0))
        except ValueError:
            continue
        prev = out.get(did)
        if prev is None or seen > prev["last_seen"]:
            out[did] = {"score": score, "last_seen": seen}
    return out


def exec_command(exec_line: str) -> str:
    """The program an Exec= line runs (absolute path when found)."""
    try:
        parts = shlex.split(exec_line)
    except ValueError:
        parts = exec_line.split()
    parts = [p for p in parts if not p.startswith("%")]
    while parts and (parts[0] == "env" or ("=" in parts[0] and not parts[0].startswith("/"))):
        parts = parts[1:]
    if not parts:
        return ""
    cmd = parts[0]
    if not cmd.startswith("/"):
        cmd = shutil.which(cmd) or cmd
    return cmd


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9.+\-]+", "-", text.lower()).strip("-")


class Apps:
    """Collects applications and packages (cheap enough to run on demand, ~1 s)."""

    def __init__(self, store: Store | None = None, env: Env | None = None, run=default_run):
        self.store = store
        self.env = env or Env()
        self.run = run
        self._icon_cache: dict[str, str | None] = {}

    # -- package managers ------------------------------------------------------------
    def debs(self) -> dict[str, dict]:
        rc, out, _ = self.run(["dpkg-query", "-W", "-f",
                               "${db:Status-Abbrev}\t${binary:Package}\t${Version}\t${Installed-Size}\t"
                               "${Essential}\t${Priority}\t${binary:Summary}\n"])
        if rc != 0:
            return {}
        _, auto_out, _ = self.run(["apt-mark", "showauto"])
        auto = set(auto_out.split())
        pkgs = {}
        for line in out.splitlines():
            parts = line.split("\t")
            if len(parts) < 7 or not parts[0].startswith("ii"):
                continue
            name = parts[1]
            base = name.split(":")[0]
            pkgs[name] = {
                "id": f"deb:{name}", "source": "apt", "name": name, "version": parts[2],
                "size": int(parts[3] or 0) * 1024, "essential": parts[4] == "yes", "priority": parts[5],
                "summary": parts[6], "auto": name in auto or base in auto,
            }
            pkgs[name]["blocked"] = self.deb_blocked(pkgs[name])
        return pkgs

    @staticmethod
    def deb_blocked(p: dict) -> str:
        base = p["name"].split(":")[0]
        if p["essential"] or p["priority"] in ("required", "important"):
            return "Essential system package"
        if base in PROTECTED_DEBS or base.startswith(("linux-image", "linux-modules", "libc6", "ubuntu-desktop")):
            return "Part of the operating system / desktop"
        return ""

    def snaps(self) -> dict[str, dict]:
        rc, out, _ = self.run(["snap", "list", "--all"])
        if rc != 0:
            return {}
        snaps: dict[str, dict] = {}
        for s in parse_snap_list(out):
            size = self._file_size(os.path.join(self.env.snaps_dir, f"{s['name']}_{s['rev']}.snap"))
            entry = snaps.setdefault(s["name"], {"id": f"snap:{s['name']}", "source": "snap", "name": s["name"],
                                                 "version": "", "rev": "", "size": 0, "old": [], "notes": [],
                                                 "publisher": s["publisher"]})
            if "disabled" in s["notes"]:
                entry["old"].append({"rev": s["rev"], "version": s["version"], "size": size})
            else:
                entry.update(version=s["version"], rev=s["rev"], size=size,
                             notes=[n for n in s["notes"] if n != "disabled"])
        for e in snaps.values():
            kind = "base" if {"base", "core", "snapd"} & set(e["notes"]) else "app"
            e["kind"] = kind
            e["blocked"] = ("Core system snap" if kind != "app" or PROTECTED_SNAP_RE.match(e["name"]) else "")
        return snaps

    def flatpaks(self) -> dict[str, dict]:
        out: dict[str, dict] = {}
        for kind in ("app", "runtime"):
            rc, text, _ = self.run(["flatpak", "list", f"--{kind}",
                                    "--columns=application,name,version,branch,installation,size"])
            if rc != 0:
                continue
            for line in text.splitlines():
                parts = line.split("\t")
                if len(parts) < 6 or not FLATPAK_RE.match(parts[0]):
                    continue
                inst = parts[4] if parts[4] in ("user", "system") else ""
                fid = f"flatpak:{inst}:{parts[0]}:{parts[3]}" if kind == "runtime" else f"flatpak:{inst}:{parts[0]}"
                out[fid] = {"id": fid, "source": "flatpak", "appid": parts[0], "name": parts[1] or parts[0],
                            "version": parts[2], "branch": parts[3], "installation": inst,
                            "size": parse_human_size(parts[5]), "kind": kind,
                            "blocked": "" if inst else "Unknown Flatpak installation"}
        return out

    @staticmethod
    def _file_size(path: str) -> int:
        try:
            return os.stat(path).st_size
        except OSError:
            return 0

    # -- applications --------------------------------------------------------------------
    def desktop_entries(self) -> list[dict]:
        seen: set[str] = set()
        entries = []
        # User entries override system ones with the same id, so read them first.
        for d, origin in reversed(self.env.desktop_dirs):
            try:
                names = sorted(os.listdir(d))
            except OSError:
                continue
            for name in names:
                if not name.endswith(".desktop") or name in seen:
                    continue
                seen.add(name)
                path = os.path.join(d, name)
                e = parse_desktop(path)
                if e.get("Type", "Application") != "Application" or e.get("NoDisplay") == "true" \
                        or e.get("Hidden") == "true" or not e.get("Name"):
                    continue
                entries.append({"file": path, "desktop_id": name, "origin": origin, **{k: e.get(k, "") for k in (
                    "Name", "Comment", "GenericName", "Exec", "Icon", "StartupWMClass", "X-Flatpak",
                    "X-SnapInstanceName")}})
        return entries

    def applications(self, debs: dict | None = None, snaps: dict | None = None,
                     flatpaks: dict | None = None) -> list[dict]:
        debs = self.debs() if debs is None else debs
        snaps = self.snaps() if snaps is None else snaps
        flatpaks = self.flatpaks() if flatpaks is None else flatpaks
        entries = self.desktop_entries()
        system_files = [e["file"] for e in entries if e["origin"] in ("system", "local") or
                        os.path.realpath(e["file"]).startswith("/usr/")]
        owners: dict[str, str] = {}
        if system_files:
            _, out, _ = self.run(["dpkg-query", "-S", *system_files])
            owners = parse_dpkg_owners(out)
        usage = parse_gnome_usage(self.env.gnome_state)
        apps: dict[str, dict] = {}
        for e in entries:
            app = self._classify(e, owners, debs, snaps, flatpaks)
            if app is None:
                continue
            existing = apps.get(app["id"])
            if existing:
                existing["desktop_files"].append(e["file"])
                existing["desktop_ids"].append(e["desktop_id"])
                existing["icon_path"] = existing["icon_path"] or self.icon_path(e["Icon"])
                continue
            app["desktop_files"] = [e["file"]]
            app["desktop_ids"] = [e["desktop_id"]]
            app["icon_path"] = self.icon_path(e["Icon"])
            apps[app["id"]] = app
        for app in self.script_apps():
            apps.setdefault(app["id"], app)
        exes, flatpak_running = self._running()
        claims: dict[str, int] = {}
        for app in apps.values():
            u = [usage[d] for d in app["desktop_ids"] if d in usage]
            seen = max((x["last_seen"] for x in u), default=None)
            app["last_opened"] = seen or None
            app["usage_score"] = round(sum(x["score"] for x in u), 1) if u else None
            app["tracked"] = bool(u)
            app["running"] = self._is_running(app, exes, flatpak_running)
            self._attach_data(app)
            for p in app["data_paths"]:
                claims[p] = claims.get(p, 0) + 1
        for app in apps.values():
            self._finish_data(app, claims)
        return sorted(apps.values(), key=lambda a: a["name"].lower())

    def _classify(self, e: dict, owners: dict, debs: dict, snaps: dict, flatpaks: dict) -> dict | None:
        base = {"name": e["Name"], "comment": e["Comment"] or e["GenericName"], "exec": e["Exec"],
                "wmclass": e["StartupWMClass"], "install_dir": "", "size": 0, "version": "", "blocked": ""}
        if e["desktop_id"] == "disk-cleaner.desktop":
            return {**base, "id": "self:disk-cleaner", "source": "manual", "package": "disk-cleaner",
                    "blocked": "This app"}
        snap_name = e["X-SnapInstanceName"] or (e["desktop_id"].split("_")[0] if e["origin"] == "snap" else "")
        if snap_name and snap_name in snaps:
            s = snaps[snap_name]
            return {**base, "id": s["id"], "source": "snap", "package": snap_name, "version": s["version"],
                    "size": s["size"], "blocked": s["blocked"], "old_revisions": s["old"]}
        if e["X-Flatpak"]:
            f = next((f for f in flatpaks.values() if f["appid"] == e["X-Flatpak"] and f["kind"] == "app"), None)
            if f:
                return {**base, "id": f["id"], "source": "flatpak", "package": f["appid"], "version": f["version"],
                        "size": f["size"], "installation": f["installation"], "blocked": f["blocked"]}
        if "--app-id=" in e["Exec"] or "--app=" in e["Exec"]:
            return {**base, "id": f"webapp:{e['file']}", "source": "webapp", "package": e["desktop_id"],
                    "comment": base["comment"] or "Web app"}
        pkg = owners.get(e["file"])
        if pkg and pkg in debs:
            d = debs[pkg]
            return {**base, "id": d["id"], "source": "apt", "package": pkg, "version": d["version"],
                    "size": d["size"], "blocked": d["blocked"], "auto": d["auto"]}
        # Installed by hand: find the folder it runs from.
        cmd = exec_command(e["Exec"])
        real = os.path.realpath(cmd) if cmd.startswith("/") else ""
        install_dir = self.install_dir_for(real)
        if not install_dir and real:
            # e.g. /usr/bin/foo owned by a package although the .desktop file isn't
            _, out, _ = self.run(["dpkg-query", "-S", real])
            pkg = next(iter(parse_dpkg_owners(out).values()), "")
            if pkg in debs:
                d = debs[pkg]
                return {**base, "id": d["id"], "source": "apt", "package": pkg, "version": d["version"],
                        "size": d["size"], "blocked": d["blocked"], "auto": d["auto"]}
        size = self._dir_size(install_dir) if install_dir else 0
        return {**base, "id": f"manual:{install_dir or e['file']}", "source": "manual",
                "package": os.path.basename(install_dir) if install_dir else e["desktop_id"],
                "install_dir": install_dir, "size": size,
                "blocked": "" if install_dir else "Can't tell where its files are; only the launcher can be removed"}

    def install_dir_for(self, real: str) -> str:
        if not real:
            return ""
        if real.startswith("/opt/"):
            parts = real.split("/")
            return "/".join(parts[:3]) if len(parts) > 3 else ""
        home = self.env.home.rstrip("/")
        if real.startswith(home + "/"):
            if real.lower().endswith(".appimage"):
                return real
            rel = real[len(home) + 1:].split("/")
            for prefix in ([".local", "share"], ["Applications"], ["apps"], ["opt"], [".local", "opt"], []):
                n = len(prefix)
                if rel[:n] == prefix and len(rel) > n + 1:
                    cand = os.path.join(home, *rel[:n + 1])
                    if rel[n] in (".local", "bin", ".cargo", ".npm", ".nvm", "snap", ".var"):
                        return ""
                    try:
                        trash.check_deletable(cand)
                    except trash.DeleteError:
                        return ""
                    return cand
        return ""

    def _dir_size(self, path: str) -> int:
        if self.store is not None and self.store.has_scan:
            d = self.store.dir_by_path(path)
            if d:
                return d["size"]
        if os.path.isfile(path):
            return trash.disk_usage(path)
        return 0

    # -- running apps -------------------------------------------------------------------
    def _running(self) -> tuple[set[str], set[str]]:
        exes = set()
        try:
            pids = [p for p in os.listdir(self.env.proc) if p.isdigit()]
        except OSError:
            pids = []
        for pid in pids:
            try:
                exes.add(os.readlink(os.path.join(self.env.proc, pid, "exe")))
            except OSError:
                continue
        flat = set()
        rc, out, _ = self.run(["flatpak", "ps", "--columns=application"])
        if rc == 0:
            flat = {line.strip() for line in out.splitlines() if line.strip()}
        return exes, flat

    def script_apps(self) -> list[dict]:
        """Software installed by an install script, e.g. Ollama's curl | sh installer."""
        out = []
        binary = next((b for b in self.env.ollama_bin if os.path.isfile(b) and not os.path.islink(b)), None)
        if binary:
            _, owner, _ = self.run(["dpkg-query", "-S", binary])
            if not parse_dpkg_owners(owner):
                lib = next((d for d in self.env.ollama_lib if os.path.isdir(d) and not os.path.islink(d)), "")
                size = self._file_size(binary) + (self._dir_size(lib) if lib else 0)
                rc, active, _ = self.run(["systemctl", "is-active", "ollama"])
                models_size = 0
                rc2, listing, _ = self.run(["ollama", "list"])
                if rc2 == 0:
                    for line in listing.splitlines()[1:]:
                        parts = line.split()
                        if len(parts) >= 4 and re.match(r"^[\d.]+$", parts[2]):
                            models_size += parse_human_size(parts[2] + " " + parts[3])
                out.append({
                    "id": "script:ollama", "name": "Ollama", "source": "script", "package": "ollama",
                    "comment": "Runs AI models locally (background service, installed with Ollama's install script)",
                    "exec": binary, "wmclass": "", "install_dir": lib, "size": size, "version": "", "blocked": "",
                    "service": True, "service_active": active.strip() == "active",
                    "models_size": models_size, "has_service_file": os.path.exists(self.env.ollama_service),
                    "desktop_files": [], "desktop_ids": [], "icon_path": None,
                })
        return out

    def _is_running(self, app: dict, exes: set[str], flat: set[str]) -> bool:
        if app.get("service"):
            return app.get("service_active", False)
        if app["source"] == "snap":
            return any(e.startswith(f"/snap/{app['package']}/") for e in exes)
        if app["source"] == "flatpak":
            return app["package"] in flat
        if app["source"] == "manual" and app["install_dir"]:
            d = app["install_dir"].rstrip("/")
            return any(e == d or e.startswith(d + "/") for e in exes)
        cmd = exec_command(app["exec"])
        return bool(cmd) and os.path.realpath(cmd) in exes

    # -- caches and data -------------------------------------------------------------------
    def tokens(self, app: dict) -> set[str]:
        raw = {app["package"].split(":")[0], app["wmclass"], app["name"], os.path.basename(exec_command(app["exec"]))}
        for did in app["desktop_ids"]:
            stem = did.removesuffix(".desktop")
            raw.add(stem)
            raw.update(stem.split("_"))
            raw.add(stem.split(".")[-1])
        if app["source"] == "flatpak":
            raw.add(app["package"].split(".")[-1])
        out = set()
        for t in raw:
            if not t:
                continue
            t = t.lower()
            for v in (t, slug(t), t.replace(" ", "")):
                if len(v) >= 3 and v not in GENERIC_TOKENS:
                    out.add(v)
        return out

    def _listing(self, d: str) -> dict[str, str]:
        if not hasattr(self, "_listings"):
            self._listings: dict[str, dict[str, str]] = {}
        if d not in self._listings:
            try:
                self._listings[d] = {n.lower(): os.path.join(d, n) for n in os.listdir(d)
                                     if os.path.isdir(os.path.join(d, n)) and not os.path.islink(os.path.join(d, n))}
            except OSError:
                self._listings[d] = {}
        return self._listings[d]

    def _attach_data(self, app: dict) -> None:
        h = self.env.home
        cache, data = set(), set()
        if app["source"] == "snap":
            root = os.path.join(h, "snap", app["package"])
            if os.path.isdir(root):
                data.add(root)
                cache.update(p for p in glob.glob(os.path.join(root, "*", ".cache")) if os.path.isdir(p))
        if app["source"] == "flatpak":
            root = os.path.join(h, ".var", "app", app["package"])
            if os.path.isdir(root):
                data.add(root)
                if os.path.isdir(os.path.join(root, "cache")):
                    cache.add(os.path.join(root, "cache"))
        tokens = self.tokens(app)
        for t in tokens:
            for pattern in ALIASES.get(t, []):
                for p in glob.glob(os.path.join(h, pattern)):
                    if os.path.isdir(p) and not os.path.islink(p):
                        (cache if "/.cache/" in p + "/" else data).add(p)
        if app["source"] != "webapp":
            for d, kind in ((os.path.join(h, ".cache"), "cache"), (os.path.join(h, ".config"), "data"),
                            (os.path.join(h, ".local", "share"), "data")):
                listing = self._listing(d)
                for t in tokens:
                    if t in listing:
                        (cache if kind == "cache" else data).add(listing[t])
            home_listing = self._listing(h)
            for t in tokens:
                if "." + t in home_listing:
                    data.add(home_listing["." + t])
        safe = []
        for p in cache | data:
            try:
                trash.check_deletable(p)
                safe.append(p)
            except trash.DeleteError:
                pass
        app["cache_paths"] = sorted(p for p in safe if p in cache)
        app["data_paths"] = sorted(p for p in safe if p in data)

    def _finish_data(self, app: dict, claims: dict[str, int]) -> None:
        def info(p):
            size, newest = None, None
            if self.store is not None and self.store.has_scan:
                d = self.store.dir_by_path(p)
                if d:
                    size, newest = d["size"], d["newest"]
            return {"path": p, "size": size, "newest": newest, "shared": claims.get(p, 0) > 1}

        app["cache"] = [info(p) for p in app.pop("cache_paths")]
        app["data"] = [info(p) for p in app.pop("data_paths")]
        cache_total = sum(c["size"] or 0 for c in app["cache"])
        inner = sum(c["size"] or 0 for c in app["cache"]
                    if any(c["path"].startswith(d["path"] + "/") for d in app["data"]))
        app["cache_size"] = cache_total
        app["data_size"] = max(0, sum(d["size"] or 0 for d in app["data"]) - inner)
        app["data_size"] += app.get("models_size", 0)
        app["last_activity"] = max((x["newest"] or 0 for x in app["cache"] + app["data"]), default=0) or None

    # -- icons ---------------------------------------------------------------------------------
    def icon_path(self, icon: str) -> str | None:
        if not icon:
            return None
        if icon in self._icon_cache:
            return self._icon_cache[icon]
        found = None
        if icon.startswith("/"):
            if icon.lower().endswith(ICON_EXTS) and os.path.isfile(icon):
                found = icon
            else:
                for ext in ICON_EXTS:
                    if os.path.isfile(icon + ext):
                        found = icon + ext
                        break
        elif "/" not in icon:
            name = icon[:-4] if icon.lower().endswith(ICON_EXTS) else icon
            for base in self.env.icon_dirs:
                for theme in ICON_THEMES:
                    for size in ICON_SIZES:
                        for ext in ICON_EXTS:
                            p = os.path.join(base, theme, size, "apps", name + ext)
                            if os.path.isfile(p):
                                found = p
                                break
                        if found:
                            break
                    if found:
                        break
                if found:
                    break
            if not found:
                for ext in ICON_EXTS:
                    p = os.path.join(self.env.pixmaps, name + ext)
                    if os.path.isfile(p):
                        found = p
                        break
        self._icon_cache[icon] = found
        return found

    # -- system clean-up ------------------------------------------------------------------------
    def system_cleanup(self, debs: dict, snaps: dict) -> dict:
        rc, out, _ = self.run(["apt-get", "-s", "autoremove"])
        auto = [p for p in parse_apt_sim(out) if p in debs] if rc == 0 else []
        old = [{"name": s["name"], **o} for s in snaps.values() for o in s["old"]]
        return {
            "apt_cache": trash.disk_usage(self.env.apt_cache) if os.path.isdir(self.env.apt_cache) else 0,
            "autoremove": [{"name": p, "size": debs[p]["size"]} for p in auto],
            "autoremove_size": sum(debs[p]["size"] for p in auto),
            "snap_old": old, "snap_old_size": sum(o["size"] for o in old),
        }

    def collect(self) -> dict:
        debs, snaps, flatpaks = self.debs(), self.snaps(), self.flatpaks()
        apps = self.applications(debs, snaps, flatpaks)
        app_by_pkg = {a["id"]: a["id"] for a in apps}
        return {
            "apps": apps,
            "packages": {
                "apt": sorted(debs.values(), key=lambda p: -p["size"]),
                "snap": sorted(snaps.values(), key=lambda p: -p["size"]),
                "flatpak": sorted(flatpaks.values(), key=lambda p: -p["size"]),
            },
            "system": self.system_cleanup(debs, snaps),
            "app_ids": app_by_pkg,
            "usage_known": os.path.exists(self.env.gnome_state),
            "collected": time.time(),
        }


def owner_hint(path: str, run=default_run) -> str:
    """Which installed software a (root-owned) path belongs to, as advice for the user."""
    real = os.path.realpath(path)

    def under(roots):
        return any(real == r or real.startswith(r + "/") for r in roots)

    if under(OLLAMA_BIN + OLLAMA_LIB + (OLLAMA_HOME, OLLAMA_SERVICE)):
        return "It belongs to Ollama. Uninstall Ollama from Applications instead."
    if under(("/snap", "/var/lib/snapd")):
        return "It belongs to a snap. Remove the snap (or its old versions) from Applications."
    m = re.match(r"^/opt/[^/]+", real)
    if m:
        return f"It is part of the app in {m.group(0)}. Uninstall that app from Applications."
    if under(("/var/cache/apt",)):
        return "Use \"Clean APT cache\" in Applications."
    rc, out, _ = run(["dpkg-query", "-S", real])
    owners = parse_dpkg_owners(out) if rc == 0 else {}
    pkg = owners.get(real) or next(iter(owners.values()), "")
    if pkg:
        return f"It belongs to the package {pkg}. Remove that package from Applications → APT packages."
    return ""


# -- plans: what an action will do, before doing it -----------------------------------------------
class PlanError(Exception):
    pass


ROOT_LAUNCHER_DIRS = ("/usr/share/applications", "/usr/local/share/applications")


def plan_uninstall(item: dict, remove_data: bool, run=default_run, apps_debs: dict | None = None,
                   home: str = HOME) -> dict:
    """item: an application or package record from ``Apps.collect``.

    ``root_ops`` are requests for the administrator helper (privhelper.py), which
    re-validates each one; ``user_cmds`` run as you; ``trash_paths`` go to Trash.
    """
    launcher_only = item["source"] == "manual" and not item.get("install_dir") and item["id"].startswith("manual:")
    if item.get("blocked") and not launcher_only:
        raise PlanError(f"{item['name']} can't be removed here: {item['blocked']}.")
    source = item["source"]
    root_ops: list[dict] = []
    user_cmds: list[list[str]] = []
    trash_paths: list[str] = []
    warnings: list[str] = []
    packages: list[str] = []
    data = [d for d in item.get("data", []) + item.get("cache", []) if not d.get("shared")]
    shared = [d["path"] for d in item.get("data", []) + item.get("cache", []) if d.get("shared")]
    package = item.get("package") or item.get("name")

    if source == "apt":
        if not DEB_RE.match(package):
            raise PlanError("Bad package name.")
        rc, out, err = run(["apt-get", "-s", "purge" if remove_data else "remove", package])
        if rc != 0:
            raise PlanError(f"apt can't remove it: {(err or out).strip()[-300:]}")
        packages = parse_apt_sim(out)
        if not packages:
            raise PlanError(f"apt reports nothing to remove for {package}.")
        debs = apps_debs or {}
        bad = [p for p in packages if p in debs and debs[p]["blocked"]]
        bad += [p for p in packages if p.split(":")[0] in PROTECTED_DEBS or p.startswith("ubuntu-desktop")]
        if bad:
            raise PlanError(f"Removing {package} would also remove system packages ({', '.join(sorted(set(bad))[:5])}). "
                            "Not allowed here.")
        if len(packages) > 30:
            raise PlanError(f"Removing {package} would remove {len(packages)} packages. Not allowed here.")
        if len(packages) > 1:
            warnings.append(f"apt will also remove {len(packages) - 1} package(s) that depend on it.")
        root_ops.append({"op": "apt_remove", "pkg": package, "purge": remove_data})
    elif source == "snap":
        if not SNAP_RE.match(package):
            raise PlanError("Bad snap name.")
        packages = [package]
        if remove_data:
            data = [d for d in data if not d["path"].startswith(os.path.join(home, "snap", package))]
        else:
            warnings.append("snap keeps a backup of this app's data for 31 days (in /var/lib/snapd/snapshots).")
        root_ops.append({"op": "snap_remove", "name": package, "purge": remove_data})
    elif source == "flatpak":
        appid, inst = item.get("package") or item.get("appid"), item.get("installation")
        if not FLATPAK_RE.match(appid or "") or inst not in ("user", "system"):
            raise PlanError("Bad Flatpak id.")
        ref = appid if item.get("kind", "app") == "app" else f"{appid}//{item['branch']}"
        if item.get("kind") == "runtime" and not re.match(r"^[A-Za-z0-9_.\-]+$", item.get("branch", "")):
            raise PlanError("Bad Flatpak branch.")
        packages = [ref]
        if remove_data:
            data = [d for d in data if not d["path"].startswith(os.path.join(home, ".var", "app", appid))]
        if inst == "system":
            root_ops.append({"op": "flatpak_uninstall", "ref": ref, "delete_data": remove_data})
        else:
            user_cmds.append(["flatpak", "uninstall", "-y", "--noninteractive", "--user", ref]
                             + (["--delete-data"] if remove_data else []))
    elif source == "manual":
        d = item.get("install_dir", "")
        if d:
            try:
                real = trash.check_protected(d)
            except trash.DeleteError as exc:
                raise PlanError(str(exc)) from None
            if real != d or os.path.islink(d):
                raise PlanError("Install folder is a link; remove it by hand.")
            if not (d.startswith("/opt/") or d.startswith(home.rstrip("/") + "/")):
                raise PlanError("Only apps in /opt or your home folder can be removed here.")
            packages = [d]
            if os.access(os.path.dirname(d), os.W_OK) and os.access(d, os.W_OK):
                trash_paths.append(d)
            elif os.path.dirname(d) == "/opt":
                root_ops.append({"op": "rm_opt_dir", "path": d})
            else:
                raise PlanError(f"{d} needs administrator rights to remove; remove it by hand.")
        else:
            warnings.append("Only the launcher is removed; its program files stay where they are.")
    elif source == "script":
        if item["id"] != "script:ollama":
            raise PlanError("Unknown kind of app.")
        packages = ["Ollama program and GPU libraries", "ollama background service"]
        if remove_data:
            packages.append("downloaded models in /usr/share/ollama and the 'ollama' system user")
        else:
            warnings.append("Downloaded models in /usr/share/ollama are kept (tick the box to delete them too).")
        root_ops.append({"op": "ollama_uninstall", "remove_models": remove_data})
        data = [d for d in data if d["path"].startswith(home.rstrip("/") + "/")]
    elif source != "webapp":
        raise PlanError("Unknown kind of app.")

    # Launchers that the package manager won't remove itself.
    if source in ("manual", "webapp"):
        for f in item.get("desktop_files", []):
            if os.access(os.path.dirname(f), os.W_OK):
                trash_paths.append(f)
            elif os.path.dirname(f) in ROOT_LAUNCHER_DIRS:
                root_ops.append({"op": "rm_launcher", "path": f})
            else:
                warnings.append(f"The launcher {f} can't be removed here.")
    if remove_data:
        trash_paths += [d["path"] for d in data]
        if shared:
            warnings.append(f"{len(shared)} data folder(s) are shared with other apps and are kept.")
    total_data = sum(d["size"] or 0 for d in data) if remove_data else 0
    return {
        "id": item["id"], "name": item["name"], "source": source, "packages": packages,
        "root_ops": root_ops, "user_cmds": user_cmds, "trash_paths": trash_paths,
        "warnings": warnings, "needs_admin": bool(root_ops), "data_bytes": total_data,
        "size": item.get("size", 0) + total_data,
        "confirm": len(packages) > 1 or bool(warnings and source == "apt"),
    }


def plan_system(action: str, system: dict, run=default_run) -> dict:
    if action == "apt_clean":
        ops = [{"op": "apt_clean"}]
        what, size = ["downloaded package files in /var/cache/apt"], system.get("apt_cache", 0)
    elif action == "autoremove":
        rc, out, _ = run(["apt-get", "-s", "autoremove"])
        pkgs = parse_apt_sim(out)
        if rc != 0 or not pkgs:
            raise PlanError("No unused packages to remove.")
        bad = [p for p in pkgs if p.split(":")[0] in PROTECTED_DEBS]
        if bad:
            raise PlanError(f"autoremove would remove system packages ({', '.join(bad[:5])}); not doing it.")
        ops = [{"op": "apt_autoremove"}]
        what, size = pkgs, system.get("autoremove_size", 0)
    elif action == "snap_old":
        old = system.get("snap_old", [])
        if not old:
            raise PlanError("No old snap versions.")
        ops = []
        for o in old:
            if not SNAP_RE.match(o["name"]) or not REV_RE.match(str(o["rev"])):
                raise PlanError("Bad snap revision.")
            ops.append({"op": "snap_remove", "name": o["name"], "revision": str(o["rev"])})
        what, size = [f"{o['name']} (revision {o['rev']})" for o in old], system.get("snap_old_size", 0)
    else:
        raise PlanError("Unknown action.")
    return {"id": f"system:{action}", "name": action, "source": "system", "packages": what, "root_ops": ops,
            "user_cmds": [], "trash_paths": [], "warnings": [], "needs_admin": True, "size": size, "confirm": False}


def execute(plan: dict, admin=None, run=default_run, log=lambda line: None) -> dict:
    """Run a plan. Root steps go to the session's administrator helper, so the
    password is only asked the first time in an app session."""
    from .admin import AdminError
    output, failed = [], []
    if plan["root_ops"]:
        if admin is None:
            return {"ok": False, "error": "No administrator session.", "output": output}
        log("Removing…" if admin.active else "Waiting for your password…")
        for i, op in enumerate(plan["root_ops"], 1):
            if len(plan["root_ops"]) > 1:
                log(f"Step {i} of {len(plan['root_ops'])}…")
            try:
                reply = admin.request(op)
            except AdminError as exc:
                return {"ok": False, "error": str(exc), "output": output}
            output.append(reply.get("out", ""))
            if not reply.get("ok"):
                failed.append(reply.get("error") or "failed")
                if plan["source"] != "system":  # an uninstall stops at the first failed step
                    return {"ok": False, "error": failed[0], "output": output}
        if failed and len(failed) == len(plan["root_ops"]):
            return {"ok": False, "error": failed[0], "output": output}
    for cmd in plan["user_cmds"]:
        log("Removing…")
        rc, out, err = run(cmd, timeout=1800)
        output.append(out + err)
        if rc != 0:
            return {"ok": False, "error": (err or out).strip()[-500:] or f"failed ({rc})", "output": output}
    moved, errors = [], list(failed)
    for p in plan["trash_paths"]:
        if not os.path.lexists(p):
            continue
        try:
            trash.move_to_trash(p)
            moved.append(p)
        except (trash.DeleteError, OSError) as exc:
            errors.append(f"{p}: {exc}")
    return {"ok": True, "moved": moved, "errors": errors, "output": output}
