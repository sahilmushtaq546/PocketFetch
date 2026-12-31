#!/bin/sh
# Start PocketFetch from a checkout on Linux, macOS or Android with Termux.
set -eu
cd "$(dirname "$0")"
for cmd in python3 ffmpeg ffprobe; do
    if ! command -v "$cmd" >/dev/null 2>&1; then
        echo "Missing $cmd. See the setup steps in README.md." >&2
        exit 1
    fi
done
python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else "Install Python 3.11 or newer.")'
if [ ! -x .venv/bin/python ]; then
    python3 -m venv .venv
fi
if ! cmp -s requirements.txt .venv/.installed-requirements; then
    .venv/bin/python -m pip install -r requirements.txt
    cp requirements.txt .venv/.installed-requirements
fi
if [ -n "${TERMUX_VERSION:-}" ] && [ "$#" = 0 ]; then
    set -- --no-browser
fi
exec .venv/bin/python app.py "$@"
