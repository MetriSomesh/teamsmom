#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"

echo "================================================"
echo "  TeamsMoM macOS Setup (Apple Silicon M2)"
echo "================================================"
echo ""

if ! command -v brew >/dev/null 2>&1; then
  echo "[WARN] Homebrew not found. Install it from https://brew.sh for easy ffmpeg/BlackHole setup."
fi

if command -v python3 >/dev/null 2>&1; then
  echo "[OK] Found $(python3 --version)"
else
  echo "[ERROR] python3 not found. Run: brew install python@3.11"
  exit 1
fi

if command -v ffmpeg >/dev/null 2>&1; then
  echo "[OK] Found FFmpeg"
else
  echo "[WARN] FFmpeg not found. Install it with: brew install ffmpeg"
fi

if command -v agy >/dev/null 2>&1 || [ -x "$HOME/.gemini/bin/agy" ]; then
  echo "[OK] Found Antigravity CLI (agy)"
else
  echo "[WARN] Antigravity CLI (agy) not found yet. Install from https://antigravity.google and run: agy login"
fi

if command -v brew >/dev/null 2>&1; then
  if brew list --cask blackhole-2ch >/dev/null 2>&1; then
    echo "[OK] Found BlackHole 2ch (virtual loopback for Teams audio)"
  else
    echo ""
    echo "[INFO] BlackHole 2ch is required to capture system Teams audio on macOS."
    echo "       Install with: brew install blackhole-2ch"
    echo "       Then open 'Audio MIDI Setup' -> '+' -> Create Multi-Output Device"
    echo "       checking both your Headphones/Speakers and BlackHole 2ch."
  fi
fi

if [ ! -x ".venv/bin/python" ]; then
  echo ""
  echo "Creating virtual environment in .venv ..."
  python3 -m venv .venv
fi

echo ""
echo "Upgrading pip and installing dependencies ..."
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install -e .

if [ ! -f "config.json" ]; then
  cp config.example.json config.json
  echo "[OK] Created config.json (Low CPU Antigravity Audio mode default)"
fi

chmod +x teamsmom.sh setup.sh

echo ""
echo "[DONE] TeamsMoM macOS is ready."
echo "Run ./teamsmom.sh to launch."
echo "On first run, grant Terminal Microphone permission when macOS asks."
echo "Press S inside TeamsMoM to add your name, aliases, team glossary, and output folder."
echo "Press D inside TeamsMoM to pick your Mic + BlackHole 2ch and run Test Devices."
