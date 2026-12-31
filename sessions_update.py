#!/usr/bin/env python3
"""sessions_update.py — управление сессиями Kakapo.

CLI:
    python3 sessions_update.py touch "<query>" [file1 file2 ...]
    python3 sessions_update.py end
    python3 sessions_update.py status
"""

import json
import sys
from datetime import datetime
from pathlib import Path

import storage

BASE_DIR = Path(__file__).resolve().parent
SESSIONS_DIR = BASE_DIR / "out" / ".sessions"
CURRENT = SESSIONS_DIR / "current.json"
HISTORY = SESSIONS_DIR / "history.json"


def _now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _load_json(path: Path, default):
    try:
        value = json.loads(storage.read_text(path, root=BASE_DIR, private=True))
        return value if isinstance(value, type(default)) else default
    except (FileNotFoundError, ValueError, RecursionError):
        return default


def atomic_write_json(path: Path, data) -> None:
    storage.atomic_write_json(path, data, root=BASE_DIR)


def touch(query: str, files: list[str] | None = None) -> None:
    now = _now_iso()
    today = now[:10]
    cur = _load_json(CURRENT, {})

    # Если сессия от прошлого дня — переносим её в history.json
    started_at = cur.get("started_at") if isinstance(cur, dict) else None
    if cur and (not isinstance(started_at, str) or started_at[:10] != today):
        end()
        cur = {}

    if not cur:
        cur = {
            "session_id": now,
            "started_at": now,
            "last_query": query,
            "last_result_files": files or [],
        }
    else:
        cur["last_query"] = query
        if files:
            cur["last_result_files"] = files
        cur["updated_at"] = now

    atomic_write_json(CURRENT, cur)


def end() -> None:
    cur = _load_json(CURRENT, {})
    if not isinstance(cur, dict) or not cur:
        return
    cur["ended_at"] = _now_iso()
    history = _load_json(HISTORY, [])
    if not isinstance(history, list):
        history = []
    history.append(cur)
    atomic_write_json(HISTORY, history)
    storage.remove_file(CURRENT, root=BASE_DIR, missing_ok=True)


def status() -> None:
    cur = _load_json(CURRENT, {})
    history = _load_json(HISTORY, [])
    print(f"Активная сессия: {cur.get('session_id', 'нет')}")
    print(f"Последний запрос: {cur.get('last_query', '-')}")
    print(f"Завершённых сессий в архиве: {len(history)}")


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    if cmd == "touch" and len(sys.argv) >= 3:
        touch(sys.argv[2], sys.argv[3:])
    elif cmd == "end":
        end()
    else:
        status()
