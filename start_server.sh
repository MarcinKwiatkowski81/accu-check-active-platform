#!/usr/bin/env bash
# Start the Accu-Chek dashboard on http://localhost:5050
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

# Install dependencies if not already present
if ! python3 -c "import flask, usb" 2>/dev/null; then
    echo "Installing dependencies..."
    pip3 install -r requirements.txt
fi

echo "Starting Accu-Chek Dashboard on http://0.0.0.0:5050"
python3 server.py
