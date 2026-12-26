import getpass
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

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
from security import (
    CONFIG_KEYS,
    load_provider_config,
    prepare_private_file,
    profile_allowed,
    provider_api_key,
    save_provider_config,
    validate_provider_url,
)
from terminal_text import plain_text
from terminal_text import safe_print as print
from tui import (
    CHAT_STYLE,
    chat_input_at_bottom,
    debug_enabled,
    reset_transcript_region,
    select_chat,
    set_output_mode,
    show_banner,
    show_chat_message,
    show_tool_call,
    show_tool_result,
)


class SlashCompleter(Completer):

  def __init__(self, commands):
    self.commands = commands

  def get_completions(self, document, complete_event):
    text = document.text_before_cursor
    if text.startswith('/') and ' ' not in text:
      for cmd, desc in self.commands.items():
        if cmd.startswith(text):
          yield Completion(
              text=cmd, start_position=-len(text), display_meta=desc
          )


# Первичная настройка провайдера: выбирается один раз и сохраняется локально.
CONFIG_DIR = Path(os.environ.get("XDG_CONFIG_HOME", str(Path.home() / ".config"))) / "kakapo"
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
            ("3", "Ollama (OpenAI API)", "ollama-openai", "qwen3:8b", "http://localhost:11434/v1"),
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
        model = input(f"Модель [{default_model or 'введи имя модели'}]: ").strip() or default_model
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
            api_key = getpass.getpass("API-ключ (Enter, если сервер работает без ключа): ").strip()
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


def main():
    try:
        for key, value in load_provider_config(CONFIG_FILE).items():
            os.environ.setdefault(key, value)
    except FileNotFoundError:
        pass
    except (OSError, ValueError):
        raise SystemExit("Небезопасный или повреждённый файл настроек. Проверь владельца, права 0700/0600 и отсутствие симлинков.") from None

    if os.environ.get("KAKAPO_SETUP_REQUIRED") == "1" or not os.environ.get("KAKAPO_BACKEND"):
        if not configure_provider():
            return

    import brain  # noqa: E402 — provider configuration must be loaded first

    if brain.BACKEND not in {"ollama", *brain.COMPAT_BACKENDS}:
        raise SystemExit(f"Неизвестный провайдер {brain.BACKEND}. Проверь настройки в {CONFIG_FILE}.")

    # Ваши команды и описания к ним
    commands = {
        '/setup': 'Сменить провайдера, модель и ключ',
        '/doctor': 'Проверить подключение и настройки',
        '/help': 'Показать справку',
        '/verbose': 'Подробный вывод: /verbose on или /verbose off',
        '/debug': 'Переключить диагностическую информацию без секретов',
        '/report': 'Отчёт YouTube: /report [дни] [compare] или /report all',
        '/new': 'Новый чат',
        '/del': 'Удалить чат (номер)',
        '/chats': 'Список чатов',
        '/chat': 'Переключение в другой чат',
        '/exit': 'Выйти из программы',
    }


    TOOLS = {
        "read_file": tools.read_file,
        "write_file": tools.write_file,
        "yt_analytics": tools.yt_analytics,
        "show_any_image": tools.show_any_image,
        "shell": tools.shell,
    }

    SYSTEM = Path(__file__).parent.joinpath("system_prompt.txt").read_text(encoding="utf-8")
    CHATS_DIR = tools.BASE_DIR / "out" / ".chats"
    try:
        storage.ensure_directory(tools.OUT_DIR, root=tools.BASE_DIR)
        storage.ensure_directory(CHATS_DIR, root=tools.BASE_DIR)
        storage.ensure_directory(tools.OUT_DIR / ".sessions" / "videos", root=tools.BASE_DIR)
    except OSError:
        raise SystemExit("Небезопасный каталог out/ или служебных данных: симлинки запрещены.") from None

    def load_chat(chat_id: str):
        f = CHATS_DIR / f"chat_{chat_id}.json"
        msgs = [{
        "role": "system",
        "content": system_message(SYSTEM, brain),
        }]
        try:
            raw = storage.read_text(f, root=tools.BASE_DIR, private=True)
        except FileNotFoundError:
            raw = None
        except UnicodeError:
            raw = ""
        if raw is not None:
            try:
                saved = json.loads(raw)
                if not isinstance(saved, list) or not all(
                    isinstance(m, dict) and m.get("role") in {"assistant", "user"}
                    and isinstance(m.get("content"), str) for m in saved
                ):
                    raise ValueError("формат истории")
                msgs.extend(saved[-6:])
            except (ValueError, UnicodeError):
                from uuid import uuid4
                backup = f.with_suffix(f".{uuid4().hex}.broken")
                storage.rename_file(f, backup, root=tools.BASE_DIR)
                print(f"Повреждённая история сохранена в {backup}. Открыт пустой чат.")
        return f, msgs

    def new_chat():
        ids = (Path(name).stem.removeprefix("chat_") for name in storage.list_directory(CHATS_DIR, root=tools.BASE_DIR)
               if name.startswith("chat_") and name.endswith(".json"))
        next_id = str(max((int(cid) for cid in ids if cid.isascii() and cid.isdecimal()), default=0) + 1)
        chat, msgs = load_chat(next_id)
        sessions_update.atomic_write_json(chat, [])
        return chat, msgs

    chat_file, messages = new_chat()
    show_banner(brain.BACKEND, brain.MODEL)
    interactive = sys.stdin.isatty() and sys.stdout.isatty()
    from prompt_toolkit.key_binding import KeyBindings
    keys = KeyBindings()

    @keys.add("escape", "enter")
    def newline(event):
        event.current_buffer.insert_text("\n")

    history_path = tools.BASE_DIR / ".kakapo_history"
    prepare_private_file(history_path)
    session = PromptSession(
        key_bindings=keys,
        history=FileHistory(str(history_path)),
        completer=SlashCompleter(commands),
        complete_while_typing=True,
        reserve_space_for_menu=0,
        erase_when_done=True,
        style=CHAT_STYLE,
        placeholder=[("class:placeholder", "Сообщение для Kakapo")],
        bottom_toolbar=lambda: (
            " " + " · ".join(commands) + " "
            if session.default_buffer.text == "/"
            else f" Чат {chat_file.stem.removeprefix('chat_')} · {plain_text(brain.MODEL)} · последние 6 сообщений · /help "
        ),
    ) if interactive else None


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
    used_transcript_region = False
    try:
        while True:
            try:
                terminal = shutil.get_terminal_size()
                framed = (
                    sys.stdin.isatty() and sys.stdout.isatty() and os.environ.get("TERM") != "dumb"
                    and terminal.columns >= 30 and terminal.lines >= 6
                )
                if framed:
                    used_transcript_region = True
                elif used_transcript_region:
                    reset_transcript_region()
                    used_transcript_region = False
                with chat_input_at_bottom(framed):
                    q = (session.prompt("❯ ", show_frame=framed) if session else input()).strip()
                if not q:
                    continue
                elif q == "/exit":
                    break
                elif q == "/setup":
                    if used_transcript_region:
                        reset_transcript_region()
                        used_transcript_region = False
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
                elif q == "/verbose" or q.startswith("/verbose "):
                    setting = q.partition(" ")[2].strip().casefold()
                    if setting not in {"on", "off"}:
                        print("Использование: /verbose on или /verbose off")
                    else:
                        set_output_mode(verbose=setting == "on")
                        print("Подробный вывод включён." if setting == "on" else "Чистый интерфейс включён.")
                    continue
                elif q == "/debug" or q.startswith("/debug "):
                    setting = q.partition(" ")[2].strip().casefold()
                    if setting not in {"", "on", "off"}:
                        print("Использование: /debug [on|off]")
                    else:
                        enabled = not debug_enabled() if not setting else setting == "on"
                        set_output_mode(debug=enabled)
                        print("Режим отладки включён (секреты скрыты)." if enabled else "Режим отладки выключен.")
                    continue
                elif q in {"/", "/help"}:
                    print("\nДоступные команды:")
                    for cmd, desc in commands.items():
                        print(f"  {cmd:<8} — {desc}")
                    print()
                    continue
                elif q.split(maxsplit=1)[0] == "/report":
                    args = q.split()[1:]
                    compare = bool(args and args[-1] == "compare")
                    if compare:
                        args.pop()
                    if args == ["all"] and not compare:
                        args = ["--all-time"]
                    elif len(args) > 1 or (args and not (args[0].isascii() and args[0].isdigit() and args[0].strip("0"))):
                        print("Использование: /report [число дней] [compare] или /report all")
                        continue
                    if args and args[0] != "--all-time":
                        from datetime import date
                        maximum = (date.today().toordinal() - 1) // (2 if compare else 1)
                        if len(args[0]) > 7 or int(args[0]) > maximum:
                            print("Период выходит за допустимые календарные даты.")
                            continue
                    command = [sys.executable, str(tools.YT_SCRIPT), *(args or ["28"]), "--show-chart"]
                    if compare:
                        command.append("--compare")
                    try:
                        result = subprocess.run(command, cwd=tools.BASE_DIR, timeout=180, check=False)
                        if result.returncode:
                            print(f"Не удалось собрать отчёт (код {result.returncode}).")
                    except subprocess.TimeoutExpired:
                        print("YouTube Analytics не завершил отчёт за 180 секунд.")
                    continue
                elif q == "/new":
                    chat_file, messages = new_chat()
                    print(f"Создан новый чат #{chat_file.stem.removeprefix('chat_')}")
                    continue
                elif q.startswith("/del "):
                    cid = q.split(maxsplit=1)[1].strip()
                    if not (cid.isascii() and cid.isdecimal()):
                        print("Укажи числовой номер чата.")
                        continue
                    target = CHATS_DIR / f"chat_{cid}.json"
                    if target.exists():
                        storage.remove_file(target, root=tools.BASE_DIR)
                        video_contexts.pop(target.stem, None)
                        storage.remove_file(tools.OUT_DIR / ".sessions" / "videos" / (target.stem + ".json"),
                                            root=tools.BASE_DIR, missing_ok=True)
                        print(f"Чат #{cid} удалён")
                        if chat_file == target:
                            chat_file, messages = new_chat()
                            print(f"Открыт новый чат #{chat_file.stem.removeprefix('chat_')}")
                    else:
                        print(f"Чат #{cid} не найден")
                    continue
                elif q == "/chats":
                    selected = select_chat(chat_file)
                    if selected and selected != chat_file:
                        chat_file, messages = load_chat(selected.stem.removeprefix("chat_"))
                        print(f"Открыт чат #{selected.stem.removeprefix('chat_')}")
                    continue
                elif q.startswith("/chat "):
                    cid = q.split(maxsplit=1)[1].strip()
                    if not (cid.isascii() and cid.isdecimal()):
                        print("Укажи числовой номер чата.")
                        continue
                    chat_file, messages = load_chat(cid)
                    print(f"Переключено на чат #{cid}")
                    continue
                if q.startswith("/"):
                    print("Неизвестная команда или неверные аргументы. См. /help.")
                    continue
                context = video_contexts.setdefault(
                    chat_file.stem, VideoContext(tools.OUT_DIR / ".sessions" / "videos" / (chat_file.stem + ".json"))
                )
                try:
                    resume = context.choose(q)
                except ValueError as exc:
                    print(exc)
                    continue
                if resume is None:
                    context.pending = None
                    resume = video_request(q)
                if framed:
                    show_chat_message(q)
                turn = [{"role": "user", "content": q}]
                selection = None
                for round_num in range(9):
                    try:
                        if round_num == 0 and resume is not None:
                            from types import SimpleNamespace
                            call = SimpleNamespace(
                                id="video_selection",
                                function=SimpleNamespace(name="yt_analytics", arguments=resume),
                            )
                            assistant = {"role": "assistant", "content": "", "tool_calls": [{
                                "id": call.id, "type": "function",
                                "function": {"name": "yt_analytics", "arguments": json.dumps(resume)},
                            }]}
                            reply = SimpleNamespace(message=SimpleNamespace(tool_calls=[call]), assistant_message=assistant)
                        else:
                            history = [dict(messages[0], content=system_message(SYSTEM, brain)), *messages[1:]]
                            if context.context_message():
                                history.append(context.context_message())
                            reply = brain.ask([*history, *turn], allow_tools=round_num < 8)
                    except KeyboardInterrupt:
                        print("Ответ отменён.")
                        break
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
                            except json.JSONDecodeError as exc:
                                raise ValueError("Некорректные аргументы инструмента") from exc

                        show_tool_call(name, args, round_num + 1)
                        if tool_fn is None:
                            result = f"{name} неизвестен"
                        else:
                            try:
                                result = tool_fn(**args)
                            except Exception as exc:  # noqa: BLE001 — граница вызова инструмента
                                result = f"Ошибка инструмента: {exc}"
                        if name == "yt_analytics" and isinstance(result, str):
                            options = context.receive(args, result)
                            if options is not None:
                                selection = options
                                print(selection)
                                turn.append({"role": "assistant", "content": selection})
                                break
                        show_tool_result(str(result))

                        tm = {"role": "tool", "content": str(result)}
                        if backend == "ollama":
                            tm["tool_name"] = name
                        if getattr(call, "id", None):
                            tm["tool_call_id"] = call.id
                        turn.append(tm)
                    if selection is not None:
                        break

                completed = [turn[0]]
                if turn[-1]["role"] == "assistant":
                    completed.append(turn[-1])
                clean = [
                    {"role": message["role"], "content": message["content"]}
                    for message in [*messages[1:], *completed]
                    if message["role"] in {"user", "assistant"} and message.get("content")
                ][-6:]
                try:
                    sessions_update.atomic_write_json(chat_file, clean)
                except Exception as exc:  # noqa: BLE001 — повреждённая/недоступная история не должна закрывать чат
                    print(f"Не удалось сохранить историю ({type(exc).__name__}); чат остаётся доступен в памяти.")
                messages = [messages[0], *clean]
                try:
                    sessions_update.touch(q)
                except (OSError, ValueError) as exc:
                    print(f"Не удалось обновить данные сессии: {exc}")
            except (APIError, OSError, RuntimeError, ValueError) as e:
                print(f"Ошибка ({backend}, {brain.MODEL}): {e}")
            except (EOFError, KeyboardInterrupt):
                print("\nВыход.")
                break
            except Exception as e:  # noqa: BLE001 — граница одного запроса пользователя
                print(f"Неожиданная ошибка ({type(e).__name__}); Kakapo продолжает работать.")
    finally:
        if used_transcript_region:
            reset_transcript_region()
        sessions_update.end()


if __name__ == "__main__":
    main()
