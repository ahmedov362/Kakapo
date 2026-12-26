import json
import os
import sys
from contextlib import contextmanager
from pathlib import Path

from prompt_toolkit.filters import is_done
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.shortcuts.choice_input import ChoiceInput
from prompt_toolkit.styles import Style
from rich.console import Console
from rich.markdown import Markdown
from rich.panel import Panel
from rich.text import Text

import storage
from terminal_text import plain_text

LOGO = """████    ████  ████████      ████    ████    ████████    ██████████      ████████
████  ████    ████    ████  ████  ████    ████    ████  ████    ████  ████    ████
████████      ████    ████  ████████      ████    ████  ████    ████  ████    ████
██████        ████████████  ██████        ████████████  ██████████    ████    ████
████████      ████    ████  ████████      ████    ████  ████          ████    ████
████  ████    ████    ████  ████  ████    ████    ████  ████          ████    ████
████    ████  ████    ████  ████    ████  ████    ████  ████            ████████"""


CHAT_STYLE = Style.from_dict({
    "frame.border": "#708b53",
    "prompt": "bold #c7ef74",
    "placeholder": "#83977a",
    "bottom-toolbar": "noreverse #a9ba9d bg:default",
})

_menu_style = Style.from_dict({
    "frame.border": "#708b53",
    "selected-option": "bold #c7ef74",
    "bottom-toolbar": "noreverse #cad5c2 bg:#243120",
})
_menu_keys = KeyBindings()

# Keep the normal chat view quiet. These flags are changed by slash commands.
VERBOSE = False
DEBUG = False


@_menu_keys.add("escape")
def _cancel_menu(event):
    event.app.exit(result=False)


class TransientChoice(ChoiceInput):
    def _create_application(self):
        app = super()._create_application()
        app.erase_when_done = True
        return app


def confirm_command(command: str, directory: Path, note: str = "") -> bool:
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        return False

    safe_command = plain_text(command)
    if len(safe_command) > 700:
        preview = f"{safe_command[:400]} …(обрезано, всего {len(safe_command)} символов)… {safe_command[-200:]}"
    else:
        preview = safe_command
    title = [
        ("bold", "Разрешить запуск команды?\n"),
        ("", f"{preview!r}\n"),
        ("", f"Рабочая папка: {str(directory)!r}\n"),
    ]
    if note:
        title.append(("", plain_text(note) + "\n"))
    try:
        return TransientChoice(
            message=title,
            options=[(False, "Отмена"), (True, "Выполнить один раз")],
            default=False,
            show_frame=~is_done,
            style=_menu_style,
            key_bindings=_menu_keys,
            bottom_toolbar=" ↑/↓ Выбор · Enter Подтвердить · Esc Отмена ",
        ).prompt()
    except (EOFError, KeyboardInterrupt):
        return False


@contextmanager
def chat_input_at_bottom(framed: bool):
    if not framed:
        yield
        return

    rows = os.get_terminal_size(sys.stdout.fileno()).lines
    # Keep the transcript cursor while prompt_toolkit paints the composer.
    sys.stdout.write(f"\x1b7\x1b[r\x1b[{rows - 3};1H")
    sys.stdout.flush()
    try:
        yield
    finally:
        rows = os.get_terminal_size(sys.stdout.fileno()).lines
        # Reserve four rows for the next composer and its status line.
        if rows >= 6:
            sys.stdout.write(f"\x1b[1;{rows - 4}r")
        sys.stdout.write("\x1b8")
        sys.stdout.flush()


def reset_transcript_region() -> None:
    sys.stdout.write("\x1b7\x1b[r\x1b8")
    sys.stdout.flush()


def show_banner(backend: str, model: str) -> None:
    console = Console()
    if sys.stdin.isatty() and sys.stdout.isatty() and os.environ.get("TERM") != "dumb":
        # Reset scroll margins, clear the visible screen, and home the cursor.
        sys.stdout.write("\x1b[r\x1b[2J\x1b[H")
        sys.stdout.flush()
    details = Text.assemble(
        (plain_text(backend), "green"), " · ", (plain_text(model), "bold"), "\n",
        ("Рабочая папка: ", "dim"), plain_text(Path(__file__).resolve().parent), "\n",
        ("/help", "bold green"), " — команды чата",
    )
    # The panel uses two border columns and one padding column on each side.
    if console.width - 4 >= max(map(len, LOGO.splitlines())):
        details = Text.assemble((LOGO, "bold green"), "\n\n", details)
    console.print(Panel(details, title="Kakapo", title_align="left", border_style="green"))


def select_chat(current: Path) -> Path | None:
    paths = {current, *(current.parent / name for name in storage.list_directory(current.parent)
                        if name.startswith("chat_") and name.endswith(".json"))}
    ids = {p: p.stem.removeprefix("chat_") for p in paths}
    ordered = sorted(paths, key=lambda p: (len(ids[p]), ids[p]))
    options = [
        (p, f"Чат #{plain_text(ids[p])}" + (" · текущий" if p == current else ""))
        for p in ordered
    ]
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        for _, label in options:
            print(label)
        return None
    try:
        return TransientChoice(
            message="Переключиться в чат",
            options=options,
            default=current,
            style=_menu_style,
            key_bindings=_menu_keys,
            show_frame=~is_done,
            bottom_toolbar=" ↑/↓ Выбор · Enter Открыть · Esc Назад ",
        ).prompt() or None
    except (EOFError, KeyboardInterrupt):
        return None


def show_tool_call(name: str, arguments, round_number: int) -> None:
    if DEBUG and not VERBOSE:
        Console().print(Text(
            plain_text(f"  ◆ {name} · шаг {round_number}"), style="dim",
        ))
        return
    if not VERBOSE:
        return
    if name == "shell" and isinstance(arguments, dict) and isinstance(arguments.get("command"), str):
        preview = plain_text(arguments["command"]).replace("\n", "\\n")
    else:
        preview = plain_text(json.dumps(arguments, ensure_ascii=False))
    if len(preview) > 800:
        preview = preview[:799] + "…"
    Console().print(Text.assemble(
        (f"  ◆ {plain_text(name)}", "bold green"), (f"  ·  шаг {round_number}", "dim"),
        ("\n    " + preview, "dim"),
    ))


def show_tool_result(result: str) -> None:
    if not VERBOSE:
        return
    preview = plain_text(result).strip()
    lines = preview.splitlines()
    excerpt = "\n    ".join(lines[:12])
    truncated = len(lines) > 12 or len(excerpt) > 1600
    Console().print(Text.assemble(
        ("  ↳ ", "green"), excerpt[:1600] or "(пустой вывод)",
        ("…" if truncated else "", "dim"),
    ))


def show_chat_message(message: str) -> None:
    Console().print(Panel(
        Text(plain_text(message)),
        title="Вы",
        title_align="left",
        border_style="green",
        expand=True,
    ))


def render_answer(message: str) -> Panel:
    return Panel(
        Markdown(plain_text(message)),
        title="Kakapo",
        title_align="left",
        border_style="green",
    )


def show_stats(console: Console, elapsed: float, completion_tokens: int | None) -> None:
    if not VERBOSE and not DEBUG:
        return
    details = f"  {elapsed:.1f} с"
    if completion_tokens is not None:
        details += f"  ·  {completion_tokens} токенов"
    console.print(Text(plain_text(details), style="dim"))


def show_debug(provider: str, elapsed: float, status: int | None = None) -> None:
    if not DEBUG:
        return
    http = f"HTTP {status}" if isinstance(status, int) else "HTTP status недоступен"
    Console().print(Text(
        plain_text(f"[debug] {http} · Latency: {elapsed * 1000:.0f}ms · Provider: {provider}"),
        style="dim",
    ))


def set_output_mode(*, verbose: bool | None = None, debug: bool | None = None) -> None:
    global VERBOSE, DEBUG
    if verbose is not None:
        VERBOSE = verbose
    if debug is not None:
        DEBUG = debug


def debug_enabled() -> bool:
    return DEBUG
