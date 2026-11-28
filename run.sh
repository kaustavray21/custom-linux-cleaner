#!/usr/bin/env bash
# Start the Disk Cleaner desktop window (uses the system Python, which has GTK + WebKit).
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
export PYTHONPATH="$HERE${PYTHONPATH:+:$PYTHONPATH}"
exec /usr/bin/python3 -m disk_cleaner "$@"
