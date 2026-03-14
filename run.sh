#!/bin/bash
set -e

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VENV="$DIR/.venv"

echo "=== AEMO NEM Explorer ==="
echo

# Check Python 3 is available
if ! command -v python3 &>/dev/null; then
    echo "Python 3 not found. Install it with:"
    echo "  Ubuntu/Debian:  sudo apt install python3 python3-venv"
    echo "  Fedora/RHEL:    sudo dnf install python3"
    echo "  Arch:           sudo pacman -S python"
    exit 1
fi

# Check python3-venv is available (common missing piece on Ubuntu)
if ! python3 -c "import venv" &>/dev/null; then
    echo "Python venv module not found. Install it with:"
    echo "  sudo apt install python3-venv"
    exit 1
fi

# Create venv on first run
if [ ! -f "$VENV/bin/activate" ]; then
    echo "Setting up for the first time - this takes about a minute..."
    python3 -m venv "$VENV"
    source "$VENV/bin/activate"
    pip install --quiet -r "$DIR/requirements.txt"
    echo "Setup complete."
    echo
else
    source "$VENV/bin/activate"
fi

echo "Starting dashboard - opening in your browser..."
echo "Press Ctrl+C to stop."
echo

streamlit run "$DIR/aemo_dashboard.py" --server.headless false --browser.gatherUsageStats false
