#!/bin/bash
# Install a per-user LaunchAgent so the bridge starts at login.
set -euo pipefail
cd "$(dirname "$0")"
ROOT="$(pwd)"
PY="$ROOT/.venv/bin/python"
LABEL="com.rc28.sdrconnect"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"

if [ ! -x "$PY" ]; then
    echo "Run setup.command first (the virtualenv is missing)."
    read -n 1 -s -r -p "Press any key to close..."
    exit 1
fi

mkdir -p "$HOME/Library/LaunchAgents" "$HOME/Library/Logs"
cat > "$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key>
    <string>$LABEL</string>
    <key>ProgramArguments</key>
    <array>
        <string>$PY</string>
        <string>-m</string>
        <string>rc28</string>
    </array>
    <key>WorkingDirectory</key>
    <string>$ROOT</string>
    <key>RunAtLoad</key>
    <true/>
    <key>KeepAlive</key>
    <true/>
    <key>ProcessType</key>
    <string>Interactive</string>
    <key>StandardOutPath</key>
    <string>$HOME/Library/Logs/rc28-sdrconnect.log</string>
    <key>StandardErrorPath</key>
    <string>$HOME/Library/Logs/rc28-sdrconnect.log</string>
</dict>
</plist>
EOF

launchctl bootout "gui/$UID/$LABEL" 2>/dev/null || true
launchctl bootstrap "gui/$UID" "$PLIST"
launchctl enable "gui/$UID/$LABEL"

echo "Installed and started: $LABEL"
echo "Log:    $HOME/Library/Logs/rc28-sdrconnect.log"
echo
echo "macOS may require permission for the background Python process:"
echo "System Settings > Privacy & Security > Input Monitoring -> add"
echo "  $PY"
read -n 1 -s -r -p "Press any key to close..."
