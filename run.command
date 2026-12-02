#!/bin/bash
# Launch the RC-28 -> SDRconnect bridge.
cd "$(dirname "$0")"

if [ ! -x .venv/bin/python ]; then
    echo "First run: installing dependencies..."
    python3 -m venv .venv || { echo "python3 not found. Install Python 3.9+ first."; read -n 1 -s -r -p "Press any key to close..."; exit 1; }
    .venv/bin/python -m pip install --quiet --upgrade pip
    .venv/bin/python -m pip install --quiet -r requirements.txt || { echo "Dependency install failed."; read -n 1 -s -r -p "Press any key to close..."; exit 1; }
fi

.venv/bin/python -m rc28 "$@"
status=$?

if [ "$status" -ne 0 ]; then
    echo
    echo "rc28 exited with status $status."
    read -n 1 -s -r -p "Press any key to close..."
fi
exit "$status"
