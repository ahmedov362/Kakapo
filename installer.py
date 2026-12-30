"""Unprivileged installation with descriptor-based config and launcher operations."""

from __future__ import annotations

import argparse
import os
import shlex
import stat
import subprocess
import sys
from pathlib import Path

import storage

PROJECT_DIR = Path(__file__).resolve().parent
MODES = ("lite", "full")


def is_termux() -> bool:
    return bool(os.environ.get("TERMUX_VERSION")) or "/com.termux/" in sys.executable


def _storage_root(path: Path) -> Path:
    return storage.termux_storage_root(path) if is_termux() else Path("/")


def select_mode(path: Path, requested: str | None) -> str:
    if requested:
        return requested
    try:
        saved = storage.read_text(path, root=_storage_root(path), private=True).strip()
    except FileNotFoundError:
        saved = ""
    default = saved if saved in MODES else ("lite" if is_termux() else "full")
    if sys.stdin.isatty() and sys.stdout.isatty():
        labels = "Lite [1], Full 2" if default == "lite" else "Lite 1, Full [2]"
        choice = input(f"Лёгкие таблицы или pandas? {labels}: ").strip().lower()
        if choice:
            if choice not in {"1", "2", *MODES}:
                raise ValueError("Выбери 1 (Lite) или 2 (Full).")
            return {"1": "lite", "2": "full"}.get(choice, choice)
    return default


def trusted_uv(path: Path) -> Path:
    if not path.is_absolute():
        raise ValueError("Укажи абсолютный путь к uv в PATH или KAKAPO_UV_BIN.")
    resolved = path.resolve(strict=True)
    info = resolved.stat()
    if not stat.S_ISREG(info.st_mode) or not os.access(resolved, os.X_OK):
        raise ValueError("uv должен быть обычным исполняемым файлом.")
    prefix = storage.termux_prefix() if is_termux() else None
    boundary = prefix.resolve() if prefix else None
    if boundary is not None and not resolved.is_relative_to(boundary):
        boundary = None
    root_uid = 0 if boundary is not None else Path("/").stat().st_uid
    for candidate in (resolved, *resolved.parents):
        metadata = candidate.stat()
        if metadata.st_uid not in {0, root_uid, os.getuid()}:
            raise PermissionError(
                "uv или его каталог принадлежит другому пользователю."
            )
        writable = metadata.st_mode & 0o022
        sticky_root = (
            stat.S_ISDIR(metadata.st_mode)
            and metadata.st_uid in {0, root_uid}
            and metadata.st_mode & stat.S_ISVTX
        )
        if writable and not sticky_root:
            raise PermissionError(
                "uv или его каталог доступен другим пользователям для записи."
            )
        if candidate == boundary:
            break
    return resolved


def secure_existing_config(path: Path) -> bool:
    root = _storage_root(path)
    storage.ensure_directory(path.parent, root=root)
    try:
        with storage.open_reader(path, root=root) as handle:
            os.fchmod(handle.fileno(), 0o600)
    except FileNotFoundError:
        return False
    return True


def install_launcher(path: Path, uv: Path, mode: str = "full") -> None:
    root = _storage_root(path)
    storage.ensure_directory(path.parent, root=root)
    bash = Path(sys.executable).parent / "bash" if is_termux() else Path("/bin/bash")
    group_flag = " --no-default-groups" if mode == "lite" else ""
    with storage.private_writer(path, root=root) as handle:
        os.fchmod(handle.fileno(), 0o700)
        handle.write(
            f"#!{bash}\nset -euo pipefail\n"
            f"cd -- {shlex.quote(str(PROJECT_DIR))}\n"
            f"export KAKAPO_INSTALL_MODE={mode}\n"
            f'exec {shlex.quote(str(uv))} run --locked{group_flag} python main.py "$@"\n'
        )


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Установка Kakapo без sudo")
    parser.add_argument("--uv", type=Path, required=True)
    parser.add_argument("--no-run", action="store_true")
    modes = parser.add_mutually_exclusive_group()
    for mode in MODES:
        modes.add_argument(f"--{mode}", dest="mode", action="store_const", const=mode)
    args = parser.parse_args(argv)
    if os.geteuid() == 0:
        print("Не запускай установщик от root или через sudo.", file=sys.stderr)
        return 1
    try:
        uv = trusted_uv(args.uv)
        home = Path.home()
        config = (
            Path(os.environ.get("XDG_CONFIG_HOME", str(home / ".config")))
            / "kakapo/env"
        )
        if secure_existing_config(config):
            print(f"Использую сохранённые настройки {config}")
        mode_path = config.with_name("install-mode")
        mode = select_mode(mode_path, args.mode)
        sync = [str(uv), "sync", "--locked"]
        if mode == "lite":
            sync.append("--no-default-groups")
        subprocess.run(sync, cwd=PROJECT_DIR, check=True)
        launcher = home / ".local/bin/kakapo"
        install_launcher(launcher, uv, mode)
        with storage.private_writer(mode_path, root=_storage_root(mode_path)) as handle:
            handle.write(mode + "\n")
        print(
            f"Режим установки: {mode}. Для переключения: bash install.sh --lite или --full."
        )
        if str(launcher.parent) not in os.environ.get("PATH", "").split(os.pathsep):
            print(
                f'Для команды kakapo добавь в настройки оболочки: export PATH="{launcher.parent}:$PATH"'
            )
        print(f"Запуск: {launcher}")
        print(
            "Ollama, модель и ImageMagick устанавливаются и запускаются отдельно. См. README."
        )
        if not args.no_run:
            return subprocess.run([str(launcher)], check=False).returncode
        return 0
    except (OSError, ValueError, EOFError, subprocess.CalledProcessError) as exc:
        print(f"Установка остановлена: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
