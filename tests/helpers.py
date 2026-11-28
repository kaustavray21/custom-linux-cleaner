"""Builds a small fake home folder for tests (never touches real files)."""

import os


def write(path: str, size: int = 4096, byte: bytes = b"x") -> str:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(byte * size)
    return path


def build_fake_home(home: str) -> None:
    # Personal files
    write(f"{home}/Documents/report.pdf", 20_000)
    write(f"{home}/Documents/slides.pptx", 30_000)
    write(f"{home}/Pictures/cat.jpg", 50_000, b"c")
    write(f"{home}/Pictures/copy-of-cat.jpg", 50_000, b"c")       # duplicate of cat.jpg
    write(f"{home}/Downloads/data/train.csv", 40_000, b"d")
    write(f"{home}/Downloads/backup.tar.gz", 60_000)
    write(f"{home}/Downloads/tiny.txt", 10)                        # < 1 KB: counted, not listed
    # A project with a venv, node_modules and git
    venv = f"{home}/proj/.venv"
    write(f"{venv}/pyvenv.cfg", 0)
    with open(f"{venv}/pyvenv.cfg", "w") as fh:
        fh.write("home = /usr/bin\nversion = 3.12.3\n")
    sp = f"{venv}/lib/python3.12/site-packages"
    write(f"{sp}/numpy/core.so", 100_000)
    write(f"{sp}/numpy/docs/manual.pdf", 25_000)                   # must NOT be listed as a PDF
    write(f"{sp}/numpy-1.26.4.dist-info/METADATA", 2_000)
    write(f"{home}/proj/main.py", 2_000)
    write(f"{home}/proj/pyproject.toml", 100)
    write(f"{home}/proj/__pycache__/main.cpython-312.pyc", 3_000)
    write(f"{home}/proj/web/node_modules/react/index.js", 8_000)
    write(f"{home}/proj/web/node_modules/react/node_modules/x/a.js", 8_000)
    write(f"{home}/proj/.git/HEAD", 30)
    os.makedirs(f"{home}/proj/.git/objects", exist_ok=True)
    # Caches, models, trash
    write(f"{home}/.cache/pip/http/blob", 70_000)
    write(f"{home}/.cache/huggingface/hub/models--org--tiny/blobs/abc", 90_000)
    write(f"{home}/.local/share/Trash/files/old.mp4", 80_000)
    write(f"{home}/.local/share/Trash/info/old.mp4.trashinfo", 100)
    write(f"{home}/.config/SomeApp/state.bin", 5_000)
    # Hard link + symlink
    os.link(f"{home}/Documents/report.pdf", f"{home}/Documents/report-hardlink.pdf")
    os.symlink(f"{home}/Pictures", f"{home}/Documents/pictures-link")
