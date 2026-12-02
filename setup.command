#!/bin/bash
# Create the virtualenv and install dependencies.
set -euo pipefail
cd "$(dirname "$0")"

if ! command -v python3 >/dev/null 2>&1; then
    echo "python3 was not found. Install Python 3.9+ first (https://www.python.org/downloads/)."
    read -n 1 -s -r -p "Press any key to close..."
    exit 1
fi

echo "Creating virtualenv in .venv ..."
python3 -m venv .venv
.venv/bin/python -m pip install --quiet --upgrade pip
.venv/bin/python -m pip install --quiet -r requirements.txt

echo
echo "Done. Dependencies installed in .venv"
echo "Next: double-click run.command"
read -n 1 -s -r -p "Press any key to close..."
