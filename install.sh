#!/usr/bin/env bash
set -euo pipefail

PROJECT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
CONFIG_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/kakapo"
CONFIG_FILE="$CONFIG_DIR/env"
BIN_DIR="$HOME/.local/bin"
LAUNCHER="$BIN_DIR/kakapo"
OLLAMA_MODEL="qwen3:8b"

case "${1:-}" in
  ""|--no-run) ;;
  *) echo "Использование: ./install.sh [--no-run]"; exit 2 ;;
esac

as_root() {
  if [[ "$EUID" -eq 0 ]]; then
    "$@"
  else
    sudo "$@"
  fi
}

install_imagemagick() {
  echo "ImageMagick не найден. Устанавливаю..."

  if command -v apt-get >/dev/null 2>&1; then
    as_root apt-get update
    as_root apt-get install -y imagemagick
  elif command -v dnf >/dev/null 2>&1; then
    as_root dnf install -y ImageMagick
  elif command -v yum >/dev/null 2>&1; then
    as_root yum install -y ImageMagick
  elif command -v pacman >/dev/null 2>&1; then
    as_root pacman -S --needed imagemagick
  elif command -v zypper >/dev/null 2>&1; then
    as_root zypper install -y ImageMagick
  elif command -v apk >/dev/null 2>&1; then
    as_root apk add --no-cache imagemagick
  else
    echo "Не найден поддерживаемый пакетный менеджер." >&2
    echo "Установи ImageMagick вручную и повтори запуск." >&2
    exit 1
  fi
}

if ! command -v magick >/dev/null 2>&1 &&
  ! command -v convert >/dev/null 2>&1; then
  install_imagemagick
fi

case ":$PATH:" in
  *":$BIN_DIR:"*) ;;
  *) echo "Для команды kakapo добавь в настройки оболочки: export PATH=\"$BIN_DIR:\$PATH\"" ;;
esac
export PATH="$BIN_DIR:$PATH"

if ! command -v uv >/dev/null 2>&1; then
  echo "Сначала установи uv через пакетный менеджер или проверенный дистрибутив." >&2
  exit 1
fi

UV_BIN="$(command -v uv)"

cd "$PROJECT_DIR"
"$UV_BIN" sync --locked
if [[ -L "$CONFIG_DIR" || -L "$CONFIG_FILE" ]]; then
  echo "Каталог настроек и файл конфигурации не должны быть симлинками." >&2
  exit 1
fi
if [[ -e "$CONFIG_FILE" ]]; then
  if [[ ! -f "$CONFIG_FILE" || ! -O "$CONFIG_FILE" || ! -O "$CONFIG_DIR" ]]; then
    echo "Настройки должны быть обычным файлом текущего пользователя." >&2
    exit 1
  fi
  chmod 700 "$CONFIG_DIR"
  chmod 600 "$CONFIG_FILE"
  echo "Использую сохранённые настройки $CONFIG_FILE"
else
  echo "Выбор провайдера"
  echo "1. Ollama (локально, модель $OLLAMA_MODEL)"
  echo "2. Groq"

  while true; do
    if ! read -rp "Выбор: " CHOICE; then
      echo "Установка отменена: выбор провайдера не получен." >&2
      exit 1
    fi

    case "$CHOICE" in
    1)
      KAKAPO_BACKEND=ollama
      break
      ;;
    2)
      KAKAPO_BACKEND=groq
      break
      ;;
    *)
      echo "Можно ввести только 1 или 2."
      ;;
    esac
  done

  if [[ "$KAKAPO_BACKEND" == "ollama" ]]; then
    command -v ollama >/dev/null 2>&1 || {
      echo "Сначала установи Ollama через пакетный менеджер или проверенный дистрибутив." >&2
      exit 1
    }

    command -v systemctl >/dev/null 2>&1 || {
      echo "Автоматический запуск Ollama требует systemd." >&2
      echo "Без systemd используй ручной запуск из README." >&2
      exit 1
    }

    as_root systemctl enable --now ollama
    echo "Модель $OLLAMA_MODEL требует несколько ГБ места и загрузки по сети."
    ollama pull "$OLLAMA_MODEL"
  fi

  mkdir -p "$CONFIG_DIR" "$BIN_DIR"
  chmod 700 "$CONFIG_DIR"
  umask 077

  "$UV_BIN" run --locked python -c '
from pathlib import Path
import sys
from security import save_provider_config
values = {"KAKAPO_BACKEND": sys.argv[2]}
if sys.argv[2] == "ollama":
    values["KAKAPO_MODEL"] = sys.argv[3]
save_provider_config(Path(sys.argv[1]), values)
' "$CONFIG_FILE" "$KAKAPO_BACKEND" "$OLLAMA_MODEL"

fi
mkdir -p "$BIN_DIR"

{
  printf '%s\n' '#!/usr/bin/env bash' 'set -euo pipefail'
  printf 'cd %q\n' "$PROJECT_DIR"
  printf 'exec %q run --locked python main.py "$@"\n' "$UV_BIN"
} >"$LAUNCHER"

chmod 700 "$LAUNCHER"

echo "Запуск: $LAUNCHER"
if [[ "${1:-}" != --no-run ]]; then "$LAUNCHER"; fi
