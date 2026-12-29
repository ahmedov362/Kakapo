#!/usr/bin/env bash
set -euo pipefail

if [[ "$EUID" -eq 0 ]]; then
  echo "Не запускай установщик от root или через sudo." >&2
  exit 1
fi

SCRIPT_PATH="${BASH_SOURCE[0]}"
if [[ "$SCRIPT_PATH" == */* ]]; then
  PROJECT_DIR="$(cd -- "${SCRIPT_PATH%/*}" && pwd -P)"
else
  PROJECT_DIR="$(pwd -P)"
fi

UV_BIN="${KAKAPO_UV_BIN:-$(command -v uv || true)}"
if [[ -z "$UV_BIN" ]]; then
  echo "Сначала установи uv и добавь его в PATH или укажи KAKAPO_UV_BIN=/полный/путь/uv." >&2
  exit 1
fi

# Use the platform interpreter in isolated mode; do not prepend user bins to PATH.
PYTHON_BIN=/usr/bin/python3
if [[ ! -x "$PYTHON_BIN" && ( -n "${TERMUX_VERSION:-}" || "${PREFIX:-}" == */com.termux/files/usr ) ]]; then
  PYTHON_BIN="${PREFIX:-/data/data/com.termux/files/usr}/bin/python3"
fi
exec "$PYTHON_BIN" -I -c '
import sys
sys.path.insert(0, sys.argv.pop(1))
from installer import main
raise SystemExit(main())
' "$PROJECT_DIR" --uv "$UV_BIN" "$@"
