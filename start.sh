#!/usr/bin/env bash
# start.sh — Activate the virtualenv and start the bot.
#
# Usage:
#   chmod +x start.sh
#   ./start.sh
#
# Environment variable overrides (examples):
#   IRC_SERVER=irc.libera.chat ./start.sh
#   IRC_CHANNELS="#news,#linux" NEWS_DEFAULT_COUNT=3 ./start.sh

set -e

VENV_DIR="venv"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# Make sure the virtualenv exists
if [ ! -d "$SCRIPT_DIR/$VENV_DIR" ]; then
    echo "ERROR: Virtual environment not found. Run ./setup.sh first."
    exit 1
fi

echo "==> Activating virtual environment..."
# shellcheck disable=SC1091
source "$SCRIPT_DIR/$VENV_DIR/bin/activate"

echo "==> Starting NewsBot..."
python "$SCRIPT_DIR/main.py"
