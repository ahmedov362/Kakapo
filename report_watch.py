"""Watch Google Drive report metadata and notify the owner through ntfy."""

import argparse
import fcntl
import json
import os
import re
import sys
import time
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from urllib.request import HTTPRedirectHandler, Request, build_opener

import storage
from security import validate_provider_url

ROOT = Path(__file__).resolve().parent
DIRECTORY = ROOT / "out" / ".report-watch"
SCOPES = ["https://www.googleapis.com/auth/drive.metadata.readonly"]
REPORT_WORDS = ("аудит", "audit", "отчёт", "отчет", "report")


def load_json(path: Path):
    return json.loads(storage.read_text(path, root=ROOT, private=True))


def save_json(path: Path, value) -> None:
    storage.atomic_write_json(path, value, root=ROOT)


def validate_config(config: dict) -> dict:
    if not isinstance(config, dict):
        raise ValueError("Конфигурация должна быть объектом JSON.")
    server, topic = config.get("server"), config.get("topic")
    if not isinstance(server, str):
        raise ValueError("Укажи сервер ntfy.")
    validate_provider_url(server)
    if not isinstance(topic, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", topic):
        raise ValueError("Имя темы ntfy: 1–64 латинских буквы, цифры, дефис или подчёркивание.")
    if not isinstance(config.get("project"), str) or not config["project"].strip():
        raise ValueError("Укажи название проекта для поиска отчётов.")
    folder = config.get("folder_id", "")
    if not isinstance(folder, str) or (folder and not re.fullmatch(r"[A-Za-z0-9_-]+", folder)):
        raise ValueError("Некорректный ID папки Google Drive.")
    return config


@contextmanager
def watcher_lock():
    storage.ensure_directory(DIRECTORY, root=ROOT)
    with storage.parent_directory(DIRECTORY / "watch.lock", root=ROOT) as (directory, name):
        fd = os.open(name, os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                     0o600, dir_fd=directory)
        try:
            storage.check_regular(os.fstat(fd))
            os.fchmod(fd, 0o600)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise RuntimeError("Другой экземпляр проверки уже работает.") from None
            yield
        finally:
            os.close(fd)


def credentials(*, login: bool = False, client_path: Path | None = None):
    from google.auth.transport.requests import Request as GoogleRequest
    from google.oauth2.credentials import Credentials

    token = DIRECTORY / "token.json"
    if login:
        if not (sys.stdin.isatty() and sys.stdout.isatty()):
            raise RuntimeError("Для входа в Google запусти --login в терминале.")
        from google_auth_oauthlib.flow import InstalledAppFlow

        client = client_path or ROOT / "out" / "client_secret.json"
        client_config = load_json(client)
        flow = InstalledAppFlow.from_client_config(client_config, SCOPES)
        result = flow.run_local_server(port=0, access_type="offline", prompt="consent", timeout_seconds=300)
        if not result.has_scopes(SCOPES) or not result.refresh_token:
            raise RuntimeError("Google не предоставил доступ для фоновой проверки.")
        save_json(token, json.loads(result.to_json()))
        return result
    try:
        info = load_json(token)
    except FileNotFoundError:
        raise RuntimeError("Сначала выполни report_watch.py --login.") from None
    result = Credentials.from_authorized_user_info(info)
    if not result.has_scopes(SCOPES):
        raise RuntimeError("Нет разрешения на метаданные Drive. Повтори --login.")
    if not result.valid:
        if not result.refresh_token:
            raise RuntimeError("Вход Google истёк. Повтори --login.")
        result.refresh(GoogleRequest())
        save_json(token, json.loads(result.to_json()))
    return result


def list_reports(service, config: dict) -> dict:
    query = "trashed = false and mimeType = 'application/vnd.google-apps.document'"
    if config.get("folder_id"):
        query += f" and '{config['folder_id']}' in parents"
    page_token = None
    seen_pages = set()
    reports = {}
    project = config["project"].casefold()
    project_names = ("kakapo", "какапо") if project in {"kakapo", "какапо"} else (project,)
    while True:
        response = service.files().list(
            q=query, spaces="drive", pageSize=1000, pageToken=page_token,
            fields="nextPageToken,incompleteSearch,files(id,name,modifiedTime,version)",
        ).execute(num_retries=2)
        if response.get("incompleteSearch"):
            raise RuntimeError("Drive вернул неполный поиск; состояние не изменено.")
        for item in response.get("files", []):
            name = item["name"].casefold()
            if (any(word in name for word in project_names)
                    and any(word in name for word in REPORT_WORDS)):
                reports[item["id"]] = {
                    "name": item["name"], "modified": item["modifiedTime"],
                    "version": str(item.get("version", "")),
                }
        page_token = response.get("nextPageToken")
        if not page_token:
            return reports
        if page_token in seen_pages:
            raise RuntimeError("Drive повторил страницу; состояние не изменено.")
        seen_pages.add(page_token)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def send_notification(config: dict, title: str, message: str) -> None:
    payload = {"topic": config["topic"], "title": title, "message": message, "priority": 4}
    request = Request(
        config["server"].rstrip("/"), method="POST",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    with build_opener(NoRedirect()).open(request, timeout=20) as response:
        result = json.load(response)
        if result.get("event") != "message" or not result.get("id"):
            raise RuntimeError("ntfy не подтвердил приём уведомления.")


def check_once(config: dict, *, service=None, notify=send_notification) -> tuple[int, int]:
    if service is None:
        from googleapiclient.discovery import build

        service = build("drive", "v3", credentials=credentials(), cache_discovery=False)
    reports = list_reports(service, config)
    criteria = {"project": config["project"], "folder_id": config.get("folder_id", "")}
    state_path = DIRECTORY / "state.json"
    try:
        state = load_json(state_path)
    except FileNotFoundError:
        state = None
    if state is not None and (
        not isinstance(state, dict) or state.get("schema") != 1
        or not isinstance(state.get("files"), dict)
    ):
        raise ValueError("Повреждено состояние проверки; файл не перезаписан.")
    baseline = state is None or state.get("criteria") != criteria
    old = {} if baseline else state["files"]
    added = set(reports) - old.keys()
    changed = {key for key in reports.keys() & old.keys() if reports[key] != old[key]}
    if not baseline and (added or changed):
        notify(
            config, "Kakapo: изменения в отчётах",
            f"Новых отчётов: {len(added)}. Обновлённых: {len(changed)}. Проверь Google Документы.",
        )
    # Keep known IDs when a document temporarily disappears from search results.
    # Record new versions only after ntfy has accepted the notification.
    save_json(state_path, {"schema": 1, "criteria": criteria, "files": {**old, **reports}})
    if baseline:
        print(f"Исходное состояние сохранено: {len(reports)} отчётов. Без уведомления.", flush=True)
        return 0, 0
    print(f"Новых: {len(added)}; обновлённых: {len(changed)}.", flush=True)
    return len(added), len(changed)


def run_check(config: dict) -> bool:
    try:
        check_once(config)
        return True
    except Exception as exc:  # noqa: BLE001 — граница сетевых API; ключи и URL не выводятся
        status = getattr(exc, "code", None) or getattr(getattr(exc, "resp", None), "status", None)
        detail = str(exc) if isinstance(exc, RuntimeError) else type(exc).__name__
        print(f"Проверка не удалась: {detail}"
              + (f", HTTP {status}" if status else "")
              + ". Состояние сохранено, следующая проверка повторит попытку.", file=sys.stderr, flush=True)
        return False


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Проверка новых и изменённых отчётов Kakapo в Google Docs")
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--setup", action="store_true", help="Сохранить настройки ntfy")
    modes.add_argument("--login", action="store_true", help="Разовый вход в Google через браузер")
    modes.add_argument("--once", action="store_true", help="Одна проверка")
    modes.add_argument("--watch", action="store_true", help="Проверять до Ctrl+C")
    modes.add_argument("--test-notification", action="store_true", help="Тест ntfy без обращения к Google")
    parser.add_argument("--topic", help="Тема подписки ntfy; только для --setup")
    parser.add_argument("--server", default="https://ntfy.sh")
    parser.add_argument("--project", default="Kakapo")
    parser.add_argument("--folder-id", default="", help="Необязательно: искать только в этой папке")
    parser.add_argument("--client", type=Path, help="OAuth-клиент Desktop внутри проекта; только для --login")
    parser.add_argument("--interval", type=int, default=300, help="Секунд между проверками, минимум 30")
    args = parser.parse_args(argv)
    if args.interval < 30:
        parser.error("Интервал должен быть не меньше 30 секунд.")
    try:
        with watcher_lock():
            config_path = DIRECTORY / "config.json"
            if args.setup:
                config = validate_config({"server": args.server, "topic": args.topic,
                                          "project": args.project, "folder_id": args.folder_id})
                save_json(config_path, config)
                print("Настройки проверки сохранены локально с правами 0600.")
                return 0
            if args.login:
                credentials(login=True, client_path=args.client)
                print("Вход Google сохранён. Теперь выполни --once или --watch.")
                return 0
            config = validate_config(load_json(config_path))
            if args.test_notification:
                send_notification(config, "Kakapo: мониторинг отчётов", "Тест уведомлений скрипта. Проверка Google ещё не запускалась.")
                print("Сервер ntfy принял тестовое уведомление.")
                return 0
            if args.once:
                return 0 if run_check(config) else 1
            # Fail fast before starting a loop if Google has not been connected.
            credentials()
            print(f"Проверка каждые {args.interval} секунд; остановка — Ctrl+C.", flush=True)
            while True:
                print(datetime.now().astimezone().isoformat(timespec="seconds"), flush=True)
                run_check(config)
                time.sleep(args.interval)
    except KeyboardInterrupt:
        print("Проверка остановлена.")
        return 0
    except (OSError, ValueError, RuntimeError) as exc:
        # Local validation messages do not contain credentials or report contents.
        message = str(exc) if isinstance(exc, (ValueError, RuntimeError)) else type(exc).__name__
        print(f"Ошибка: {message}", file=sys.stderr)
        return 1
    except Exception as exc:  # noqa: BLE001 — граница Google OAuth; без токенов в сообщении
        print(f"Ошибка авторизации Google: {type(exc).__name__}. Проверь Drive API и повтори --login.",
              file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
