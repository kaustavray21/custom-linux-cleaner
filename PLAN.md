# Disk Space Cleaner — Build Plan (v2 of the plan)

A **desktop app** for this Linux machine that scans the **whole system**, remembers the results between runs, rescans automatically every 24 hours, shows **what** is using space and **where**, and lets you delete (to a restorable Trash) from the same window.

Machine at planning time: Ubuntu 25.10, Wayland, `/` = 233 GB, 199 GB used, **23 GB free (90% full)**.

---

## 1. Decisions (confirmed)

| Topic | Decision |
|---|---|
| UI | Native **desktop window** |
| Scan scope | **Entire system** (`/`), every mounted local filesystem |
| Memory | Results are **saved to disk** and shown on next launch until a new scan replaces them |
| Auto-scan | Background **service runs every 24 h**, plus a quick change-detection scan so new files get picked up |
| Delete | Default **Move to Trash**, with **Restore** and **Empty Trash** inside the app; permanent delete is a separate, explicit action |
| Duplicates | Files **≥ 1 KB** are checked |
| Libraries | venvs, Python libraries and any other library/software folder count as **one unit**; their inner files never appear in the PDF/video/image lists |
| Git | One commit per step (section 10) |
| Docker / Snap | **Version 2**. Docker: the app will not do it for you; `DOCKER_GUIDE.md` walks you through it step by step so you learn it yourself (section 11) |

---

## 2. Architecture

```
┌───────────── Desktop window (GTK 3 + WebKit, native Wayland window) ─────────────┐
│  UI written in HTML/CSS/JS + hand-drawn SVG pie charts (no internet, no CDN)     │
└──────────────────────────────▲───────────────────────────────────────────────────┘
                               │ JSON over 127.0.0.1 + random session token
┌──────────────────────────────┴───────────────────────────────────────────────────┐
│  Python backend (in the same process)                                            │
│   app.py          – opens the window, starts the local API                       │
│   api.py          – routes                                                       │
│   scanner.py      – whole-system walk, folder tree, unit detection               │
│   classify.py     – file-type rules + "library / software unit" rules            │
│   store.py        – SQLite database (the saved scan)                             │
│   duplicates.py   – size → first 4 KB hash → full BLAKE2 hash                    │
│   models.py       – Hugging Face / Ollama / LM Studio / torch detection          │
│   trash.py        – freedesktop Trash: move, list, restore, empty                │
│   cli.py          – `disk-cleaner scan` used by the background service           │
└──────────────────────────────────────────────────────────────────────────────────┘
        ▲
        │  systemd user timer (every 24 h, + 5 min after boot)  →  `cli.py scan`
```

**Why this toolkit:** the system Python (`/usr/bin/python3`, 3.13) already has GTK 3 + WebKit2 4.1 installed, so the app gets a real desktop window with **zero pip installs**, and still gets rich charts/tables. (Tkinter is only in the pyenv/brew Pythons and makes charts much harder; PySide6 would be a ~600 MB install on a nearly full disk.)

Packaging: a `.desktop` launcher so it shows up in the Ubuntu app menu with an icon, plus `install.sh` that sets up the launcher and the systemd timer.

---

## 3. Saved scan ("memory")

- Stored in SQLite at `~/.local/share/disk-cleaner/scan.db`.
- Tables: `scans` (time, duration, totals), `dirs` (folder tree: path, parent, size, file count, mtime, unit tag), `units` (venvs, libraries, toolchains, models, caches…), `files` (every user file ≥ 1 KB outside library units: path, size, type, mtime), `dup_groups`, `trash_log`.
- On launch the window opens instantly with the last scan and shows "Last scanned: <time>". A **Rescan now** button is always available.
- A new scan writes to a fresh database file and swaps it in at the end, so a crash mid-scan never loses the previous results.

---

## 4. Automatic scanning

| Mechanism | What it does |
|---|---|
| **systemd user timer** (`disk-cleaner-scan.timer`) | Runs a full scan every 24 h (`Persistent=true`, so a missed run happens after the PC wakes), at low CPU/IO priority (`nice`, `ionice idle`) so it doesn't slow you down |
| **Quick change scan** | Runs on app launch and hourly while the app is open: re-reads only folders whose modification time changed since the saved scan (a folder's mtime changes when files are added/removed in it), so new files appear in minutes, not a day later |
| **Live watch on key folders** (inotify) | Watches only Home's top folders, Downloads, Desktop, Documents, Videos, Pictures for new files while the app is open |

Why not watch the whole system live: Linux allows only 65,536 inotify watches here, and the system has far more folders than that. Timer + quick change scan is the reliable way.

Controls in Settings: turn auto-scan on/off, change the interval, see last run time and result (from `journalctl --user -u disk-cleaner-scan`).

---

## 5. Scanning the whole system

- Iterative `os.scandir` walk, **never follows symlinks**, counts real disk usage (`st_blocks × 512`), counts hard-linked files once.
- Covers every local mounted filesystem; skips virtual ones (`/proc`, `/sys`, `/dev`, `/run`, `tmpfs`, snap squashfs mounts, network mounts).
- Runs as **your user**. Folders only root can read (e.g. `/root`, `/var/lib/docker`, parts of `/var/log`) are shown as "not readable — size unknown" with the count. An optional **"Scan protected folders"** button runs one privileged pass via `pkexec` (the system password dialog) to size them. Version 1 only *sizes* those; deleting root-owned files is v2.
- Progress (files, bytes, current folder, errors) shown live in the window, or in the service log for background scans.

---

## 6. Being smart: personal files vs. library/software folders

Every folder is first checked for **unit markers**. When a folder is a unit, the scanner records it as **one item with a total size** and does **not** put the files inside it into the PDF/video/image/CSV lists (it still walks it to get the size).

| Unit type | How it is recognised |
|---|---|
| Python virtual env | contains `pyvenv.cfg` (venv, virtualenv, poetry, pipenv, uv) |
| Conda env | contains `conda-meta/` |
| Python library | each package in a `site-packages`/`dist-packages` folder (package folder + its `.dist-info`) |
| Node packages | outermost `node_modules` |
| Other language libraries | `~/.cargo/registry`, `~/go/pkg/mod`, `~/.m2/repository`, `~/.gradle`, `vendor/` with a `composer.json`/`go.mod`, R/Julia/Ruby gem folders |
| Compilers & interpreters | pyenv versions, conda/miniforge installs, uv Pythons, rustup toolchains, nvm Node versions, JDKs, Go, GCC, LLVM, CUDA, `/usr/lib/python3*`, Linuxbrew Cellar packages |
| System software | `/usr`, `/opt`, `/var/lib`, `/boot`, `/snap` — grouped by top-level folder / installed package, never as loose files |
| Applications' data | `~/.local/share/*`, `~/.config/*`, `~/.var/app/*`, browser profiles, VS Code/JetBrains extensions, Steam — one unit per application |
| Caches | `~/.cache/*`, pip/uv/npm/yarn/pnpm/bun caches, conda `pkgs/`, any folder with `CACHEDIR.TAG` (e.g. Rust `target/`) |
| Build output | `__pycache__`, `build/`/`dist/` next to a `setup.py`/`pyproject.toml`/`package.json`, `.tox`, `.mypy_cache`, `.pytest_cache` |
| AI models | Hugging Face repos, Ollama models, LM Studio, torch hub, whisper, keras (see section 8) |
| Git data | `.git` folders |
| Trash | your Trash folders |

**Everything else is "Your files"** and gets sorted by type (section 7). Example: a PDF in `~/Documents` → *PDFs*; the PDFs inside `site-packages/matplotlib` → part of the *matplotlib* library unit only.

Nesting: venv / conda env / node_modules / toolchain / Trash own everything inside them. Caches and app-data folders can contain more specific units (Hugging Face inside `~/.cache` counts as AI models; a poetry venv inside `~/.cache` counts as a venv).

---

## 7. File-type categories (for "Your files")

| Category | Examples |
|---|---|
| Images (JPEG filter) | jpg/jpeg, png, gif, webp, heic, raw (cr2/nef/arw), tiff, bmp, svg |
| Videos | mp4, mkv, mov, avi, webm, m4v |
| Audio | mp3, wav, flac, m4a, ogg |
| Archives | **tar**, tar.gz/tgz, tar.xz, tar.bz2, zip, 7z, rar, zst |
| Disk images & installers | iso, img, qcow2, vdi, vmdk, deb, rpm, AppImage, run |
| PDFs | pdf |
| Documents & slides | ppt/pptx, doc/docx, odt/odp, xls, txt, md, epub |
| Datasets (CSV filter) | **csv**, tsv, parquet, feather, arrow, h5/hdf5, npy/npz, jsonl, pkl, tfrecord, sqlite, xlsx |
| AI model files (loose) | safetensors, gguf, ckpt, pt/pth, onnx, tflite — outside the model caches |
| Code & notebooks | py, ipynb, js, c/cpp, rs, go, sh … |
| Other | everything else |

---

## 8. AI models

One row per model, with size and location:
- **Hugging Face**: `~/.cache/huggingface/hub/models--org--name` (also datasets cache), size of real blobs.
- **Ollama**: model `name:tag` read from `~/.ollama/models/manifests`, sizes from the manifest layers; shared layers counted once. Delete uses `ollama rm` so Ollama stays consistent.
- **LM Studio**: `~/.lmstudio/models`, `~/.cache/lm-studio/models`.
- **torch hub / whisper / sentence-transformers / keras** caches.
- Loose model files anywhere else (from section 7).

---

## 9. Screens

1. **Overview** — disk bars per filesystem (used/free); **donut 1: space by type** (Your files by category); **donut 2: space by consumer** (System software, Python envs, Python libraries, Toolchains, AI models, Caches, Apps' data, Your files, Trash…), max ~8 slices + "Other"; top 20 folders and files; "Quick wins" card (caches, `__pycache__`, Trash, duplicate waste, old venvs). Clicking a slice opens its list.
2. **Explorer** — drill-down donut of any folder (units appear as single slices with a badge), table beside it, breadcrumbs, delete from the table.
3. **Your Files** — a tab per category with path, size, date, "Open folder", delete; extension filter, path search, sort.
4. **Duplicates** — groups ≥ 1 KB, sorted by wasted space; "keep oldest / newest / shortest path" helpers or manual pick; only compares *Your files* by default (library files are often legitimately identical), with a toggle to include everything.
5. **Environments** — how many and where: venvs, conda envs, node_modules; size, Python version, project folder, last used; flags envs whose project folder is gone or unused 90+ days.
6. **Libraries** — every Python package across all envs combined ("torch — 6 copies — 24 GB"), expandable to each location; other language libraries likewise.
7. **Toolchains** — compilers/interpreters with version and size.
8. **AI Models** — section 8.
9. **Caches & Build junk**.
10. **Trash** — everything in Trash with original location and deletion date; **Restore** (back to its original place; asks if something already exists there), **Delete permanently**, **Empty Trash**. Shows "Trash is using X GB — space is only freed when you empty it."
11. **Settings** — auto-scan on/off and interval, excluded folders, duplicate min size (default 1 KB).

All lists share one selection bar: `N selected · X GB · [Move to Trash] [Delete permanently]`.

---

## 10. Delete, Trash & safety

- **Move to Trash** follows the freedesktop Trash standard (same Trash as the Files app): item goes to `~/.local/share/Trash/files`, with a `.trashinfo` file recording the original path and date — that's what makes **Restore** possible. Items on other drives go to that drive's `.Trash-1000` folder.
- **Delete permanently** and **Empty Trash** always need confirmation.
- Confirmation lists the items and total size; anything inside a toolchain/system folder, or bulk deletes over 10 GB, require typing `DELETE`.
- **Never deletable**: `/`, your home folder itself, top-level system folders (`/usr`, `/etc`, `/boot`, `/bin`, `/lib*`, `/sbin`, `/var`, `/opt`, `/snap`) and anything under `/etc`, `/boot`, `/proc`, `/sys`, `/dev`.
- Root-owned items: shown as "needs administrator" — v1 does not delete them.
- Warnings: deleting inside a venv/toolchain breaks it (suggest deleting the whole env instead); system Python libraries should be removed with `apt`/`pip`.
- API listens on 127.0.0.1 only, with a random token per session.
- Every action is logged to `~/.local/state/disk-cleaner/actions.log` and shown in a History panel.

---

## 11. Git commits — one per step

Repo is created at step 0. Each step ends with tests passing and one commit (conventional-commit style):

| # | Commit message | Contents |
|---|---|---|
| 0 | `chore: initialise repo with plan, README and .gitignore` | PLAN.md, README stub, `.gitignore` |
| 1 | `feat(classify): file-type and library-unit detection rules` | `classify.py` + tests on a generated fake folder tree |
| 2 | `feat(scanner): whole-system scan with folder tree and unit grouping` | `scanner.py` (symlink-safe, one-count hardlinks, skip virtual FS) + tests |
| 3 | `feat(store): persist scans in SQLite with atomic swap` | `store.py` + tests |
| 4 | `feat(cli): headless scan command` | `cli.py scan`, progress output; first real run on this machine, timing noted |
| 5 | `feat(app): GTK desktop window with local API and Overview` | `app.py`, `api.py`, UI shell, two donuts, top lists |
| 6 | `feat(ui): folder explorer with drill-down pie chart` | Explorer screen |
| 7 | `feat(trash): move to trash, restore, empty trash` | `trash.py`, Trash screen, protections, action log + tests |
| 8 | `feat(ui): your-files lists by category with filters` | Your Files screen, delete wiring |
| 9 | `feat(ui): environments, libraries and toolchains views` | three screens |
| 10 | `feat(models): detect Hugging Face, Ollama, LM Studio and loose models` | `models.py` + AI Models screen |
| 11 | `feat(duplicates): background duplicate finder (≥1 KB)` | `duplicates.py` + screen + tests |
| 12 | `feat(scan): quick change scan and live watch of home folders` | incremental scan + inotify |
| 13 | `feat(service): systemd user timer for 24h scans` | unit files, `install.sh`, Settings screen |
| 14 | `feat(desktop): app menu launcher and icon` | `.desktop` file, icon |
| 15 | `docs: usage guide and screenshots` | README |

Tests use temporary folders the tests create themselves — never your real files.

---

## 12. Version 2 (later)

- **Docker**: show images, containers, volumes and build cache with sizes; prune/remove from the app.
- **Snap**: installed snaps + old disabled revisions (often several GB), remove old revisions.
- apt cache, old kernels, journal logs (`journalctl --vacuum`), Flatpak unused runtimes.
- Deleting root-owned items through `pkexec`.

### Learning Docker with this app — `DOCKER_GUIDE.md` (you do it, I guide)

Written after v1 works. I'll explain each step and give hints and checks; **you write and run the commands yourself**. Planned exercises, building on each other:

1. Concepts: image vs container vs volume vs bind mount; `docker run hello-world`; `docker ps`, `images`, `system df` (Docker's own disk usage — ties into v2).
2. Write a `Dockerfile` for the headless scanner (`cli.py scan`): base image, `COPY`, `WORKDIR`, `ENTRYPOINT`; build with `docker build -t disk-cleaner .`.
3. Scan the host from inside a container with a **read-only bind mount** (`-v /:/host:ro`) — learn why containers can't see the host by default.
4. Keep the scan database in a **named volume**, then in a bind mount to your home folder; compare the two.
5. Run as your user (`--user $(id -u):$(id -g)`) and learn about file ownership problems.
6. `.dockerignore`, image layers and caching, shrinking the image (slim base, multi-stage build), `docker history`.
7. `docker compose`: a `compose.yaml` that runs the scanner on a schedule; environment variables and restart policies.
8. Stretch: show the GUI window from a container (Wayland/X11 socket) and see why desktop apps are hard to containerise.
9. Clean up after yourself with `docker system prune`, and check the result in the app's Docker view.

---

## 13. Risks & open points

- **Whole-system scan time**: probably several minutes for ~199 GB; measured at step 4. The background service runs at idle priority.
- **Database size**: a row for every personal file ≥ 1 KB could be a few hundred MB on a full scan; files inside library units aren't stored individually, which keeps it smaller. Measured at step 4.
- **Duplicate hashing at 1 KB** touches many files; it runs in the background, can be cancelled, and caches hashes by (path, size, mtime) so later runs only hash new/changed files.
- **Python version**: the app runs on `/usr/bin/python3` (system Python with GTK). The launcher uses this explicitly, not the pyenv/brew `python3` on your PATH.
