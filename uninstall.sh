#!/usr/bin/env bash
# Removes the background service and launcher. Your saved scans stay in
# ~/.local/share/disk-cleaner (delete that folder to remove them too).
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$HERE"
/usr/bin/python3 -c "from disk_cleaner import service; service.uninstall()"
rm -f "${XDG_DATA_HOME:-$HOME/.local/share}/applications/disk-cleaner.desktop"
echo "Disk Cleaner service and launcher removed."
