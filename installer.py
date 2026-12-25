"""Unprivileged installation with descriptor-based config and launcher operations."""

import argparse
import os
import shlex
import stat
import subprocess
import sys
from pathlib import Path

import storage

PROJECT_DIR = Path(__file__).resolve().parent


def trusted_uv(path: Path) -> Path:
    if not path.is_absolute():
        raise ValueError("Укажи абсолютный путь к uv в PATH или KAKAPO_UV_BIN.")
    resolved = path.resolve(strict=True)
    info = resolved.stat()
    if not stat.S_ISREG(info.st_mode) or not os.access(resolved, os.X_OK):
        raise ValueError("uv должен быть обычным исполняемым файлом.")
    root_uid = Path("/").stat().st_uid
    for candidate in (resolved, *resolved.parents):
        metadata = candidate.stat()
        if metadata.st_uid not in {0, root_uid, os.getuid()}:
            raise PermissionError("uv или его каталог принадлежит другому пользователю.")
        writable = metadata.st_mode & 0o022
        sticky_root = (stat.S_ISDIR(metadata.st_mode) and metadata.st_uid in {0, root_uid}
                       and metadata.st_mode & stat.S_ISVTX)
        if writable and not sticky_root:
            raise PermissionError("uv или его каталог доступен другим пользователям для записи.")
    return resolved


def secure_existing_config(path: Path) -> bool:
    storage.ensure_directory(path.parent, root=Path("/"))
    try:
        with storage.open_reader(path, root=Path("/")) as handle:
            os.fchmod(handle.fileno(), 0o600)
    except FileNotFoundError:
        return False
    return True


def install_launcher(path: Path, uv: Path) -> None:
    storage.ensure_directory(path.parent, root=Path("/"))
    with storage.private_writer(path, root=Path("/")) as handle:
        os.fchmod(handle.fileno(), 0o700)
        handle.write(
            "#!/bin/bash\nset -euo pipefail\n"
            f"cd -- {shlex.quote(str(PROJECT_DIR))}\n"
            f"exec {shlex.quote(str(uv))} run --locked python main.py \"$@\"\n"
        )


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Установка Kakapo без sudo")
    parser.add_argument("--uv", type=Path, required=True)
    parser.add_argument("--no-run", action="store_true")
    args = parser.parse_args(argv)
    if os.geteuid() == 0:
        print("Не запускай установщик от root или через sudo.", file=sys.stderr)
        return 1
    try:
        uv = trusted_uv(args.uv)
        home = Path.home()
        config = Path(os.environ.get("XDG_CONFIG_HOME", str(home / ".config"))) / "kakapo/env"
        if secure_existing_config(config):
            print(f"Использую сохранённые настройки {config}")
        subprocess.run([str(uv), "sync", "--locked"], cwd=PROJECT_DIR, check=True)
        launcher = home / ".local/bin/kakapo"
        install_launcher(launcher, uv)
        if str(launcher.parent) not in os.environ.get("PATH", "").split(os.pathsep):
            print(f"Для команды kakapo добавь в настройки оболочки: export PATH=\"{launcher.parent}:$PATH\"")
        print(f"Запуск: {launcher}")
        print("Ollama, модель и ImageMagick устанавливаются и запускаются отдельно. См. README.")
        if not args.no_run:
            return subprocess.run([str(launcher)], check=False).returncode
        return 0
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        print(f"Установка остановлена: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
