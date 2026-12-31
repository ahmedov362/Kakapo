"""Constrain installed-app OAuth configuration to Google's endpoints."""

from __future__ import annotations

import json
import os
import shlex
from pathlib import Path
from typing import Any

import storage

GOOGLE_AUTH_URI = "https://accounts.google.com/o/oauth2/auth"
GOOGLE_TOKEN_URI = "https://oauth2.googleapis.com/token"
YOUTUBE_SETUP_URL = "https://kakapo-agent.github.io/Kakapo/youtube-setup.html"
OAUTH_BROWSER_NOTICE = "YouTube OAuth: "
MAX_CLIENT_JSON_BYTES = 64 * 1024


def download_directories() -> tuple[Path, ...]:
    home = Path.home()
    config_home = Path(os.environ.get("XDG_CONFIG_HOME") or home / ".config")
    try:
        entries = (
            (config_home / "user-dirs.dirs").read_text(encoding="utf-8").splitlines()
        )
    except (OSError, UnicodeError):
        entries = []
    for entry in entries:
        key, _, value = entry.partition("=")
        if key.strip() != "XDG_DOWNLOAD_DIR":
            continue
        try:
            fields = shlex.split(value, comments=True)
        except ValueError:
            break
        if len(fields) != 1:
            break
        path = fields[0]
        if path.startswith("$HOME/"):
            path = str(home / path.removeprefix("$HOME/"))
        folder = Path(path)
        if folder.is_absolute() and folder != home and folder != Path("/"):
            return (folder,)
        break
    return (home / "Downloads", home / "Загрузки")


def import_downloaded_client(
    destination: Path, *, root: Path
) -> tuple[bool, list[str]]:
    """Copy the only suitable Desktop client, returning candidate paths."""
    try:
        destination.lstat()
    except FileNotFoundError:
        pass
    else:
        return False, []

    names = []
    client = None
    for folder in download_directories():
        source_root = storage.termux_storage_root(folder)
        try:
            entries = storage.list_directory(folder, root=source_root)
        except FileNotFoundError:
            continue
        for name in sorted(entries):
            if not (name.startswith("client_secret") and name.endswith(".json")):
                continue
            try:
                with storage.open_reader(folder / name, root=source_root) as source:
                    data = source.read(MAX_CLIENT_JSON_BYTES + 1)
                if len(data) > MAX_CLIENT_JSON_BYTES:
                    continue
                canonical_google_client_config(json.loads(data))
            except (OSError, ValueError, RecursionError):
                continue
            names.append(str(folder / name))
            client = data if len(names) == 1 else None
    if client is None:
        return False, names
    with storage.private_writer(
        destination, root=root, binary=True, overwrite=False
    ) as target:
        target.write(client)
    return True, names


def canonical_google_client_config(value: Any) -> dict[str, dict[str, Any]]:
    """Return a Desktop client config with fixed Google authorization endpoints."""
    if not isinstance(value, dict) or not isinstance(value.get("installed"), dict):
        raise ValueError("Ожидается конфигурация OAuth-клиента типа Desktop.")
    installed = value["installed"]
    if (
        not isinstance(installed.get("client_id"), str)
        or not installed["client_id"]
        or not isinstance(installed.get("client_secret"), str)
        or not installed["client_secret"]
    ):
        raise ValueError(
            "В OAuth-конфигурации отсутствует client_id или client_secret."
        )
    result = dict(installed)
    result["auth_uri"] = GOOGLE_AUTH_URI
    result["token_uri"] = GOOGLE_TOKEN_URI
    return {"installed": result}
