#!/usr/bin/env python3
"""sessions_update.py — управление сессиями Kakapo.

CLI:
    python3 sessions_update.py touch "<query>" [file1 file2 ...]
    python3 sessions_update.py end
    python3 sessions_update.py status
"""
import json
import os
import sys
import tempfile
from datetime import datetime
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
SESSIONS_DIR = BASE_DIR / "out" / ".sessions"
CURRENT = SESSIONS_DIR / "current.json"
HISTORY = SESSIONS_DIR / "history.json"


def _now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _load_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def _atomic_write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(
        prefix=path.name + ".",
        suffix=".tmp",
        dir=str(path.parent),
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp_path, path)
    except Exception:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)
        raise


def touch(query: str, files: list[str] | None = None) -> None:
    now = _now_iso()
    today = now[:10]
    cur = _load_json(CURRENT, {})

    # Если сессия от прошлого дня — переносим её в history.json
    if cur and cur.get("started_at", "")[:10] != today:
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

    _atomic_write_json(CURRENT, cur)


def end() -> None:
    cur = _load_json(CURRENT, {})
    if not cur:
        return
    cur["ended_at"] = _now_iso()
    history = _load_json(HISTORY, [])
    history.append(cur)
    _atomic_write_json(HISTORY, history)
    if CURRENT.exists():
        CURRENT.unlink()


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
