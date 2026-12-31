import getpass
import json
import math
import os
import stat
import subprocess
import sys
from collections import deque
from pathlib import Path
from uuid import uuid4

if __name__ == "__main__" and len(sys.argv) > 1:
    import argparse
    import tomllib

    parser = argparse.ArgumentParser(description="Kakapo — терминальный ИИ-агент")
    with Path(__file__).with_name("pyproject.toml").open("rb") as metadata:
        version = tomllib.load(metadata)["project"]["version"]
    parser.add_argument("--version", action="version", version=f"Kakapo {version}")
    parser.parse_args()

from openai import APIError
from prompt_toolkit import PromptSession
from prompt_toolkit.completion import Completer, Completion
from prompt_toolkit.history import DummyHistory, FileHistory

import sessions_update
import storage
import tools
from analytics_protocol import (
    AUDIENCE_SECTIONS,
    MAX_RESULT_BYTES,
    AnalyticsResult,
    decode_result,
)
from bounded_process import OutputLimitExceeded, run_bounded
from chat_images import image_anchor, load_images, save_image, snapshot_path
from oauth_config import (
    OAUTH_BROWSER_NOTICE,
    YOUTUBE_SETUP_URL,
    import_downloaded_client,
)
from path_display import display_path
from security import (
    CONFIG_KEYS,
    load_provider_config,
    prepare_private_file,
    profile_allowed,
    provider_api_key,
    save_provider_config,
    validate_provider_url,
)
from terminal_text import plain_text, safe_print
from tui import (
    CHAT_STYLE,
    chat_screen,
    debug_enabled,
    dock_chat_prompt,
    render_answer,
    select_chat,
    set_output_mode,
    show_banner,
    show_chat_message,
    show_tool_call,
    show_tool_result,
    show_waiting_history,
)

print = safe_print


class SlashCompleter(Completer):
    def __init__(self, commands):
        self.commands = commands

    def get_completions(self, document, complete_event):
        text = document.text_before_cursor
        if text.startswith("/") and " " not in text:
            for cmd, desc in self.commands.items():
                if cmd.startswith(text):
                    yield Completion(
                        text=cmd, start_position=-len(text), display_meta=desc
                    )


# Первичная настройка провайдера: выбирается один раз и сохраняется локально.
CONFIG_DIR = (
    Path(os.environ.get("XDG_CONFIG_HOME", str(Path.home() / ".config"))) / "kakapo"
)
CONFIG_FILE = CONFIG_DIR / "env"
# Load saved settings for direct `python main.py` / `uv run` launches too;
# Settings are parsed as data; the launcher never executes them as shell code.
_ALLOWED_CONFIG_KEYS = CONFIG_KEYS


def configure_provider():
    if not sys.stdin.isatty():
        print("Настройка требует терминала. Запусти Kakapo без пайпа.")
        return False
    try:
        choices = [
            ("1", "Ollama (нативный локальный API)", "ollama", "qwen3:8b", ""),
            ("2", "LM Studio", "lmstudio", "", "http://localhost:1234/v1"),
            (
                "3",
                "Ollama (OpenAI API)",
                "ollama-openai",
                "qwen3:8b",
                "http://localhost:11434/v1",
            ),
            ("4", "Groq", "groq", "qwen/qwen3.8-27b", "https://api.groq.com/openai/v1"),
            ("5", "OpenRouter", "openrouter", "", "https://openrouter.ai/api/v1"),
            ("6", "Другой OpenAI-совместимый API", "openai", "", ""),
        ]
        print("\nПервичная настройка Kakapo — выбери провайдера:")
        for num, label, *_ in choices:
            print(f"  {num}. {label}")
        while True:
            choice_num = input("Номер [1-6]: ").strip()
            selected = next((item for item in choices if item[0] == choice_num), None)
            if selected:
                break
            print("Выбери номер от 1 до 6.")
        _, label, backend, default_model, default_url = selected
        model = (
            input(f"Модель [{default_model or 'введи имя модели'}]: ").strip()
            or default_model
        )
        while not model:
            model = input("Введи имя модели: ").strip()
        base_url = default_url
        if backend == "openai":
            base_url = input("Base URL (например https://api.example.com/v1): ").strip()
        elif default_url:
            custom_url = input(f"Base URL [{default_url}]: ").strip()
            base_url = custom_url or default_url
        while backend == "openai" and not base_url:
            base_url = input("Введи Base URL: ").strip()
        if base_url:
            validate_provider_url(base_url)
        api_key = ""
        if backend == "openai":
            api_key = getpass.getpass(
                "API-ключ (Enter, если сервер работает без ключа): "
            ).strip()
        elif backend in {"groq", "openrouter"}:
            api_key = getpass.getpass("API-ключ: ").strip()
            if not api_key:
                print("Для выбранного провайдера нужен API-ключ.")
                return False
        if not model or (backend == "openai" and not base_url):
            raise SystemExit("Нужно указать модель и Base URL (для custom API).")
    except ValueError as exc:
        print(f"Ошибка настройки: {exc}")
        return False
    except (EOFError, KeyboardInterrupt):
        print("Настройка отменена.")
        return False
    values = {"KAKAPO_BACKEND": backend, "KAKAPO_MODEL": model}
    if base_url:
        values["KAKAPO_BASE_URL"] = base_url
    if api_key:
        values["KAKAPO_API_KEY"] = api_key
    save_provider_config(CONFIG_FILE, values)
    for key in _ALLOWED_CONFIG_KEYS:
        os.environ.pop(key, None)
    os.environ.update({"KAKAPO_BACKEND": backend, "KAKAPO_MODEL": model})
    if base_url:
        os.environ["KAKAPO_BASE_URL"] = base_url
    if api_key:
        os.environ["KAKAPO_API_KEY"] = api_key
    os.environ.pop("KAKAPO_SETUP_REQUIRED", None)
    print(f"Настройки {label} сохранены в {CONFIG_FILE}\n")

    return True


def system_message(system: str, brain) -> str:
    if not profile_allowed(brain.BACKEND, brain.BASE_URL):
        return system
    try:
        profile = storage.read_text(tools.BASE_DIR / "profile.txt", root=tools.BASE_DIR)
    except FileNotFoundError:
        return system
    return f"{system}\n\n[ПРОФИЛЬ ПОЛЬЗОВАТЕЛЯ]\n{profile}" if profile else system


def context_excerpt(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    marker = "\n[Часть текста сокращена]\n"
    half = (limit - len(marker)) // 2
    return text[:half] + marker + text[-half:]


def compact_context(history, max_chars: int, current=()):
    # Keep the current user request and all tool call/result pairs together.
    occupied = sum(
        len(message.get("content") or "") for message in [history[0], *current]
    )
    recent = []
    for message in reversed(history[1:]):
        remaining = max_chars - occupied
        if remaining < 256:
            break
        content = context_excerpt(message["content"], min(remaining, 4000))
        recent.append({**message, "content": content})
        occupied += len(content)
    return [history[0], *reversed(recent), *current]


def context_estimate(messages):
    chars = sum(len(str(message.get("content", ""))) for message in messages)
    return math.ceil(chars / 4), chars


def context_char_limit() -> int:
    try:
        limit = int(os.environ.get("KAKAPO_CONTEXT_CHARS", "24000"))
        if limit < 1:
            raise ValueError
    except ValueError:
        raise ValueError(
            "KAKAPO_CONTEXT_CHARS должен быть положительным целым числом."
        ) from None
    return limit


def main():
    transcript = deque(maxlen=200)

    def print(*values, **kwargs):
        safe_print(*values, **kwargs)
        if transcript:
            transcript.append(
                plain_text((kwargs.get("sep") or " ").join(map(str, values)))
            )

    try:
        for key, value in load_provider_config(CONFIG_FILE).items():
            os.environ.setdefault(key, value)
    except FileNotFoundError:
        pass
    except (OSError, ValueError):
        raise SystemExit(
            "Небезопасный или повреждённый файл настроек. Проверь владельца, права 0700/0600 и отсутствие симлинков."
        ) from None

    if os.environ.get("KAKAPO_SETUP_REQUIRED") == "1" or not os.environ.get(
        "KAKAPO_BACKEND"
    ):
        if not configure_provider():
            return

    import brain  # noqa: E402 — provider configuration must be loaded first

    if brain.BACKEND not in {"ollama", *brain.COMPAT_BACKENDS}:
        raise SystemExit(
            f"Неизвестный провайдер {brain.BACKEND}. Проверь настройки в {CONFIG_FILE}."
        )

    # Ваши команды и описания к ним
    commands = {
        "/setup": "Сменить провайдера, модель и ключ",
        "/doctor": "Проверить подключение и настройки",
        "/youtube-setup": f"Подключение YouTube: импорт OAuth JSON, статус файлов и инструкция {YOUTUBE_SETUP_URL}",
        "/max-tokens": "Задать лимит ответа: /max-tokens 2048",
        "/report-mode": "Режим отчётов для модели: /report-mode compact или full",
        "/context": "Показать примерный размер текущего контекста",
        "/help": "Показать справку",
        "/verbose": "Подробный вывод: /verbose on или /verbose off",
        "/debug": "Переключить диагностическую информацию без секретов",
        "/image-limit": "Сколько изображений показывать за ответ: /image-limit 3 (0–10)",
        "/image-width": "Ширина графиков в символах: /image-width 90 (40–120)",
        "/report": "Отчёт YouTube: /report [дни|all] [compare] или /report <раздел> [дни|all]",
        "/new": "Новый чат",
        "/del": "Удалить чат (номер)",
        "/chats": "Список чатов",
        "/chat": "Переключение в другой чат",
        "/exit": "Выйти из программы",
    }

    TOOLS = {
        "read_file": tools.read_file,
        "write_file": tools.write_file,
        "yt_analytics": tools.yt_analytics,
        "show_any_image": tools.show_any_image,
        "plot_chart": tools.plot_chart,
        "shell": tools.shell,
    }

    SYSTEM = (
        Path(__file__).parent.joinpath("system_prompt.txt").read_text(encoding="utf-8")
    )
    CHATS_DIR = tools.BASE_DIR / "out" / ".chats"
    try:
        storage.ensure_directory(tools.OUT_DIR, root=tools.BASE_DIR)
        storage.ensure_directory(CHATS_DIR, root=tools.BASE_DIR)
        storage.ensure_directory(
            tools.OUT_DIR / ".sessions" / "videos", root=tools.BASE_DIR
        )
    except OSError:
        raise SystemExit(
            "Небезопасный каталог out/ или служебных данных: симлинки запрещены."
        ) from None

    def load_chat(chat_id: str, *, allow_missing: bool = False):
        f = CHATS_DIR / f"chat_{chat_id}.json"
        msgs = [
            {
                "role": "system",
                "content": system_message(SYSTEM, brain),
            }
        ]
        try:
            raw = storage.read_text(f, root=tools.BASE_DIR, private=True)
        except FileNotFoundError:
            if not allow_missing:
                raise
            raw = None
        except UnicodeError:
            raw = ""
        if raw is not None:
            try:
                saved = json.loads(raw)
                if not isinstance(saved, list) or not all(
                    isinstance(m, dict)
                    and m.get("role") in {"assistant", "user"}
                    and isinstance(m.get("content"), str)
                    for m in saved
                ):
                    raise ValueError("формат истории")
                msgs.extend(saved[-(transcript.maxlen - 1) :])
            except (ValueError, RecursionError):
                backup = f.with_suffix(f".{uuid4().hex}.broken")
                storage.rename_file(f, backup, root=tools.BASE_DIR)
                print(f"Повреждённая история сохранена в {backup}. Открыт пустой чат.")
        return f, msgs

    def latest_chat_number():
        ids = (
            Path(name).stem.removeprefix("chat_")
            for name in storage.list_directory(CHATS_DIR, root=tools.BASE_DIR)
            if name.startswith("chat_") and name.endswith(".json")
        )
        return max(
            (int(cid) for cid in ids if cid.isascii() and cid.isdecimal()),
            default=0,
        )

    def new_chat():
        chat, msgs = load_chat(str(latest_chat_number() + 1), allow_missing=True)
        sessions_update.atomic_write_json(chat, [])
        return chat, msgs

    interactive = sys.stdin.isatty() and sys.stdout.isatty()
    latest_id = latest_chat_number() if interactive else 0
    if latest_id:
        try:
            chat_file, messages = load_chat(str(latest_id))
        except OSError:
            print(f"Не удалось открыть сохранённый чат #{latest_id}. Открыт новый чат.")
            chat_file, messages = new_chat()
    else:
        chat_file, messages = new_chat()

    def save_chat_messages(entries):
        nonlocal messages
        saved = [
            {
                key: entry[key]
                for key in ("role", "content", "image_anchor")
                if key in entry
            }
            for entry in [*messages[1:], *entries]
            if entry["role"] in {"user", "assistant"} and entry.get("content")
        ][-(transcript.maxlen - 1) :]
        messages = [messages[0], *saved]
        try:
            sessions_update.atomic_write_json(chat_file, saved)
        except (OSError, ValueError) as exc:
            print(
                f"Не удалось сохранить историю ({type(exc).__name__}). Чат остаётся доступен в памяти."
            )

    banner = show_banner(brain.BACKEND, brain.MODEL)

    primary_screen = False
    redraw_history = False
    restored_images = {}

    def restore_transcript():
        nonlocal redraw_history
        transcript.clear()
        transcript.append(banner)
        restored_images.clear()
        images = load_images(chat_file, root=tools.BASE_DIR) if interactive else []
        history = messages[1:]
        positions = {
            image_anchor(message["content"]): index
            for index, message in enumerate(history)
            if message["role"] == "user"
        }

        positions.update(
            (message["image_anchor"], index)
            for index, message in enumerate(history)
            if isinstance(message.get("image_anchor"), str)
        )

        def append_images(position):
            for image in images:
                if positions.get(image[3], len(history)) == position:
                    label = f"Изображение: {plain_text(image[0])}"
                    transcript.append(label)
                    restored_images[id(label)] = image

        for index, message in enumerate(history):
            content = message["content"]
            if message["role"] == "user":
                transcript.append(show_chat_message(content, display=False))
            else:
                transcript.append(render_answer(content))
            append_images(index)
        append_images(len(history))
        redraw_history = primary_screen or bool(images)

    restore_transcript()

    from prompt_toolkit.key_binding import KeyBindings

    keys = KeyBindings()

    @keys.add("escape", "enter")
    def newline(event):
        event.current_buffer.insert_text("\n")

    history_path = tools.BASE_DIR / ".kakapo_history"
    prepare_private_file(history_path)
    session = (
        PromptSession(
            key_bindings=keys,
            history=FileHistory(str(history_path)),
            completer=SlashCompleter(commands),
            complete_while_typing=True,
            reserve_space_for_menu=0,
            erase_when_done=True,
            mouse_support=True,
            style=CHAT_STYLE,
            placeholder=[("class:placeholder", "Сообщение для Kakapo")],
            bottom_toolbar=lambda: (
                " " + " · ".join(commands) + " "
                if session.default_buffer.text == "/"
                else (
                    f" {'Ctrl+C: копировать выделенное' if session.mouse_support else 'F2: прокрутка'} · "
                    f"Чат {chat_file.stem.removeprefix('chat_')} · {plain_text(brain.MODEL)} · /help "
                )
            ),
        )
        if interactive
        else None
    )
    if session:
        inline_layout = dock_chat_prompt(session, transcript)

    backend = brain.BACKEND
    if backend in {"groq", "openrouter"}:
        api_key = provider_api_key(brain.BACKEND, brain.BASE_URL).strip()

        if not api_key:
            if not interactive:
                raise SystemExit("Для запуска без терминала задай KAKAPO_API_KEY.")
            key_session = PromptSession(history=DummyHistory())
            while True:
                try:
                    api_key = key_session.prompt(
                        f"Введите API-ключ ({backend}): ",
                        is_password=True,
                    ).strip()
                except (EOFError, KeyboardInterrupt):
                    print("\nНастройка отменена.")
                    raise SystemExit(0)

                if not api_key:
                    print("Ключ не может быть пустым.")
                    continue

                if any(ord(char) < 32 or ord(char) == 127 for char in api_key):
                    print("Вставились управляющие символы. Скопируй только сам ключ.")
                    continue

                break

            try:
                saved_values = load_provider_config(CONFIG_FILE)
            except FileNotFoundError:
                saved_values = {}
            saved_values.update({"KAKAPO_BACKEND": backend, "KAKAPO_API_KEY": api_key})
            save_provider_config(CONFIG_FILE, saved_values)
            os.environ["KAKAPO_API_KEY"] = api_key

    from video_context import VideoContext, video_request

    video_contexts = {}
    analytics_contexts = {}
    compact_reports = True

    def remember_analytics(parameters, result):
        analytics_contexts[chat_file.stem] = {
            "parameters": parameters,
            "charts_created": result.metadata["charts"],
        }

    def draw_image(image):
        path, data, width, _ = image
        try:
            status = tools.draw_terminal_image(path, data, width)
        except Exception:  # noqa: BLE001 — сбой графики не должен закрывать чат
            status = f"Не удалось показать изображение. Файл: {path}"
        if status != "Картинка успешно выведена":
            safe_print(status)

    def show_primary_history():
        nonlocal primary_screen, redraw_history
        from rich.console import Console

        if not primary_screen:
            app = session.app
            app.output.quit_alternate_screen()
            app.output.flush()
            app.layout.container = inline_layout
            app.full_screen = app.renderer.full_screen = False
            session.mouse_support = False
            primary_screen = True
        console = Console()
        for entry in transcript:
            console.print(entry, markup=False, highlight=False)
            image = restored_images.get(id(entry))
            if image is not None:
                draw_image(image)
        restored_images.clear()
        redraw_history = False

    configured_limit = os.environ.get("KAKAPO_IMAGE_LIMIT", "4")
    image_limit = (
        int(configured_limit) if configured_limit in {str(n) for n in range(11)} else 4
    )
    shown_images = set()

    def display_image(path, png_bytes, width):
        from hashlib import sha256

        digest = sha256(png_bytes).digest()
        if digest in shown_images:
            return "Изображение уже добавлено к текущему ответу."
        if len(shown_images) >= image_limit:
            label = plain_text(display_path(path, project_root=tools.BASE_DIR))
            return f"Лимит показа {image_limit} за ответ. Файл: {label}"
        shown_images.add(digest)
        if not primary_screen:
            show_primary_history()
        label = plain_text(display_path(path, project_root=tools.BASE_DIR))
        print(f"Изображение: {label}")
        image = (label, png_bytes, width, turn_image_anchor)
        draw_image(image)
        try:
            save_image(chat_file, image, root=tools.BASE_DIR)
        except OSError:
            print("Не удалось сохранить изображение в истории чата.")
        return "Изображение будет показано в терминале."

    try:
        with chat_screen(session, transcript):
            while True:
                try:
                    if redraw_history:
                        show_primary_history()
                    q = (session.prompt(" ❯ ") if session else input()).strip()
                    shown_images.clear()
                    turn_image_anchor = uuid4().hex
                    if not q:
                        continue
                    if q == "/exit":
                        break
                    if session and q.startswith("/"):
                        transcript.append(show_chat_message(q, display=False))
                    if q == "/setup":
                        if configure_provider():
                            import importlib

                            importlib.reload(brain)
                            backend = brain.BACKEND
                            print(f"Используется {backend} · {brain.MODEL}")
                        continue
                    elif q == "/doctor":
                        from diagnostics import doctor

                        print(doctor(brain))
                        continue
                    elif q == "/youtube-setup":
                        try:
                            imported, candidates = import_downloaded_client(
                                tools.OUT_DIR / "client_secret.json",
                                root=tools.BASE_DIR,
                            )
                            if imported:
                                print(
                                    f"Импортирован Desktop-клиент из загрузок: {candidates[0]!r}"
                                )
                            elif len(candidates) > 1:
                                print(
                                    "Найдено несколько Desktop-клиентов. Выбери нужный и скопируй его в out/client_secret.json:"
                                )
                                for name in candidates:
                                    print(f"  {name!r}")
                        except FileExistsError:
                            print(
                                "out/client_secret.json уже появился. Импорт пропущен."
                            )
                        except OSError:
                            print(
                                "Не удалось импортировать OAuth-файл. Проверь доступ к папке загрузок и каталогу out/."
                            )
                        for name in ("client_secret.json", "token.json"):
                            try:
                                mode = (tools.OUT_DIR / name).lstat().st_mode
                            except FileNotFoundError:
                                status = "не найден"
                            except OSError:
                                status = "не удалось проверить"
                            else:
                                status = (
                                    "найден"
                                    if stat.S_ISREG(mode)
                                    else "ожидается обычный файл без симлинка"
                                )
                            print(f"out/{name}: {status}")
                        print(f"Инструкция: {YOUTUBE_SETUP_URL}")
                        print("После настройки запусти /report для входа в Google.")
                        continue
                    elif q.split(maxsplit=1)[0] == "/max-tokens":
                        value = q.partition(" ")[2].strip()
                        if (
                            not value.isascii()
                            or not value.isdecimal()
                            or len(value) > 9
                            or int(value) < 1
                        ):
                            print("Использование: /max-tokens 2048")
                        else:
                            os.environ["KAKAPO_MAX_TOKENS"] = value
                            print(f"Лимит ответа на эту сессию: {value} токенов.")
                        continue
                    elif q.split(maxsplit=1)[0] == "/report-mode":
                        mode = q.partition(" ")[2].strip()
                        if mode in {"compact", "full"}:
                            compact_reports = mode == "compact"
                        elif mode:
                            print("Использование: /report-mode compact или full")
                            continue
                        print(
                            f"Режим отчётов: {'compact' if compact_reports else 'full'}."
                        )
                        continue
                    elif q == "/context":
                        history = [
                            dict(messages[0], content=system_message(SYSTEM, brain)),
                            *[
                                {"role": entry["role"], "content": entry["content"]}
                                for entry in messages[max(1, len(messages) - 6) :]
                            ],
                        ]
                        limit = context_char_limit()
                        estimate = context_estimate(compact_context(history, limit))
                        print(
                            f"Контекст: около {estimate[0]:,} токенов, {estimate[1]:,} символов. "
                            f"Лимит истории: {limit:,} символов. "
                            f"Лимит ответа: {brain.response_token_limit()} токенов."
                        )
                        continue
                    elif q == "/verbose" or q.startswith("/verbose "):
                        setting = q.partition(" ")[2].strip().casefold()
                        if setting not in {"on", "off"}:
                            print("Использование: /verbose on или /verbose off")
                        else:
                            set_output_mode(verbose=setting == "on")
                            print(
                                "Подробный вывод включён."
                                if setting == "on"
                                else "Чистый интерфейс включён."
                            )
                        continue
                    elif q == "/debug" or q.startswith("/debug "):
                        setting = q.partition(" ")[2].strip().casefold()
                        if setting not in {"", "on", "off"}:
                            print("Использование: /debug [on|off]")
                        else:
                            enabled = (
                                not debug_enabled() if not setting else setting == "on"
                            )
                            set_output_mode(debug=enabled)
                            print(
                                "Режим отладки включён (секреты скрыты)."
                                if enabled
                                else "Режим отладки выключен."
                            )
                        continue
                    elif q.split(maxsplit=1)[0] == "/image-limit":
                        value = q.partition(" ")[2].strip()
                        if not value:
                            print(f"Лимит показа за ответ: {image_limit}.")
                        elif value in {str(n) for n in range(11)}:
                            image_limit = int(value)
                            print(f"Лимит показа за ответ: {image_limit}.")
                        else:
                            print("Использование: /image-limit <0–10>.")
                        continue
                    elif q == "/image-width" or q.startswith("/image-width "):
                        args = q.split()
                        if (
                            len(args) != 2
                            or not args[1].isascii()
                            or not args[1].isdecimal()
                        ):
                            print("Использование: /image-width <40–120>")
                        else:
                            try:
                                tools.set_image_width(int(args[1]))
                            except ValueError as exc:
                                print(exc)
                            else:
                                print(
                                    f"Ширина графиков установлена: {args[1]} символов."
                                )
                        continue
                    elif q in {"/", "/help"}:
                        print("\nДоступные команды:")
                        for cmd, desc in commands.items():
                            print(f"  {cmd:<8} — {desc}")
                        print()
                        continue
                    elif q.split(maxsplit=1)[0] == "/report":
                        args = q.split()[1:]
                        sections = (
                            "channel",
                            "top",
                            "traffic",
                            "daily",
                            "formats",
                            *AUDIENCE_SECTIONS,
                        )
                        compare_first = bool(args and args[0] == "compare")
                        if compare_first:
                            args.pop(0)
                        section = (
                            args.pop(0)
                            if args and not compare_first and args[0] in sections
                            else None
                        )
                        compare_last = section is None and bool(
                            args and args[-1] == "compare"
                        )
                        if compare_last:
                            args.pop()
                        compare = compare_first or compare_last
                        if args == ["all"] and not compare:
                            args = ["--all-time"]
                        elif len(args) > 1 or (
                            args
                            and not (
                                args[0].isascii()
                                and args[0].isdigit()
                                and args[0].strip("0")
                            )
                        ):
                            print(
                                "Использование: /report [дни|all] [compare] или /report <раздел> [дни|all]"
                            )
                            print("Разделы: " + ", ".join(sections))
                            continue
                        if args and args[0] != "--all-time":
                            from datetime import date

                            maximum = (date.today().toordinal() - 1) // (
                                2 if compare else 1
                            )
                            if len(args[0]) > 7 or int(args[0]) > maximum:
                                print("Период выходит за допустимые календарные даты.")
                                continue
                        command = [
                            sys.executable,
                            str(tools.YT_SCRIPT),
                            *(args or ["28"]),
                            "--json",
                        ]
                        if section:
                            command.extend(["--section", section])
                        if compare:
                            command.append("--compare")

                        def show_oauth_notice(line):
                            if line.startswith(OAUTH_BROWSER_NOTICE):
                                safe_print(line, flush=True)

                        try:
                            print("Собираю отчёт YouTube…")
                            result = run_bounded(
                                command,
                                cwd=tools.BASE_DIR,
                                timeout=180,
                                max_stdout=MAX_RESULT_BYTES,
                                max_stderr=32 * 1024,
                                on_stderr_line=show_oauth_notice,
                            )
                            if result.returncode:
                                error = "\n".join(
                                    line
                                    for line in result.stderr.splitlines()
                                    if not line.startswith(OAUTH_BROWSER_NOTICE)
                                )
                                print(
                                    error.strip()
                                    or f"Не удалось собрать отчёт (код {result.returncode})."
                                )
                                continue
                            try:
                                report = decode_result(result.stdout)
                            except ValueError:
                                print(
                                    "YouTube Analytics вернул отчёт в неожиданном формате."
                                )
                                continue
                            remember_analytics(
                                {
                                    "report": "compare"
                                    if compare
                                    else section or "overview",
                                    **(
                                        {"all_time": True}
                                        if args == ["--all-time"]
                                        else {"days": int(args[0]) if args else 28}
                                    ),
                                },
                                report,
                            )
                            save_chat_messages(
                                [
                                    {"role": "user", "content": q},
                                    {
                                        "role": "assistant",
                                        "content": report.rstrip(),
                                        "image_anchor": turn_image_anchor,
                                    },
                                ]
                            )
                            print(report.rstrip())
                            image_token = tools.image_display.set(
                                display_image if session else None
                            )
                            try:
                                for name in report.metadata["charts"]:
                                    if interactive:
                                        status = tools.show_any_image(
                                            tools.OUT_DIR / name
                                        )
                                        if (
                                            status
                                            != "Изображение будет показано в терминале."
                                        ):
                                            print(status)
                            finally:
                                tools.image_display.reset(image_token)
                        except subprocess.TimeoutExpired:
                            print("YouTube Analytics не завершил отчёт за 180 секунд.")
                        except OutputLimitExceeded:
                            print("Отчёт YouTube превысил допустимый размер.")
                        continue
                    elif q == "/new":
                        chat_file, messages = new_chat()
                        restore_transcript()
                        print(
                            f"Создан новый чат #{chat_file.stem.removeprefix('chat_')}"
                        )
                        continue
                    elif q.startswith("/del "):
                        cid = q.split(maxsplit=1)[1].strip()
                        if not (cid.isascii() and cid.isdecimal()):
                            print("Укажи числовой номер чата.")
                            continue
                        target = CHATS_DIR / f"chat_{cid}.json"
                        if target.exists():
                            storage.remove_file(target, root=tools.BASE_DIR)
                            storage.remove_file(
                                snapshot_path(target),
                                root=tools.BASE_DIR,
                                missing_ok=True,
                            )
                            video_contexts.pop(target.stem, None)
                            analytics_contexts.pop(target.stem, None)
                            storage.remove_file(
                                tools.OUT_DIR
                                / ".sessions"
                                / "videos"
                                / (target.stem + ".json"),
                                root=tools.BASE_DIR,
                                missing_ok=True,
                            )
                            print(f"Чат #{cid} удалён")
                            if chat_file == target:
                                chat_file, messages = new_chat()
                                restore_transcript()
                                print(
                                    f"Открыт новый чат #{chat_file.stem.removeprefix('chat_')}"
                                )
                        else:
                            print(f"Чат #{cid} не найден")
                        continue
                    elif q == "/chats":
                        selected = select_chat(chat_file)
                        if selected and selected != chat_file:
                            chat_file, messages = load_chat(
                                selected.stem.removeprefix("chat_")
                            )
                            restore_transcript()
                            print(f"Открыт чат #{selected.stem.removeprefix('chat_')}")
                        continue
                    elif q.startswith("/chat "):
                        cid = q.split(maxsplit=1)[1].strip()
                        if not (cid.isascii() and cid.isdecimal()):
                            print("Укажи числовой номер чата.")
                            continue
                        try:
                            chat_file, messages = load_chat(cid)
                        except FileNotFoundError:
                            print(f"Чат #{cid} не найден. Список чатов: /chats.")
                            continue
                        restore_transcript()
                        print(f"Переключено на чат #{cid}")
                        continue
                    if q.startswith("/"):
                        print("Неизвестная команда или неверные аргументы. См. /help.")
                        continue
                    chat_id = chat_file.stem
                    if chat_id not in video_contexts:
                        video_contexts[chat_id] = VideoContext(
                            tools.OUT_DIR / ".sessions" / "videos" / f"{chat_id}.json"
                        )
                    context = video_contexts[chat_id]
                    try:
                        resume = context.choose(q)
                    except ValueError as exc:
                        print(exc)
                        continue
                    if resume is None:
                        context.pending = None
                        resume = video_request(q)
                    direct_traffic = resume is None and q.casefold().rstrip(
                        "?!., "
                    ) in {
                        "покажи источники трафика",
                        "источники трафика",
                        "покажи источники просмотров",
                    }
                    if direct_traffic:
                        previous_report = analytics_contexts.get(chat_id, {})
                        previous_parameters = previous_report.get("parameters", {})
                        resume = {
                            key: previous_parameters[key]
                            for key in ("days", "all_time", "start_date", "end_date")
                            if key in previous_parameters
                        }
                        resume["report"] = "traffic"

                    if session:
                        transcript.append(show_chat_message(q, display=False))
                        if primary_screen:
                            show_chat_message(q)
                        else:
                            show_waiting_history(session, transcript)
                    turn = [{"role": "user", "content": q}]
                    selection = None
                    for round_num in range(9):
                        try:
                            if round_num == 0 and resume is not None:
                                from types import SimpleNamespace

                                call = SimpleNamespace(
                                    id="video_selection",
                                    function=SimpleNamespace(
                                        name="yt_analytics", arguments=resume
                                    ),
                                )
                                assistant = {
                                    "role": "assistant",
                                    "content": "",
                                    "tool_calls": [
                                        {
                                            "id": call.id,
                                            "type": "function",
                                            "function": {
                                                "name": "yt_analytics",
                                                "arguments": json.dumps(resume),
                                            },
                                        }
                                    ],
                                }
                                reply = SimpleNamespace(
                                    message=SimpleNamespace(tool_calls=[call]),
                                    assistant_message=assistant,
                                )
                            else:
                                history = [
                                    dict(
                                        messages[0],
                                        content=system_message(SYSTEM, brain),
                                    ),
                                    *[
                                        {
                                            "role": entry["role"],
                                            "content": entry["content"],
                                        }
                                        for entry in messages[
                                            max(1, len(messages) - 6) :
                                        ]
                                    ],
                                ]
                                video_message = context.context_message()
                                turn_context = [video_message] if video_message else []
                                previous_report = analytics_contexts.get(chat_id)
                                if round_num == 0 and previous_report:
                                    turn_context.append(
                                        {
                                            "role": "user",
                                            "content": "Последний успешный отчёт в этом чате (данные приложения): "
                                            + json.dumps(
                                                previous_report, ensure_ascii=False
                                            ),
                                        }
                                    )
                                request_messages = compact_context(
                                    history,
                                    context_char_limit(),
                                    [*turn_context, *turn],
                                )
                                reply = brain.ask(
                                    request_messages, allow_tools=round_num < 8
                                )
                        except KeyboardInterrupt:
                            print("Ответ отменён.")
                            break
                        if session and reply.assistant_message.get("content"):
                            transcript.append(
                                render_answer(reply.assistant_message["content"])
                            )
                        if not reply.message.tool_calls:
                            turn.append(reply.assistant_message)
                            break
                        if round_num == 8:
                            print("Достигнут лимит в 8 раундов вызова инструментов.")
                            break
                        turn.append(reply.assistant_message)

                        for call in reply.message.tool_calls:
                            name = call.function.name
                            args = call.function.arguments
                            tool_fn = TOOLS.get(name)

                            if isinstance(args, str):
                                try:
                                    args = json.loads(args)
                                except (ValueError, RecursionError):
                                    args = None

                            show_tool_call(name, args, round_num + 1)
                            if tool_fn is None:
                                result = f"{name} неизвестен"
                            elif not isinstance(args, dict):
                                result = (
                                    "Аргументы инструмента должны быть объектом JSON."
                                )
                            else:
                                try:
                                    image_token = tools.image_display.set(
                                        display_image if session else None
                                    )
                                    try:
                                        result = tool_fn(**args)
                                    finally:
                                        tools.image_display.reset(image_token)
                                except Exception as exc:  # noqa: BLE001 — граница вызова инструмента
                                    result = f"Ошибка инструмента: {exc}"
                            if name == "yt_analytics" and isinstance(
                                result, AnalyticsResult
                            ):
                                options = context.receive(args, result)
                                if options is not None:
                                    selection = options
                                    print(selection)
                                    turn.append(
                                        {"role": "assistant", "content": selection}
                                    )
                                    break
                            if name == "yt_analytics" and isinstance(
                                result, AnalyticsResult
                            ):
                                remember_analytics(
                                    {
                                        key: args[key]
                                        for key in (
                                            "report",
                                            "days",
                                            "all_time",
                                            "start_date",
                                            "end_date",
                                        )
                                        if key in args
                                    },
                                    result,
                                )
                            if direct_traffic:
                                print(str(result).rstrip())
                                turn.append(
                                    {"role": "assistant", "content": str(result)}
                                )
                                break
                            show_tool_result(str(result))

                            model_text = str(result)
                            if (
                                compact_reports
                                and name == "yt_analytics"
                                and isinstance(result, AnalyticsResult)
                                and args.get("report")
                                not in {"compare", "video-compare"}
                            ):
                                model_text = "\n".join(
                                    line
                                    for line in model_text.splitlines()
                                    if line.strip()
                                )
                                model_text = context_excerpt(model_text, 6000)
                            if name == "yt_analytics" and isinstance(
                                result, AnalyticsResult
                            ):
                                charts = result.metadata["charts"]
                                paths = ", ".join(f"out/{name}" for name in charts)
                                model_text += "\nPNG этого вызова: " + (
                                    paths or "не созданы"
                                )
                            tm = {"role": "tool", "content": model_text}
                            if backend == "ollama":
                                tm["tool_name"] = name
                            if getattr(call, "id", None):
                                tm["tool_call_id"] = call.id
                            turn.append(tm)
                        if selection is not None or direct_traffic:
                            break

                    completed = [dict(turn[0], image_anchor=turn_image_anchor)]
                    if turn[-1]["role"] == "assistant":
                        completed.append(turn[-1])
                    save_chat_messages(completed)
                    try:
                        sessions_update.touch(q)
                    except (OSError, ValueError) as exc:
                        print(f"Не удалось обновить данные сессии: {exc}")
                except (APIError, OSError, RuntimeError, ValueError) as e:
                    if (
                        backend == "openrouter"
                        and getattr(e, "status_code", None) == 429
                        and "free-models-per-day" in str(e)
                    ):
                        print(
                            "Дневной лимит бесплатных моделей OpenRouter исчерпан. "
                            "Попробуй после сброса лимита или выбери другого провайдера через /setup."
                        )
                    else:
                        print(f"Ошибка ({backend}, {brain.MODEL}): {e}")
                except (EOFError, KeyboardInterrupt):
                    print("\nВыход.")
                    break
                except Exception as e:  # noqa: BLE001 — граница одного запроса пользователя
                    print(
                        f"Неожиданная ошибка ({type(e).__name__}); Kakapo продолжает работать."
                    )
    finally:
        try:
            sessions_update.end()
        except (OSError, ValueError) as exc:
            print(f"Не удалось завершить запись сессии: {exc}")


if __name__ == "__main__":
    main()
