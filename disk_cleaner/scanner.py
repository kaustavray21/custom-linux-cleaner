"""Whole-system scanner.

Walks every real (disk-backed) filesystem, builds a folder tree with sizes,
detects units (venvs, libraries, caches...) and collects personal files.

* Never follows symlinks.
* Counts real disk usage (``st_blocks * 512``), and hard-linked files once.
* Skips virtual filesystems (/proc, /sys, tmpfs, snap squashfs, network...).
"""

from __future__ import annotations

import os
import shutil
import stat
import threading
import time
from collections import defaultdict
from dataclasses import dataclass, field

from .classify import _PROJECT_MARKERS, Classifier, file_category, file_extension

# Filesystems that hold real data. Everything else (proc, sysfs, tmpfs, squashfs,
# overlay, nfs, fuse.*...) is skipped.
REAL_FS = {"ext2", "ext3", "ext4", "btrfs", "xfs", "vfat", "exfat", "ntfs", "ntfs3",
           "f2fs", "zfs", "jfs", "reiserfs", "fuseblk", "hfsplus", "bcachefs"}

PERSONAL_MIN = 1024              # personal files >= 1 KB are stored individually
NOTABLE_MIN = 50 * 1024 ** 2     # files outside "your files" are stored only when this big
MODEL_FILE_MIN = 10 * 1024 ** 2  # ...or model files of at least this size


@dataclass
class Mount:
    path: str
    fstype: str
    device: str
    total: int = 0
    used: int = 0
    free: int = 0


def read_mounts(mountinfo: str = "/proc/self/mountinfo") -> tuple[list[Mount], set[str]]:
    """Return (real mounts to scan, mount points to skip)."""
    real: list[Mount] = []
    skip: set[str] = set()
    seen: set[tuple[str, str]] = set()
    try:
        with open(mountinfo, encoding="utf-8") as fh:
            lines = fh.read().splitlines()
    except OSError:
        return [Mount("/", "unknown", "")], set()
    for line in lines:
        left, _, right = line.partition(" - ")
        fields = left.split()
        rfields = right.split()
        if len(fields) < 5 or len(rfields) < 2:
            continue
        devno, fsroot = fields[2], fields[3]
        point = fields[4].replace("\\040", " ").replace("\\011", "\t")
        fstype, source = rfields[0], rfields[1]
        if fstype in REAL_FS and (devno, fsroot) not in seen:
            seen.add((devno, fsroot))
            real.append(Mount(point, fstype, source))
        elif point != "/":
            skip.add(point)
    for m in real:
        try:
            du = shutil.disk_usage(m.path)
            m.total, m.used, m.free = du.total, du.used, du.free
        except OSError:
            pass
    return real, skip


class DirNode:
    __slots__ = ("id", "parent", "path", "mtime", "owner", "sticky", "markers",
                 "direct_size", "direct_count", "size", "count", "newest", "unreadable")

    def __init__(self, id_: int, parent: int, path: str, owner: str, sticky: bool, markers: frozenset):
        self.id = id_
        self.parent = parent
        self.path = path
        self.mtime = 0.0
        self.owner = owner
        self.sticky = sticky
        self.markers = markers  # project marker files present in the *parent* folder
        self.direct_size = 0
        self.direct_count = 0
        self.size = 0
        self.count = 0
        self.newest = 0.0
        self.unreadable = False


@dataclass
class UnitRec:
    dir_id: int
    kind: str
    label: str
    detail: str
    owner_dir: int  # dir id of the unit that owns this one's space (itself if it starts an owner)


@dataclass
class FileRec:
    dir_id: int
    name: str
    size: int
    disk: int
    mtime: float
    category: str
    ext: str
    owner: str


@dataclass
class ScanResult:
    roots: list[str]
    started: float
    finished: float = 0.0
    dirs: list[DirNode] = field(default_factory=list)
    units: list[UnitRec] = field(default_factory=list)
    files: list[FileRec] = field(default_factory=list)
    type_totals: dict = field(default_factory=lambda: defaultdict(lambda: [0, 0]))   # cat -> [bytes, count]
    ext_totals: dict = field(default_factory=lambda: defaultdict(lambda: [0, 0]))    # ext -> [bytes, count]
    owner_totals: dict = field(default_factory=lambda: defaultdict(int))             # kind -> bytes
    mounts: list[Mount] = field(default_factory=list)
    unreadable: list[str] = field(default_factory=list)
    errors: int = 0
    cancelled: bool = False

    @property
    def total_size(self) -> int:
        return sum(self.owner_totals.values())


class Progress:
    def __init__(self):
        self.lock = threading.Lock()
        self.files = 0
        self.dirs = 0
        self.bytes = 0
        self.current = ""
        self.phase = "idle"

    def snapshot(self) -> dict:
        with self.lock:
            return {"files": self.files, "dirs": self.dirs, "bytes": self.bytes,
                    "current": self.current, "phase": self.phase}


class Scanner:
    def __init__(self, roots: list[str] | None = None, classifier: Classifier | None = None,
                 exclude: list[str] | None = None, progress: Progress | None = None,
                 cancel: threading.Event | None = None, mountinfo: str = "/proc/self/mountinfo",
                 classify_ancestors: bool = True):
        self.mountinfo = mountinfo
        self.classify_ancestors = classify_ancestors
        self.roots = [os.path.abspath(r) for r in (roots or ["/"])]
        self.classifier = classifier or Classifier()
        self.exclude = {os.path.abspath(e) for e in (exclude or [])}
        self.progress = progress or Progress()
        self.cancel = cancel or threading.Event()

    def run(self) -> ScanResult:
        res = ScanResult(roots=self.roots, started=time.time())
        mounts, skip = read_mounts(self.mountinfo)
        res.mounts = mounts
        skip |= self.exclude
        seen_inodes: set[tuple[int, int]] = set()
        prog = self.progress
        with prog.lock:
            prog.phase = "scanning"

        nodes = res.dirs
        for root in self.roots:
            if not os.path.isdir(root) or os.path.islink(root):
                continue
            parent_path = os.path.dirname(root)
            # Work out the owner of the root by replaying detection on its ancestors.
            owner, sticky = "user", False
            if root != "/" and self.classify_ancestors:
                chain = []
                p = root
                while p != "/":
                    p = os.path.dirname(p)
                    chain.append(p)
                for anc in reversed(chain):
                    try:
                        names = set(os.listdir(anc))
                    except OSError:
                        names = set()
                    r = self.classifier.resolve(owner, sticky, self.classifier.detect(anc, names, frozenset(), owner))
                    owner, sticky = r.owner_kind, r.owner_sticky
            try:
                pnames = set(os.listdir(parent_path)) if root != "/" else set()
            except OSError:
                pnames = set()
            nodes.append(DirNode(len(nodes), -1, root, owner, sticky, frozenset(pnames & _PROJECT_MARKERS)))
            stack = [len(nodes) - 1]
            owner_unit: dict[int, int] = {}  # dir id -> dir id of its owner unit root

            while stack:
                if self.cancel.is_set():
                    res.cancelled = True
                    break
                nid = stack.pop()
                node = nodes[nid]
                path = node.path
                try:
                    st = os.lstat(path)
                    node.mtime = st.st_mtime
                    node.direct_size += st.st_blocks * 512
                    with os.scandir(path) as it:
                        entries = list(it)
                except OSError:
                    node.unreadable = True
                    res.unreadable.append(path)
                    res.errors += 1
                    entries = []
                names = {e.name for e in entries}

                parent = nodes[node.parent] if node.parent >= 0 else None
                pkind = parent.owner if parent else node.owner
                psticky = parent.sticky if parent else node.sticky
                unit = self.classifier.detect(path, names, node.markers, pkind)
                r = self.classifier.resolve(pkind, psticky, unit)
                node.owner, node.sticky = r.owner_kind, r.owner_sticky
                if r.starts_owner:
                    owner_unit[nid] = nid
                else:
                    owner_unit[nid] = owner_unit.get(node.parent, -1) if parent else -1
                if r.record is not None:
                    res.units.append(UnitRec(nid, r.record.kind, r.record.label, r.record.detail, owner_unit[nid]))

                markers = frozenset(names & _PROJECT_MARKERS)
                # Files sitting directly in "/" (swap.img...) belong to the system.
                owner = "system" if path == "/" else node.owner
                n_files = 0
                for entry in entries:
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            child_path = entry.path
                            if child_path in skip:
                                continue
                            nodes.append(DirNode(len(nodes), nid, child_path, owner, node.sticky, markers))
                            stack.append(len(nodes) - 1)
                            continue
                        st = entry.stat(follow_symlinks=False)
                    except OSError:
                        res.errors += 1
                        continue
                    if st.st_nlink > 1 and not stat.S_ISDIR(st.st_mode):
                        key = (st.st_dev, st.st_ino)
                        if key in seen_inodes:
                            continue
                        seen_inodes.add(key)
                    disk = st.st_blocks * 512
                    node.direct_size += disk
                    node.direct_count += 1
                    n_files += 1
                    if st.st_mtime > node.newest:
                        node.newest = st.st_mtime
                    if not stat.S_ISREG(st.st_mode):
                        continue
                    name = entry.name
                    cat = file_category(name)
                    if owner == "user":
                        ext = file_extension(name)
                        tt = res.type_totals[cat]
                        tt[0] += disk
                        tt[1] += 1
                        et = res.ext_totals[ext]
                        et[0] += disk
                        et[1] += 1
                        if st.st_size >= PERSONAL_MIN:
                            res.files.append(FileRec(nid, name, st.st_size, disk, st.st_mtime, cat, ext, owner))
                    elif disk >= NOTABLE_MIN or (cat == "models" and disk >= MODEL_FILE_MIN):
                        res.files.append(FileRec(nid, name, st.st_size, disk, st.st_mtime, cat,
                                                 file_extension(name), owner))

                res.owner_totals[owner] += node.direct_size
                if prog.dirs % 256 == 0:
                    with prog.lock:
                        prog.current = path
                prog.dirs += 1
                prog.files += n_files
                prog.bytes += node.direct_size

            if res.cancelled:
                break

        # Bottom-up totals: children always have larger ids than their parent.
        for node in reversed(nodes):
            node.size += node.direct_size
            node.count += node.direct_count
            if node.mtime > node.newest:
                node.newest = node.mtime
            if node.parent >= 0:
                p = nodes[node.parent]
                p.size += node.size
                p.count += node.count
                if node.newest > p.newest:
                    p.newest = node.newest

        res.finished = time.time()
        with prog.lock:
            prog.phase = "cancelled" if res.cancelled else "done"
            prog.current = ""
        return res


def human(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(n) < 1024 or unit == "TB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"
