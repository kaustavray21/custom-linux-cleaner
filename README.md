# custom-linux-cleaner

**Disk Cleaner** is a desktop app for Linux that scans the whole system, shows what is using
disk space and where, and lets you clean it up safely through a restorable Trash.

- Scans every real filesystem (≈ 300k folders / 2.3M files in about 20 s on a laptop SSD)
- Remembers the last scan; rescans automatically (every 24 h in the background, and when
  files change while the app is open)
- Knows the difference between **your files** (videos, PDFs, CSVs…) and **software**
  (virtual envs, Python libraries, `node_modules`, compilers, caches, app data). Software
  folders count as one item, so a PDF inside `site-packages` never shows up as "your PDF".

## Install & run

Requirements: Ubuntu/Debian desktop (GTK 3 + WebKit2GTK 4.1 — preinstalled on Ubuntu desktop)
and the system Python `/usr/bin/python3`. No pip packages.

```bash
git clone https://github.com/kaustavray21/custom-linux-cleaner.git
cd custom-linux-cleaner
./install.sh        # background scan service + "Disk Cleaner" in the app menu
./run.sh            # or open "Disk Cleaner" from the app menu
```

If the window says GTK/WebKit is missing: `sudo apt install gir1.2-webkit2-4.1`.

Command line:

```bash
./run.sh scan              # scan now without the window (what the background service runs)
./run.sh scan --root ~     # scan just one folder
./uninstall.sh             # remove service + launcher (saved scans stay in ~/.local/share/disk-cleaner)
```

## Screens

| Screen | What it shows |
|---|---|
| Overview | Free space per disk, **what is using space** (system, apps' data, caches, venvs, node_modules, models…) and **your files by type** as pie charts, quick wins, biggest folders and files |
| Explorer | Drill-down pie chart of any folder; click a slice to go in |
| Your Files | Images (JPEG filter), videos, audio, archives (tar…), disk images, PDFs, documents/slides, datasets (CSV filter), model files, code — with all locations, size/age filters, search |
| Duplicates | Byte-identical files ≥ 1 KB; auto-select extra copies (keep oldest/newest/shortest path/outside Downloads) |
| Environments | How many Python venvs / conda envs / `node_modules` and where; Python version, broken and unused-for-3-months flags |
| Libraries | Every Python package across all environments combined ("torch — 2 copies — 3.1 GB") and other package stores |
| Compilers & Interpreters | pyenv/uv/conda Pythons, JDKs, Node, Go, Rust, GCC/LLVM, CUDA, Homebrew toolchains |
| AI Models | Hugging Face repos, Ollama models (shared layers counted once; removed with `ollama rm`), LM Studio, Whisper/torch caches, model files anywhere |
| Caches & Junk | Caches, `__pycache__`/build output, logs |
| Trash | Everything in the Trash — including private Trash folders of snap/Flatpak apps — with **Restore**, delete permanently and **Empty Trash** |
| History | Every delete/restore the app has done |
| Settings | Auto-scan on/off and interval, folders to skip, duplicate minimum size, background service status |

## Safety

- **Move to Trash** is the default. It follows the freedesktop Trash standard, so items can be
  restored from this app or from the Files app. Space is only freed when the Trash is emptied.
- `/`, your home folder, top-level system folders and anything under `/etc`, `/boot`, `/proc`,
  `/sys`, `/dev`, `~/.ssh`, `~/.gnupg` can never be deleted.
- Deleting inside a venv/library/toolchain/system folder, or more than 10 GB at once, requires
  typing `DELETE`.
- Only paths found by the last scan can be deleted. Symlinks are never followed: deleting a
  link removes only the link.
- The window talks to its backend over `127.0.0.1` with a random per-session token; form posts
  from other web pages are refused.
- Every action is logged to `~/.local/state/disk-cleaner/actions.log`.

## Where things are stored

| Path | Contents |
|---|---|
| `~/.local/share/disk-cleaner/scan.db` | The saved scan (SQLite) |
| `~/.local/share/disk-cleaner/hashes.db` | Duplicate-finder results and hash cache |
| `~/.local/share/disk-cleaner/settings.json` | Settings |
| `~/.config/systemd/user/disk-cleaner-scan.{service,timer}` | Background scan service |

Background service: `systemctl --user list-timers disk-cleaner-scan.timer` and
`journalctl --user -u disk-cleaner-scan.service`.

## Limits

- It runs as your user: folders only root can read (e.g. `/root`, `/var/lib/docker`) are shown as
  "needs administrator" and root-owned files can't be deleted from the app.
- Docker images/volumes and Snap revisions are planned for version 2 — see [PLAN.md](PLAN.md).

## Development

```bash
/usr/bin/python3 -m unittest discover -s tests -t .   # tests only use temporary folders
DISK_CLEANER_DEBUG=1 ./run.sh                          # request log + right-click "Inspect element"
```

Code layout: `disk_cleaner/classify.py` (file types and software-folder rules),
`scanner.py`, `store.py`, `api.py`, `trash.py`, `duplicates.py`, `models.py`,
`watcher.py`, `service.py`, `app.py`, UI in `disk_cleaner/static/`.
