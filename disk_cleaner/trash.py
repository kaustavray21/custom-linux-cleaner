"""Deleting things safely.

* ``move_to_trash`` follows the freedesktop.org Trash specification, so items
  show up in (and can be restored from) the normal Files app Trash too.
* ``restore`` puts an item back where it came from using its ``.trashinfo``.
* ``delete_permanently`` / ``empty_trash`` really free the space.
* ``check_deletable`` refuses system-critical paths before anything happens.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import shutil
import stat
import time
from dataclasses import dataclass
from urllib.parse import quote, unquote

HOME = os.path.realpath(os.path.expanduser("~"))

# Never deletable, exactly these paths.
PROTECTED_EXACT = {
    "/", "/home", HOME, "/root", "/usr", "/etc", "/boot", "/bin", "/sbin", "/lib", "/lib32", "/lib64",
    "/libx32", "/var", "/opt", "/snap", "/srv", "/mnt", "/media", "/tmp", "/proc", "/sys", "/dev", "/run",
    "/usr/bin", "/usr/lib", "/usr/lib64", "/usr/sbin", "/usr/share", "/usr/include", "/usr/local", "/var/lib",
    os.path.join(HOME, ".local"), os.path.join(HOME, ".local/share"), os.path.join(HOME, ".config"),
    os.path.join(HOME, ".cache"), os.path.join(HOME, ".ssh"), os.path.join(HOME, ".gnupg"),
    os.path.join(HOME, "Desktop"), os.path.join(HOME, "Documents"), os.path.join(HOME, "Downloads"),
    os.path.join(HOME, "Pictures"), os.path.join(HOME, "Videos"), os.path.join(HOME, "Music"),
}
# Nothing below these may be deleted.
PROTECTED_TREES = ("/etc", "/boot", "/proc", "/sys", "/dev", "/run", "/usr/bin", "/usr/sbin", "/bin", "/sbin",
                   os.path.join(HOME, ".ssh"), os.path.join(HOME, ".gnupg"))


class DeleteError(Exception):
    pass


def real_target(path: str) -> str:
    """Absolute path with symlinked *parents* resolved; the last component is kept
    as-is, so deleting a symlink deletes only the link."""
    path = os.path.abspath(path)
    parent, name = os.path.split(path)
    return os.path.join(os.path.realpath(parent), name) if name else path


def check_protected(path: str) -> str:
    """Return the resolved path or raise DeleteError if it is a protected system location."""
    real = real_target(path)
    if real in PROTECTED_EXACT:
        raise DeleteError("This folder is protected and can't be deleted.")
    for tree in PROTECTED_TREES:
        if real == tree or real.startswith(tree + "/"):
            raise DeleteError(f"Files under {tree} are protected.")
    return real


def check_deletable(path: str, trash_dirs: list[str] | None = None) -> str:
    """Return the resolved path or raise DeleteError explaining why not."""
    real = check_protected(path)
    for t in trash_dirs or []:
        if real == t or real == os.path.join(t, "files") or real == os.path.join(t, "info"):
            raise DeleteError("Use Empty Trash to clear the Trash.")
    if not os.path.lexists(real):
        raise DeleteError("It no longer exists.")
    parent = os.path.dirname(real)
    if not os.access(parent, os.W_OK | os.X_OK):
        raise DeleteError("Needs administrator rights (owned by the system or another user).")
    return real


# ------------------------------------------------------------------ trash dirs
def home_trash() -> str:
    base = os.environ.get("XDG_DATA_HOME") or os.path.join(HOME, ".local", "share")
    return os.path.join(base, "Trash")


def mount_point(path: str) -> str:
    path = os.path.realpath(path)
    while not os.path.ismount(path):
        path = os.path.dirname(path)
    return path


def trash_for(path: str) -> tuple[str, str | None]:
    """Return (trash dir, topdir) for a path. topdir is None for the home trash."""
    ht = home_trash()
    os.makedirs(ht, exist_ok=True)
    try:
        same = os.lstat(os.path.dirname(path) or "/").st_dev == os.stat(ht).st_dev
    except OSError:
        same = False
    if same:
        return ht, None
    top = mount_point(os.path.dirname(path))
    uid = os.getuid()
    shared = os.path.join(top, ".Trash")
    try:
        st = os.lstat(shared)
        if stat.S_ISDIR(st.st_mode) and not stat.S_ISLNK(st.st_mode) and st.st_mode & stat.S_ISVTX:
            d = os.path.join(shared, str(uid))
            os.makedirs(d, mode=0o700, exist_ok=True)
            return d, top
    except OSError:
        pass
    d = os.path.join(top, f".Trash-{uid}")
    try:
        os.makedirs(d, mode=0o700, exist_ok=True)
    except OSError as exc:
        raise DeleteError(f"No Trash available on {top}; delete permanently instead.") from exc
    return d, top


def app_trash_dirs() -> list[str]:
    """Private Trash folders of sandboxed apps (snap, Flatpak) that the Files app never shows."""
    import glob
    found = glob.glob(os.path.join(HOME, "snap", "*", "*", ".local", "share", "Trash"))
    found += glob.glob(os.path.join(HOME, ".var", "app", "*", "data", "Trash"))
    return sorted(d for d in found if os.path.isdir(os.path.join(d, "files")) and not os.path.islink(d)
                  and "/current/" not in d)


def all_trash_dirs() -> list[str]:
    # Tests (and anyone who wants to restrict the app) can pin the exact list of
    # extra Trash folders; then real app/mount Trash folders are never looked at.
    if "DISK_CLEANER_TRASH_DIRS" in os.environ:
        extra = [d for d in os.environ["DISK_CLEANER_TRASH_DIRS"].split(os.pathsep) if d]
        return [home_trash()] + extra
    dirs = [home_trash()]
    dirs += [d for d in app_trash_dirs() if d not in dirs]
    uid = os.getuid()
    try:
        with open("/proc/self/mounts", encoding="utf-8") as fh:
            points = [line.split()[1].replace("\\040", " ") for line in fh]
    except OSError:
        points = []
    for top in points:
        for d in (os.path.join(top, ".Trash", str(uid)), os.path.join(top, f".Trash-{uid}")):
            if d not in dirs and os.path.isdir(os.path.join(d, "files")):
                dirs.append(d)
    return dirs


# ------------------------------------------------------------------ actions
def move_to_trash(path: str) -> str:
    """Move to the Trash. Returns the name inside Trash/files."""
    return trash_item(path).rpartition("::")[2]


def trash_item(path: str) -> str:
    """Move to the Trash. Returns the Trash item id, which ``restore`` accepts (used by Undo)."""
    real = check_deletable(path, all_trash_dirs())
    trash, topdir = trash_for(real)
    files_dir = os.path.join(trash, "files")
    info_dir = os.path.join(trash, "info")
    os.makedirs(files_dir, mode=0o700, exist_ok=True)
    os.makedirs(info_dir, mode=0o700, exist_ok=True)
    base = os.path.basename(real)
    stored = real if topdir is None else os.path.relpath(real, topdir)
    now = dt.datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
    for i in range(10000):
        name = base if i == 0 else f"{base}.{i}"
        info_path = os.path.join(info_dir, name + ".trashinfo")
        try:
            fd = os.open(info_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            continue
        if os.path.lexists(os.path.join(files_dir, name)):
            os.close(fd)
            os.unlink(info_path)
            continue
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(f"[Trash Info]\nPath={quote(stored)}\nDeletionDate={now}\n")
        try:
            os.rename(real, os.path.join(files_dir, name))
        except OSError as exc:
            os.unlink(info_path)
            raise DeleteError(f"Could not move to Trash: {exc.strerror}") from exc
        return f"{trash}::{name}"
    raise DeleteError("Too many items with this name in the Trash.")


def _rm_onerror(func, path, exc_info):
    # Read-only folders (e.g. Go module cache) need write permission before deleting their contents.
    parent = os.path.dirname(path)
    try:
        os.chmod(parent, os.stat(parent).st_mode | stat.S_IWUSR | stat.S_IXUSR)
        if os.path.isdir(path) and not os.path.islink(path):
            os.chmod(path, os.stat(path).st_mode | stat.S_IWUSR | stat.S_IXUSR)
        func(path)
    except OSError:
        raise exc_info[1]


def _remove(path: str) -> None:
    if os.path.isdir(path) and not os.path.islink(path):
        shutil.rmtree(path, onerror=_rm_onerror)
    else:
        try:
            os.unlink(path)
        except PermissionError:
            parent = os.path.dirname(path)
            os.chmod(parent, os.stat(parent).st_mode | stat.S_IWUSR)
            os.unlink(path)


def delete_permanently(path: str) -> None:
    real = check_deletable(path, all_trash_dirs())
    try:
        _remove(real)
    except OSError as exc:
        raise DeleteError(f"Could not delete: {exc.strerror or exc}") from exc


def disk_usage(path: str) -> int:
    """Disk usage of a file or folder (like du), not following symlinks."""
    try:
        st = os.lstat(path)
    except OSError:
        return 0
    total = st.st_blocks * 512
    if stat.S_ISDIR(st.st_mode):
        stack = [path]
        while stack:
            d = stack.pop()
            try:
                with os.scandir(d) as it:
                    for e in it:
                        try:
                            s = e.stat(follow_symlinks=False)
                        except OSError:
                            continue
                        total += s.st_blocks * 512
                        if stat.S_ISDIR(s.st_mode):
                            stack.append(e.path)
            except OSError:
                pass
    return total


# ------------------------------------------------------------------ trash contents
@dataclass
class TrashItem:
    id: str            # "<trash dir>::<name>"
    source: str        # "Trash", or the app whose private Trash it is
    name: str
    original: str
    deleted: str
    size: int
    is_dir: bool


def _parse_info(info_path: str, topdir: str | None) -> tuple[str, str]:
    original, deleted = "", ""
    try:
        with open(info_path, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                k, _, v = line.strip().partition("=")
                if k == "Path":
                    original = unquote(v)
                elif k == "DeletionDate":
                    deleted = v
    except OSError:
        pass
    if original and not original.startswith("/") and topdir:
        original = os.path.join(topdir, original)
    return original, deleted


def _topdir_of(trash: str) -> str | None:
    if trash == home_trash() or trash.startswith(HOME + "/"):
        return None
    parent = os.path.dirname(trash)
    return os.path.dirname(parent) if os.path.basename(parent) == ".Trash" else parent


def _source_of(trash: str) -> str:
    if trash == home_trash():
        return "Trash"
    rel = os.path.relpath(trash, HOME)
    parts = rel.split(os.sep)
    if parts[0] == "snap" and len(parts) > 2:
        return f"{parts[1]} (snap, rev {parts[2]})"
    if parts[:2] == [".var", "app"] and len(parts) > 2:
        return f"{parts[2]} (Flatpak)"
    return f"Trash on {_topdir_of(trash)}"


def list_trash(with_sizes: bool = True) -> list[TrashItem]:
    items = []
    for trash in all_trash_dirs():
        files_dir = os.path.join(trash, "files")
        info_dir = os.path.join(trash, "info")
        topdir = _topdir_of(trash)
        try:
            names = os.listdir(files_dir)
        except OSError:
            continue
        for name in names:
            original, deleted = _parse_info(os.path.join(info_dir, name + ".trashinfo"), topdir)
            full = os.path.join(files_dir, name)
            items.append(TrashItem(
                id=f"{trash}::{name}", source=_source_of(trash), name=name, original=original or "(unknown)",
                deleted=deleted, size=disk_usage(full) if with_sizes else 0,
                is_dir=os.path.isdir(full) and not os.path.islink(full)))
    items.sort(key=lambda i: i.deleted, reverse=True)
    return items


def _split_id(item_id: str) -> tuple[str, str]:
    trash, sep, name = item_id.rpartition("::")
    if not sep or "/" in name or name in ("", ".", "..") or trash not in all_trash_dirs():
        raise DeleteError("Unknown Trash item.")
    return trash, name


def restore(item_id: str, overwrite_name: bool = False) -> str:
    """Move an item back to where it was deleted from. Returns the restored path."""
    trash, name = _split_id(item_id)
    src = os.path.join(trash, "files", name)
    info = os.path.join(trash, "info", name + ".trashinfo")
    original, _ = _parse_info(info, _topdir_of(trash))
    if not original or not os.path.lexists(src):
        raise DeleteError("This item can't be restored (its Trash record is missing).")
    dest = original
    if os.path.lexists(dest):
        if not overwrite_name:
            raise DeleteError(f"Something already exists at {dest}.")
        root, ext = os.path.splitext(original)
        for i in range(1, 1000):
            dest = f"{root} (restored {i}){ext}"
            if not os.path.lexists(dest):
                break
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    try:
        os.rename(src, dest)
    except OSError as exc:
        if exc.errno == 18:  # cross-device: copy then remove
            if os.path.isdir(src):
                shutil.copytree(src, dest, symlinks=True)
            else:
                shutil.copy2(src, dest, follow_symlinks=False)
            _remove(src)
        else:
            raise DeleteError(f"Could not restore: {exc.strerror}") from exc
    try:
        os.unlink(info)
    except OSError:
        pass
    return dest


def delete_from_trash(item_id: str) -> int:
    trash, name = _split_id(item_id)
    src = os.path.join(trash, "files", name)
    size = disk_usage(src)
    if os.path.lexists(src):
        _remove(src)
    try:
        os.unlink(os.path.join(trash, "info", name + ".trashinfo"))
    except OSError:
        pass
    return size


def empty_trash() -> tuple[int, list[str]]:
    freed, errors = 0, []
    for trash in all_trash_dirs():
        for sub in ("files", "info"):
            d = os.path.join(trash, sub)
            try:
                names = os.listdir(d)
            except OSError:
                continue
            for name in names:
                p = os.path.join(d, name)
                size = disk_usage(p)
                try:
                    _remove(p)
                    freed += size
                except OSError as exc:
                    errors.append(f"{p}: {exc.strerror or exc}")
        sizes = os.path.join(trash, "directorysizes")
        if os.path.exists(sizes):
            try:
                os.unlink(sizes)
            except OSError:
                pass
    return freed, errors


# ------------------------------------------------------------------ action log
def log_action(action: str, **details) -> None:
    state = os.environ.get("XDG_STATE_HOME") or os.path.join(HOME, ".local", "state")
    d = os.path.join(state, "disk-cleaner")
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, "actions.log"), "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"time": time.time(), "action": action, **details}) + "\n")


def read_log(limit: int = 300) -> list[dict]:
    state = os.environ.get("XDG_STATE_HOME") or os.path.join(HOME, ".local", "state")
    path = os.path.join(state, "disk-cleaner", "actions.log")
    try:
        with open(path, encoding="utf-8") as fh:
            lines = fh.readlines()[-limit:]
    except OSError:
        return []
    out = []
    for line in reversed(lines):
        try:
            out.append(json.loads(line))
        except ValueError:
            pass
    return out
