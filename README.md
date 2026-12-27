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
| AI Advisor | A chat about your disk, plus a daily summary and delete suggestions from Gemini with reasons (see below) |
| Smart Clean | Button in the top bar: caches and build output in one ticked list, moved to Trash after you confirm |
| Applications | Every installed app (apt, Snap, Flatpak, /opt or home installs, web apps) with its icon, program/cache/data size and when it was last opened; **Clear cache** and **Uninstall** (optionally with its settings & data). Tabs list all APT/Snap/Flatpak packages. System clean-up: old snap versions, APT download cache, unused packages |
| Overview | A coloured storage bar (**what is using space**), **your files by type**, quick wins, biggest folders and files |
| Explorer | Block map of any folder (bigger block, more space); click a block to go in |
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

## AI Advisor (optional, Gemini free tier)

Once a day, after the background scan, the app reviews your disk with Google Gemini and saves a
short summary plus a list of files/folders it suggests deleting, each with a reason.

1. Get a free API key at <https://aistudio.google.com/apikey>.
2. Put it in `.env` in the app folder (git-ignored): `GEMINI_API_KEY=...`
   (optional: `GEMINI_MODEL=...`, default `gemini-3.5-flash-lite`).
3. Run `./install.sh` again so the background service also runs the daily review.

How it works and what it costs:

- **Python does the checking, locally and for free**: big old files, installers already extracted,
  duplicate copies, stale/broken venvs and `node_modules`, caches, build output, unused models,
  growth since yesterday. Right before asking, it re-checks each item: still there? open by a
  running program? uncommitted git work?
- **One Gemini request** gets that brief (about 7k tokens) and answers with structured JSON; it may
  ask to look inside up to 8 folders (one or two follow-ups). A daily review uses **1–3 requests**.
- A shared counter caps usage at **15 requests/day** (configurable up to the free tier's 20),
  resetting at midnight Pacific time. The rest is for **Ask again** and Explorer's
  **Ask AI about this folder**.
- **The AI never deletes anything.** Suggestions go through the normal Move to Trash flow with
  every safety rule above. Code (not the model) drops suggestions that are protected, excluded,
  gone, or that you marked **Keep**; anything open or with unsaved git work, and personal files
  without hard evidence (a kept duplicate, an already-extracted archive), are shown as
  "Worth a look" instead of "Suggested to move to Trash". Sizes come from the scan.
- **Privacy**: file/folder names, sizes and dates are sent to Google (your home folder is shown
  as `~`); file contents never are. Google may use free-tier requests to improve its products.
  Turn it off in Settings → AI Advisor, or add folders to "Folders to skip".

```bash
./run.sh ai-status --check-model   # key found? requests used today? model available?
./run.sh ai-review                 # review now and print the suggestions
./run.sh ai-review --folder ~/Downloads
```

**Ask the AI Advisor.** Type a question in the chat box; each one uses one request. The model
sees the biggest folders and files (names, sizes, ages), disk totals and the last summary. It
can point at items so you can open or trash them yourself, but it cannot change anything.
**What gets sent?** shows the exact disk data. Conversations are not saved.

**Guardrails.** Files and folders that usually hold credentials (`.env`, `.ssh`, `.aws`, keys,
certificates, anything named like a secret or password) are left out of what is sent. Every
outgoing request also has API keys, tokens, passwords, e-mail addresses and the values in your
`.env` blanked. This is pattern matching: it cannot recognise every secret, so don't type one
into the chat, and add private folders to "Folders to skip". The key is only ever sent to Google.

The review also covers **installed applications**: Gemini sees when each app was last opened
(GNOME's usage record), how much space its program, cache and data take, and suggests which to
**remove** and which to **keep**. Code only accepts "remove" for apps unused for 60+ days (or with
no record of being opened), not running and not part of the system. **Keep** hides an app from
future suggestions.

Reports are kept 30 days in `~/.local/share/disk-cleaner/ai/`.

## Safety

- **Move to Trash** is the default. It follows the freedesktop Trash standard, so items can be
  restored from this app or from the Files app. Space is only freed when the Trash is emptied.
- `/`, your home folder, top-level system folders and anything under `/etc`, `/boot`, `/proc`,
  `/sys`, `/dev`, `~/.ssh`, `~/.gnupg` can never be deleted.
- Deleting inside a venv/library/toolchain/system folder, or more than 10 GB at once, requires
  typing `DELETE`.
- Only paths found by the last scan can be deleted. Symlinks are never followed: deleting a
  link removes only the link.
- The window talks to its backend over `127.0.0.1` with a random per-session token; requests
  from other web pages or host names are refused. `install.sh` makes `.env` and the data folder
  readable by you only.
- Uninstalling: apt removals are dry-run first and the exact package list is shown; anything that
  would take essential/desktop packages with it, or more than 30 packages, is refused. Core snaps,
  the desktop's own apps and this app can't be removed. App data is moved to Trash;
  `snap remove` keeps a 31-day backup unless you also delete the data.
- **One administrator password per session.** When the app opens (or at the first uninstall/system
  clean-up, if you turn that off in Settings) `pkexec` asks for your password once and starts a small
  root helper (`disk_cleaner/privhelper.py`). It lives until you close the window (or press **Lock**),
  then exits. It does not run arbitrary commands: it only knows "remove apt package / snap / old snap
  revision / Flatpak", "apt clean / autoremove" and "delete a folder directly in /opt or a launcher
  in /usr/share/applications", and re-checks every request itself (names, protected packages, apt
  dry-run, no symlinks).
- Every action is logged to `~/.local/state/disk-cleaner/actions.log`.

## Where things are stored

| Path | Contents |
|---|---|
| `~/.local/share/disk-cleaner/scan.db` | The saved scan (SQLite) |
| `~/.local/share/disk-cleaner/hashes.db` | Duplicate-finder results and hash cache |
| `~/.local/share/disk-cleaner/settings.json` | Settings |
| `~/.local/share/disk-cleaner/ai/` | AI reports, request counter, "keep" list, size snapshot |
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
`watcher.py`, `service.py`, `apps.py` (installed software), `app.py`, AI Advisor in `disk_cleaner/ai/` (`config`, `budget`,
`gemini`, `tools`, `advisor`), UI in `disk_cleaner/static/`.
