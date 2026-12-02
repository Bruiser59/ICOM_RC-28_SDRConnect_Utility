#!/bin/bash
# Remove the LaunchAgent installed by install-autostart.command.
set -euo pipefail
LABEL="com.rc28.sdrconnect"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"

launchctl bootout "gui/$UID/$LABEL" 2>/dev/null || true
rm -f "$PLIST"

echo "Removed $LABEL."
read -n 1 -s -r -p "Press any key to close..."
