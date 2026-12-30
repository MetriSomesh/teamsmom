#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"

reset_term() {
  printf '\033[?1000l\033[?1002l\033[?1003l\033[?1006l\033[?1004l\033[?25h\033[?1049l' >/dev/tty 2>/dev/null || true
}
trap reset_term EXIT

if [ -x ".venv/bin/python" ]; then
  .venv/bin/python -m teamsmom "$@"
else
  python3 -m teamsmom "$@"
fi
