"""Shared checks for provider URLs and private local files."""

import ipaddress
import os
import stat
from pathlib import Path
from urllib.parse import urlsplit


def validate_provider_url(url: str) -> None:
    parsed = urlsplit(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("Укажи URL провайдера с http:// или https://.")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("Учётные данные в URL провайдера запрещены.")
    if parsed.fragment or parsed.query or any(char.isspace() for char in url):
        raise ValueError("URL провайдера не должен содержать пробелы, query или fragment.")
    try:
        parsed.port
    except ValueError as exc:
        raise ValueError("Некорректный порт провайдера.") from exc
    host = parsed.hostname.lower()
    try:
        local = ipaddress.ip_address(host).is_loopback
    except ValueError:
        local = host == "localhost"
    if parsed.scheme == "http" and not local:
        raise ValueError("Для удалённого провайдера требуется HTTPS.")


def provider_api_key(backend: str, url: str) -> str:
    validate_provider_url(url)
    key = os.environ.get("KAKAPO_API_KEY")
    if not key and backend == "groq" and url.rstrip("/") == "https://api.groq.com/openai/v1":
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
