"""Disk Cleaner administrator helper (runs as root for one app session).

Started once with ``pkexec /usr/bin/python3 -I privhelper.py`` so the password
is asked once per session. It reads one JSON request per line on stdin and
writes one JSON reply per line on stdout. It exits when stdin closes, i.e.
when the app quits (or the user presses "Lock").

It deliberately does NOT run arbitrary commands: it only knows a few
operations and re-validates every argument itself, so a bug or a compromised
request in the app cannot make it touch system files. Standard library only,
no imports from the app package.
"""

import json
import os
import re
import subprocess
import sys

DEB_RE = re.compile(r"^[a-z0-9][a-z0-9+.\-]*(:[a-z0-9]+)?$")
SNAP_RE = re.compile(r"^[a-z0-9][a-z0-9\-]*$")
REV_RE = re.compile(r"^x?\d+$")
FLATPAK_REF_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.\-]*(//[A-Za-z0-9_.\-]+)?$")
OPT_DIR_RE = re.compile(r"^/opt/[^/\0]+$")
LAUNCHER_DIRS = ("/usr/share/applications", "/usr/local/share/applications")
PROTECTED_DEBS = {
    "apt", "dpkg", "systemd", "sudo", "pkexec", "polkitd", "policykit-1", "snapd", "network-manager",
    "gnome-shell", "gdm3", "mutter", "gnome-session", "gnome-settings-daemon", "gnome-control-center",
    "nautilus", "ptyxis", "gnome-terminal", "xwayland", "xorg", "ubuntu-session", "plymouth", "grub-common",
    "login", "bash", "coreutils", "python3", "libc6",
}
PROTECTED_DEB_PREFIXES = ("linux-image", "linux-modules", "ubuntu-desktop", "libc6")
PROTECTED_SNAP_RE = re.compile(r"^(core\d*|bare|snapd|snapd-desktop-integration|gtk-common-themes|gnome-.*|"
                               r"kf\d-.*|mesa-.*|desktop-security-center|firmware-updater|prompting-client)$")
MAX_APT_REMOVALS = 30
ENV = {"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LANG": "C", "LC_ALL": "C", "DEBIAN_FRONTEND": "noninteractive"}
DRY_RUN = "--dry-run" in sys.argv  # tests only: print commands instead of running them


class Refused(Exception):
    pass


def run(cmd, timeout=1800):
    if DRY_RUN:
        return 0, " ".join(cmd), ""
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=ENV, stdin=subprocess.DEVNULL)
        return res.returncode, res.stdout, res.stderr
    except FileNotFoundError:
        return 127, "", f"{cmd[0]} is not installed"
    except subprocess.TimeoutExpired:
        return 124, "", "timed out"


def apt_removals(args):
    """Packages an apt-get remove/purge/autoremove would remove (simulation)."""
    if DRY_RUN and "DISK_CLEANER_FAKE_APT_SIM" in os.environ:
        stdout = os.environ["DISK_CLEANER_FAKE_APT_SIM"]
    else:
        res = subprocess.run(["apt-get", "-s", *args], capture_output=True, text=True, timeout=300, env=ENV,
                             stdin=subprocess.DEVNULL)
        if res.returncode != 0:
            raise Refused((res.stderr or res.stdout).strip()[-300:] or "apt simulation failed")
        stdout = res.stdout
    out = []
    for line in stdout.splitlines():
        parts = line.split()
        if len(parts) > 1 and parts[0] in ("Remv", "Purg") and parts[1] not in out:
            out.append(parts[1])
    return out


def check_apt_removals(pkgs):
    bad = [p for p in pkgs if p.split(":")[0] in PROTECTED_DEBS or p.startswith(PROTECTED_DEB_PREFIXES)]
    if bad:
        raise Refused("would remove system packages: " + ", ".join(bad[:5]))
    if len(pkgs) > MAX_APT_REMOVALS:
        raise Refused(f"would remove {len(pkgs)} packages")


def no_symlinks(path):
    return os.path.realpath(path) == path


def op_apt_remove(req):
    pkg = str(req.get("pkg", ""))
    if not DEB_RE.match(pkg):
        raise Refused("bad package name")
    verb = "purge" if req.get("purge") else "remove"
    pkgs = apt_removals([verb, pkg])
    if not pkgs:
        raise Refused(f"nothing to remove for {pkg}")
    check_apt_removals(pkgs)
    return ["apt-get", verb, "-y", pkg]


def op_apt_autoremove(req):
    pkgs = apt_removals(["autoremove"])
    if not pkgs:
        raise Refused("no unused packages")
    check_apt_removals(pkgs)
    return ["apt-get", "autoremove", "-y"]


def op_apt_clean(req):
    return ["apt-get", "clean"]


def op_snap_remove(req):
    name = str(req.get("name", ""))
    if not SNAP_RE.match(name):
        raise Refused("bad snap name")
    rev = req.get("revision")
    if rev is not None:
        rev = str(rev)
        if not REV_RE.match(rev):
            raise Refused("bad revision")
        return ["snap", "remove", name, f"--revision={rev}"]  # old revisions of any snap are fine
    if PROTECTED_SNAP_RE.match(name):
        raise Refused(f"{name} is a core system snap")
    return ["snap", "remove", name] + (["--purge"] if req.get("purge") else [])


def op_flatpak_uninstall(req):
    ref = str(req.get("ref", ""))
    if not FLATPAK_REF_RE.match(ref):
        raise Refused("bad Flatpak ref")
    return ["flatpak", "uninstall", "-y", "--noninteractive", "--system", ref] + \
        (["--delete-data"] if req.get("delete_data") else [])


def op_rm_opt_dir(req):
    path = str(req.get("path", ""))
    if not OPT_DIR_RE.match(path) or path in ("/opt/.", "/opt/..") or not no_symlinks(path):
        raise Refused("only a folder directly inside /opt can be removed")
    if not os.path.isdir(path):
        raise Refused("no such folder")
    return ["rm", "-rf", "--", path]


def op_rm_launcher(req):
    path = str(req.get("path", ""))
    if os.path.dirname(path) not in LAUNCHER_DIRS or not path.endswith(".desktop") or "\0" in path \
            or os.path.basename(path).startswith("."):
        raise Refused("only an app launcher in /usr/share/applications can be removed")
    if not os.path.lexists(path):
        raise Refused("no such launcher")
    return ["rm", "-f", "--", path]


OLLAMA_BIN = ("/usr/local/bin/ollama", "/usr/bin/ollama")
OLLAMA_LIB = ("/usr/local/lib/ollama", "/usr/lib/ollama")
OLLAMA_HOME = "/usr/share/ollama"
OLLAMA_SERVICE = "/etc/systemd/system/ollama.service"


def not_from_package(path):
    """True if no apt package owns the path (only then may we delete it)."""
    if DRY_RUN:
        return True
    res = subprocess.run(["dpkg-query", "-S", path], capture_output=True, text=True, env=ENV, stdin=subprocess.DEVNULL)
    return res.returncode != 0


def op_ollama_uninstall(req):
    """Ollama installed by its install script: fixed locations only (see ollama.com docs on uninstalling)."""
    binaries = [b for b in OLLAMA_BIN if os.path.isfile(b) and not os.path.islink(b) and not_from_package(b)]
    if not binaries:
        raise Refused("no script-installed Ollama found")
    steps = [["systemctl", "stop", "ollama"], ["systemctl", "disable", "ollama"]]
    if os.path.isfile(OLLAMA_SERVICE):
        steps.append(["rm", "-f", "--", OLLAMA_SERVICE])
    steps.append(["systemctl", "daemon-reload"])
    steps += [["rm", "-f", "--", b] for b in binaries]
    steps += [["rm", "-rf", "--", d] for d in OLLAMA_LIB
              if os.path.isdir(d) and not os.path.islink(d) and not_from_package(d)]
    if req.get("remove_models"):
        if os.path.isdir(OLLAMA_HOME) and not os.path.islink(OLLAMA_HOME):
            steps.append(["rm", "-rf", "--", OLLAMA_HOME])
        steps += [["userdel", "ollama"], ["groupdel", "ollama"]]
    return steps


OPS = {
    "apt_remove": op_apt_remove, "apt_autoremove": op_apt_autoremove, "apt_clean": op_apt_clean,
    "snap_remove": op_snap_remove, "flatpak_uninstall": op_flatpak_uninstall,
    "rm_opt_dir": op_rm_opt_dir, "rm_launcher": op_rm_launcher, "ollama_uninstall": op_ollama_uninstall,
}
# Steps of multi-step operations that may fail without failing the whole operation
# (e.g. the service is already stopped, or the user/group no longer exists).
SOFT_FAIL = {("systemctl", "stop"), ("systemctl", "disable"), ("userdel",), ("groupdel",)}


def handle(req):
    fn = OPS.get(req.get("op"))
    if fn is None:
        return {"ok": False, "error": "unknown operation"}
    try:
        cmd = fn(req)
    except Refused as exc:
        return {"ok": False, "error": f"Refused: {exc}"}
    if cmd and isinstance(cmd[0], list):  # several steps
        outs = []
        for step in cmd:
            rc, out, err = run(step)
            outs.append(out)
            soft = tuple(step[:2]) in SOFT_FAIL or tuple(step[:1]) in SOFT_FAIL
            if rc != 0 and not soft:
                return {"ok": False, "rc": rc, "cmd": cmd, "out": "\n".join(outs)[-4000:],
                        "error": f"{' '.join(step)}: {(err or out).strip()[-400:]}"}
        return {"ok": True, "rc": 0, "cmd": cmd, "out": "\n".join(outs)[-4000:], "error": ""}
    rc, out, err = run(cmd)
    return {"ok": rc == 0, "rc": rc, "cmd": cmd, "out": out[-4000:], "error": "" if rc == 0 else (err or out).strip()[-500:]}


def main():
    if os.geteuid() != 0 and not DRY_RUN:
        print(json.dumps({"ready": False, "error": "helper must run as root"}), flush=True)
        return 1
    os.umask(0o022)
    print(json.dumps({"ready": True, "pid": os.getpid()}), flush=True)
    for line in sys.stdin:  # ends when the app closes the pipe
        try:
            req = json.loads(line)
            if not isinstance(req, dict):
                raise ValueError
        except ValueError:
            print(json.dumps({"ok": False, "error": "bad request"}), flush=True)
            continue
        reply = handle(req)
        reply["seq"] = req.get("seq")
        print(json.dumps(reply), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
