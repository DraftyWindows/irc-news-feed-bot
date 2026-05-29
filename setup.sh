#!/usr/bin/env bash
# setup.sh — Create the virtualenv and install all dependencies.
#
# A virtualenv is like a clean, isolated workspace for Python packages.
# Imagine each project has its own toolbox — dependencies installed here
# won't interfere with other Python projects on your system.
#
# Usage:
#   chmod +x setup.sh
#   ./setup.sh

set -e  # Exit immediately if any command fails

VENV_DIR="venv"
PYTHON="${PYTHON:-python3}"

echo "==> Checking Python..."
$PYTHON --version

echo "==> Creating virtual environment in ./$VENV_DIR ..."
$PYTHON -m venv "$VENV_DIR"

echo "==> Activating virtual environment..."
# shellcheck disable=SC1091
source "$VENV_DIR/bin/activate"

echo "==> Upgrading pip..."
pip install --upgrade pip

echo "==> Installing dependencies from requirements.txt..."
pip install -r requirements.txt

echo ""
echo "✅  Setup complete!"
echo ""
echo "To run the bot:"
echo "  1. Edit config.py with your IRC server and channel settings"
echo "  2. Activate the virtualenv:  source venv/bin/activate"
echo "  3. Start the bot:            python main.py"
echo ""
echo "Or set environment variables to override config without editing files:"
echo "  IRC_SERVER=irc.libera.chat IRC_CHANNELS='#news' python main.py"
