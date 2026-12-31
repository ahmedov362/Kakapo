"""File operations anchored to a trusted directory, without following symlinks."""

from __future__ import annotations

import json
import os
import stat
import sys
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

PROJECT_ROOT = Path(__file__).resolve().parent
DIRECTORY_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW


def termux_prefix() -> Path | None:
    """Accept an app-owned Termux prefix containing the running interpreter."""
    if not (os.environ.get("TERMUX_VERSION") or "/com.termux/" in sys.executable):
        return None
    prefix = Path(os.environ.get("PREFIX", ""))
    if not prefix.is_absolute() or ".." in prefix.parts:
        return None
    try:
        canonical = prefix.resolve(strict=True)
        if (
            not Path(sys.executable)
            .resolve(strict=True)
            .is_relative_to(canonical.parent)
        ):
            return None
        for directory in (canonical, canonical.parent):
            info = directory.stat()
            if (
                not stat.S_ISDIR(info.st_mode)
                or info.st_uid != os.getuid()
                or info.st_mode & 0o002
            ):
                return None
    except OSError:
        return None
    return prefix


def termux_storage_root(path: Path) -> Path:
    prefix = termux_prefix()
    if prefix:
        # Android's system-owned ancestors may be inaccessible. Check the
        # path below the app-owned files directory without resolving its suffix.
        for root in (prefix.parent, prefix.resolve().parent):
            if (
                path != root
                and path.is_relative_to(root)
                and ".." not in path.relative_to(root).parts
            ):
                return root
    return Path("/")


@contextmanager
def parent_directory(path: Path, *, root: Path = PROJECT_ROOT, create: bool = False):
    path, root = Path(path), Path(root)
    try:
        parts = path.relative_to(root).parts
    except ValueError:
        raise PermissionError("Путь вне доверенного каталога.") from None
    if not parts or ".." in parts:
        raise PermissionError("Недопустимый путь.")
    if (
        sys.platform == "darwin"
        and root == Path("/")
        and parts[0] in {"var", "tmp", "etc"}
    ):
        # Resolve only Apple's top-level aliases. Keep every suffix component
        # under the same descriptor-based checks, including the final name.
        canonical = Path("/private") / parts[0]
        try:
            target = Path(os.readlink(root / parts[0]))
        except OSError:
            pass
        else:
            if root / target == canonical:
                parts = ("private", *parts)
    fd = os.open(root, DIRECTORY_FLAGS)
    try:
        for part in parts[:-1]:
            if create:
                try:
                    os.mkdir(part, mode=0o700, dir_fd=fd)
                except FileExistsError:
                    pass
            child = os.open(part, DIRECTORY_FLAGS, dir_fd=fd)
            os.close(fd)
            fd = child
        yield fd, parts[-1]
    finally:
        os.close(fd)


def ensure_directory(path: Path, *, root: Path = PROJECT_ROOT) -> None:
    with parent_directory(path / ".directory", root=root, create=True) as (fd, _):
        info = os.fstat(fd)
        if info.st_uid != os.getuid():
            raise PermissionError("Каталог принадлежит другому пользователю.")
        os.fchmod(fd, 0o700)


def list_directory(path: Path, *, root: Path = PROJECT_ROOT) -> list[str]:
    with parent_directory(path / ".directory", root=root) as (fd, _):
        return os.listdir(fd)


def check_regular(info: os.stat_result) -> None:
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_nlink != 1
        or info.st_uid != os.getuid()
    ):
        raise PermissionError(
            "Требуется обычный файл текущего пользователя без ссылок."
        )


@contextmanager
def open_reader(path: Path, *, root: Path = PROJECT_ROOT):
    with parent_directory(path, root=root) as (directory, name):
        fd = os.open(
            name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory
        )
        with os.fdopen(fd, "rb") as handle:
            check_regular(os.fstat(handle.fileno()))
            yield handle


def read_text(path: Path, *, root: Path = PROJECT_ROOT, private: bool = False) -> str:
    with open_reader(path, root=root) as handle:
        if private:
            os.fchmod(handle.fileno(), 0o600)
        return handle.read().decode("utf-8")


@contextmanager
def private_writer(
    path: Path,
    *,
    root: Path = PROJECT_ROOT,
    binary: bool = False,
    overwrite: bool = True,
):
    """Atomically replace a regular file; never follow its final component."""
    with parent_directory(path, root=root, create=True) as (directory, name):
        try:
            check_regular(os.stat(name, dir_fd=directory, follow_symlinks=False))
        except FileNotFoundError:
            pass
        temporary = f".{name}.{uuid4().hex}.tmp"
        fd = os.open(
            temporary,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
            0o600,
            dir_fd=directory,
        )
        try:
            options = {} if binary else {"encoding": "utf-8", "newline": ""}
            with os.fdopen(fd, "wb" if binary else "w", **options) as handle:
                yield handle
            if overwrite:
                os.replace(temporary, name, src_dir_fd=directory, dst_dir_fd=directory)
            else:
                os.link(
                    temporary,
                    name,
                    src_dir_fd=directory,
                    dst_dir_fd=directory,
                    follow_symlinks=False,
                )
        finally:
            try:
                os.unlink(temporary, dir_fd=directory)
            except FileNotFoundError:
                pass


def atomic_write_json(path: Path, data, *, root: Path = PROJECT_ROOT) -> None:
    with private_writer(path, root=root) as handle:
        json.dump(data, handle, ensure_ascii=False, indent=2)


def remove_file(
    path: Path, *, root: Path = PROJECT_ROOT, missing_ok: bool = False
) -> None:
    try:
        with parent_directory(path, root=root) as (directory, name):
            os.unlink(name, dir_fd=directory)
    except FileNotFoundError:
        if not missing_ok:
            raise


def rename_file(source: Path, destination: Path, *, root: Path = PROJECT_ROOT) -> None:
    with parent_directory(source, root=root) as (source_fd, source_name):
        with parent_directory(destination, root=root) as (
            destination_fd,
            destination_name,
        ):
            os.rename(
                source_name,
                destination_name,
                src_dir_fd=source_fd,
                dst_dir_fd=destination_fd,
            )
