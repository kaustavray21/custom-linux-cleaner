#!/usr/bin/env bash
# Installs Disk Cleaner for the current user (no sudo needed):
#   - background scan service (systemd user timer, every 24 h by default)
#   - app menu launcher (added in the next step)
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PY=/usr/bin/python3
[ -x "$PY" ] || PY="$(command -v python3)"

cd "$HERE"
echo "Installing background scan service…"
"$PY" -c "from disk_cleaner import service; from disk_cleaner.cli import load_settings; s = load_settings(); print(service.install(s['interval_hours'], s['auto_scan']))"
systemctl --user list-timers disk-cleaner-scan.timer --no-pager || true
echo "Done. Check the service log with: journalctl --user -u disk-cleaner-scan.service"
