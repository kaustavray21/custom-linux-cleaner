#!/usr/bin/env bash
# Installs Disk Cleaner for the current user (no sudo needed):
#   - background scan service (systemd user timer, every 24 h by default)
#   - app menu launcher with icon
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PY=/usr/bin/python3
[ -x "$PY" ] || PY="$(command -v python3)"

cd "$HERE"
# Keep the API key and the saved scans readable by you only.
if [ -f .env ]; then chmod 600 .env; fi
DATA="${XDG_DATA_HOME:-$HOME/.local/share}/disk-cleaner"
mkdir -p "$DATA"
chmod 700 "$DATA"
echo "Installing background scan service…"
"$PY" -c "from disk_cleaner import service; from disk_cleaner.cli import load_settings; s = load_settings(); print(service.install(s['interval_hours'], s['auto_scan']))"
systemctl --user list-timers disk-cleaner-scan.timer --no-pager || true
echo "Done. Check the service log with: journalctl --user -u disk-cleaner-scan.service"

echo "Installing app menu launcher…"
APPS="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
mkdir -p "$APPS"
cat > "$APPS/disk-cleaner.desktop" <<DESKTOP
[Desktop Entry]
Type=Application
Name=Disk Cleaner
Comment=See what is using disk space and clean it up safely
Exec="$HERE/run.sh"
Icon=$HERE/packaging/disk-cleaner.svg
Terminal=false
Categories=System;Filesystem;
Keywords=disk;space;cleaner;duplicates;storage;
StartupWMClass=disk-cleaner
DESKTOP
update-desktop-database "$APPS" 2>/dev/null || true
echo "Launcher installed: search for 'Disk Cleaner' in the app menu."
