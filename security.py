"""Shared checks for provider URLs and private local files."""

import ipaddress
import os
import shlex
import stat
from pathlib import Path
from urllib.parse import urlsplit

import storage

CONFIG_KEYS = frozenset(
    {
        "KAKAPO_BACKEND",
        "KAKAPO_MODEL",
        "KAKAPO_BASE_URL",
        "KAKAPO_API_KEY",
        "GROQ_API_KEY",
        "KAKAPO_SETUP_REQUIRED",
        "KAKAPO_SHARE_PROFILE",
    }
)


def local_endpoint(url: str) -> bool:
    host = None
    try:
        host = urlsplit(url if "://" in url else "http://" + url).hostname
        return ipaddress.ip_address(host or "").is_loopback
    except ValueError:
        return host == "localhost"


def profile_allowed(backend: str, url: str) -> bool:
    if os.environ.get("KAKAPO_SHARE_PROFILE") == "1":
        return True
    endpoint = (
        os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434")
        if backend == "ollama"
        else url
    )
    return local_endpoint(endpoint)


def _config_root(path: Path) -> Path:
    return storage.termux_storage_root(path)


def load_provider_config(path: Path) -> dict[str, str]:
    with storage.parent_directory(path, root=_config_root(path)) as (directory, name):
        parent = os.fstat(directory)
        if parent.st_uid != os.getuid() or stat.S_IMODE(parent.st_mode) & 0o077:
            raise PermissionError(
                "Каталог настроек должен принадлежать вам и иметь права 0700."
            )
        fd = os.open(
            name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory
        )
        with os.fdopen(fd, encoding="utf-8") as handle:
            info = os.fstat(handle.fileno())
            storage.check_regular(info)
            if stat.S_IMODE(info.st_mode) & 0o077:
                raise PermissionError("Файл настроек должен иметь права 0600.")
            lines = handle.read().splitlines()
    values = {}
    for line in lines:
        parts = shlex.split(line, comments=True)
        if not parts:
            continue
        if len(parts) != 2 or parts[0] != "export" or "=" not in parts[1]:
            raise ValueError("Настройки должны содержать только export ИМЯ=значение.")
        key, value = parts[1].split("=", 1)
        if key not in CONFIG_KEYS:
            raise ValueError("Неизвестный параметр в настройках.")
        values[key] = value
    return values


def save_provider_config(path: Path, values: dict[str, str]) -> None:
    if values.keys() - CONFIG_KEYS:
        raise ValueError("Неизвестный параметр в настройках.")
    root = _config_root(path)
    storage.ensure_directory(path.parent, root=root)
    with storage.private_writer(path, root=root) as handle:
        handle.write(
            "".join(
                f"export {key}={shlex.quote(value)}\n" for key, value in values.items()
            )
        )


def validate_provider_url(url: str) -> None:
    parsed = urlsplit(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("Укажи URL провайдера с http:// или https://.")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("Учётные данные в URL провайдера запрещены.")
    if parsed.fragment or parsed.query or any(char.isspace() for char in url):
        raise ValueError(
            "URL провайдера не должен содержать пробелы, query или fragment."
        )
    try:
        port = parsed.port
        if port == 0:
            raise ValueError
    except ValueError as exc:
        raise ValueError("Некорректный порт провайдера.") from exc
    host = parsed.hostname.lower()
    try:
        local = ipaddress.ip_address(host).is_loopback
    except ValueError:
        local = host == "localhost"
    if parsed.scheme == "http" and not local:
        raise ValueError("Для удалённого провайдера требуется HTTPS.")


def ollama_endpoint() -> str:
    raw = os.environ.get("OLLAMA_HOST") or "http://127.0.0.1:11434"
    explicit_scheme = "://" in raw
    if not explicit_scheme:
        if raw.startswith(":") and raw[1:].isdigit():
            raw = "127.0.0.1" + raw
        raw = "http://" + raw
    validate_provider_url(raw)
    parsed = urlsplit(raw)
    host = parsed.hostname
    if ":" in host:
        host = f"[{host}]"
    default_port = (
        (443 if parsed.scheme == "https" else 80) if explicit_scheme else 11434
    )
    port = parsed.port or default_port
    path = parsed.path.rstrip("/")
    return f"{parsed.scheme}://{host}:{port}{path}"


def provider_api_key(backend: str, url: str) -> str:
    validate_provider_url(url)
    key = os.environ.get("KAKAPO_API_KEY")
    if (
        not key
        and backend == "groq"
        and url.rstrip("/") == "https://api.groq.com/openai/v1"
    ):
        key = os.environ.get("GROQ_API_KEY")
    return key or ""


def prepare_private_file(path: Path) -> None:
    """Create a private file before use; refuse symlinks and special files."""
    fd = os.open(path, os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError("История должна быть обычным файлом.")
        os.fchmod(fd, 0o600)
    finally:
        os.close(fd)
