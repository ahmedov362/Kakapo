import json
import os
import re
import shutil
import subprocess
import sys
from base64 import b64encode
from collections import deque
from contextlib import contextmanager
from contextvars import ContextVar
from io import StringIO
from pathlib import Path

from prompt_toolkit.filters import Condition, is_done
from prompt_toolkit.formatted_text import ANSI, to_formatted_text
from prompt_toolkit.formatted_text.utils import fragment_list_to_text, split_lines
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.layout import (
    ConditionalContainer,
    FormattedTextControl,
    HSplit,
    Window,
)
from prompt_toolkit.layout.dimension import Dimension
from prompt_toolkit.layout.layout import walk
from prompt_toolkit.mouse_events import MouseButton, MouseEventType
from prompt_toolkit.shortcuts.choice_input import ChoiceInput
from prompt_toolkit.styles import Style
from rich.console import Console
from rich.markdown import Markdown
from rich.padding import Padding
from rich.panel import Panel
from rich.text import Text

import storage
from path_display import display_path
from terminal_text import plain_text

LOGO = """████    ████  ████████      ████    ████    ████████    ██████████      ████████
████  ████    ████    ████  ████  ████    ████    ████  ████    ████  ████    ████
████████      ████    ████  ████████      ████    ████  ████    ████  ████    ████
██████        ████████████  ██████        ████████████  ██████████    ████    ████
████████      ████    ████  ████████      ████    ████  ████          ████    ████
████  ████    ████    ████  ████  ████    ████    ████  ████          ████    ████
████    ████  ████    ████  ████    ████  ████    ████  ████            ████████"""


CHAT_STYLE = Style.from_dict(
    {
        "composer": "bg:#243120",
        "prompt": "bold #c7ef74",
        "placeholder": "#83977a",
        "bottom-toolbar": "noreverse #a9ba9d bg:default",
    }
)


class SharedScreenOutput:
    def __init__(self, output):
        self.output = output

    def __getattr__(self, name):
        return getattr(self.output, name)

    def enter_alternate_screen(self):
        pass

    def quit_alternate_screen(self):
        pass


_chat_transcript = ContextVar("chat_transcript", default=None)


def show_notice(renderable, *, console=None, flush=False):
    transcript = _chat_transcript.get()
    if transcript is not None:
        transcript.append(renderable)
    console = console if console is not None else Console()
    console.print(renderable, markup=False, highlight=False)
    if flush:
        console.file.flush()


@contextmanager
def chat_screen(session, transcript=None):
    if session is None:
        yield
        return
    renderer = session.app.renderer
    output = renderer.output
    output.enter_alternate_screen()
    renderer.output = SharedScreenOutput(output)
    token = _chat_transcript.set(transcript)
    try:
        yield
    finally:
        _chat_transcript.reset(token)
        renderer.output = output
        output.enable_autowrap()
        output.show_cursor()
        output.quit_alternate_screen()
        output.flush()


_OSC_LINK = re.compile(r"\x1b\]8;[^\x07\x1b]*(?:\x07|\x1b\\)")


def render_history_lines(transcript, width):
    rendered = StringIO()
    console = Console(file=rendered, width=max(1, width), force_terminal=True)
    for entry in transcript:
        console.print(entry, markup=False, highlight=False)
    return _OSC_LINK.sub("", rendered.getvalue()).split("\n")[:-1]


def show_waiting_history(session, transcript) -> None:
    output = session.app.output
    size = output.get_size()
    lines = render_history_lines(transcript, size.columns)
    output.enable_autowrap()
    output.cursor_goto(0, 0)
    output.erase_down()
    output.flush()
    # Leave space for the waiting notice and the first line of streamed output.
    visible = lines[-max(0, size.rows - 2) :] if size.rows > 2 else []
    if visible:
        sys.stdout.write("\n".join(visible) + "\n")
    Console().print("Ожидаю ответ…", style="dim")


def dock_chat_prompt(session, transcript: deque):
    app = session.app
    app.full_screen = app.renderer.full_screen = True
    rendered_width = 0
    rendered_entry = None
    lines = []
    offset = 0
    visible_start = 0
    anchor = cursor = None
    dragging = False

    inline_layout = app.layout.container
    for container in walk(inline_layout):
        if (
            isinstance(container, ConditionalContainer)
            and isinstance(container.content, Window)
            and container.content.style == "class:bottom-toolbar"
        ):
            container.filter &= Condition(lambda: app.output.get_size().rows >= 3)
    composer = HSplit(
        [
            ConditionalContainer(
                Window(height=1),
                ~is_done & Condition(lambda: app.output.get_size().rows >= 6),
            ),
            app.layout.container,
        ],
        style="class:composer",
    )

    def composer_height():
        size = app.output.get_size()
        height = composer.preferred_height(size.columns, size.rows).preferred
        return Dimension.exact(min(height, size.rows))

    def history_text():
        nonlocal \
            rendered_width, \
            rendered_entry, \
            lines, \
            offset, \
            visible_start, \
            anchor, \
            cursor, \
            dragging
        size = app.output.get_size()
        latest = transcript[-1] if transcript else None
        # A new prompt starts at the latest message. Width changes reflow
        # the original renderables instead of reusing terminal screen rows.
        if rendered_width != size.columns or rendered_entry is not latest:
            lines = render_history_lines(transcript, size.columns)
            if rendered_entry is not latest:
                offset = 0
            anchor = cursor = None
            dragging = False
            rendered_width, rendered_entry = size.columns, latest
        height = max(0, size.rows - composer_height().max)
        offset = min(offset, max(0, len(lines) - height))
        end = len(lines) - offset
        visible_start = max(0, end - height)
        fragments = to_formatted_text(ANSI("\n".join(lines[visible_start:end])))
        if anchor is None or anchor == cursor:
            return fragments
        first, last = sorted((anchor, cursor))
        highlighted = []
        for row, fragments in enumerate(split_lines(fragments), visible_start):
            if row > visible_start:
                highlighted.append(("", "\n"))
            column = 0
            for style, text in fragments:
                start = (
                    min(len(text), max(0, first[1] - column)) if row == first[0] else 0
                )
                stop = (
                    min(len(text), max(0, last[1] - column))
                    if row == last[0]
                    else len(text)
                )
                if first[0] <= row <= last[0] and start < stop:
                    highlighted.extend(
                        [
                            (style, text[:start]),
                            (style + " reverse", text[start:stop]),
                            (style, text[stop:]),
                        ]
                    )
                else:
                    highlighted.append((style, text))
                column += len(text)
        return highlighted

    def scroll_history(rows):
        nonlocal offset
        offset = max(0, offset + rows)
        app.invalidate()

    def composer_mouse_handler(original):
        def handle(event):
            if app.full_screen and event.event_type == MouseEventType.SCROLL_UP:
                scroll_history(3)
                return None
            if app.full_screen and event.event_type == MouseEventType.SCROLL_DOWN:
                scroll_history(-3)
                return None
            return original(event)

        return handle

    for container in walk(composer):
        if isinstance(container, Window):
            control = container.content
            control.mouse_handler = composer_mouse_handler(control.mouse_handler)

    class HistoryControl(FormattedTextControl):
        def mouse_handler(self, mouse_event):
            nonlocal anchor, cursor, dragging
            point = (visible_start + mouse_event.position.y, mouse_event.position.x)
            if mouse_event.event_type == MouseEventType.SCROLL_UP:
                scroll_history(3)
            elif mouse_event.event_type == MouseEventType.SCROLL_DOWN:
                scroll_history(-3)
            elif (
                mouse_event.event_type == MouseEventType.MOUSE_DOWN
                and mouse_event.button == MouseButton.LEFT
            ):
                anchor = cursor = point
                dragging = True
            elif dragging and mouse_event.event_type in {
                MouseEventType.MOUSE_MOVE,
                MouseEventType.MOUSE_UP,
            }:
                cursor = point
                dragging = mouse_event.event_type != MouseEventType.MOUSE_UP
            else:
                return NotImplemented
            return None

    @session.key_bindings.add(
        "c-c", filter=Condition(lambda: anchor is not None and anchor != cursor)
    )
    def copy_history(event):
        nonlocal anchor, cursor
        first, last = sorted((anchor, cursor))
        selected = []
        for row in range(first[0], min(last[0] + 1, len(lines))):
            text = fragment_list_to_text(to_formatted_text(ANSI(lines[row])))
            selected.append(
                text[
                    first[1] if row == first[0] else 0 : last[1]
                    if row == last[0]
                    else None
                ]
            )
        text = "\n".join(selected)
        event.app.clipboard.set_text(text)
        wayland = os.environ.get("WAYLAND_DISPLAY") and shutil.which("wl-copy")
        x11 = os.environ.get("DISPLAY") and shutil.which("xclip")
        command = (
            [wayland] if wayland else [x11, "-selection", "clipboard"] if x11 else None
        )
        copied = False
        if command:
            try:
                subprocess.run(
                    command,
                    input=text.encode(),
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    check=True,
                    timeout=1,
                )
                copied = True
            except (OSError, subprocess.SubprocessError):
                pass
        if not copied:
            encoded = b64encode(text.encode()).decode("ascii")
            event.app.output.write_raw(f"\x1b]52;c;{encoded}\x07")
            event.app.output.flush()
        anchor = cursor = None

    @session.key_bindings.add("pageup")
    def previous_page(event):
        scroll_history(max(1, event.app.output.get_size().rows - 4))

    @session.key_bindings.add("pagedown")
    def next_page(event):
        scroll_history(-max(1, event.app.output.get_size().rows - 4))

    @session.key_bindings.add("f2")
    def toggle_mouse(event):
        session.mouse_support = not session.mouse_support
        event.app.invalidate()

    app.layout.container = HSplit(
        [
            Window(HistoryControl(history_text, show_cursor=False), wrap_lines=False),
            HSplit([composer], height=composer_height),
        ]
    )
    return inline_layout


_menu_style = Style.from_dict(
    {
        "frame.border": "#708b53",
        "selected-option": "bold #c7ef74",
        "bottom-toolbar": "noreverse #cad5c2 bg:#243120",
    }
)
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
    if safe_command != command:
        Console().print(
            Text(
                "Команда содержит скрытые управляющие символы. Запуск отменён.",
                style="yellow",
            )
        )
        return False

    if len(safe_command) > 700:
        Console().print(
            Text(
                "Команда длиннее 700 символов. Подтверждение отменено: разбей её на более короткие команды.",
                style="yellow",
            )
        )
        return False
    title = [
        ("bold", "Разрешить запуск команды?\n"),
        ("", f"{safe_command!r}\n"),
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


def show_banner(backend: str, model: str):
    console = Console()
    details = Text.assemble(
        (plain_text(backend), "green"),
        " · ",
        (plain_text(model), "bold"),
        "\n",
        ("Рабочая папка: ", "dim"),
        plain_text(display_path(Path(__file__).resolve().parent)),
        "\n",
        ("/help", "bold green"),
        " — команды чата",
    )
    if console.width > max(map(len, LOGO.splitlines())):
        details = Text.assemble((LOGO, "bold green"), "\n\n", details)
    banner = Padding(
        Panel(
            details,
            title="Kakapo",
            title_align="left",
            border_style="green",
            expand=False,
        ),
        (0, 1, 0, 0),
        expand=False,
    )
    console.print(banner)
    return banner


def select_chat(current: Path) -> Path | None:
    paths = {
        current,
        *(
            current.parent / name
            for name in storage.list_directory(current.parent)
            if name.startswith("chat_") and name.endswith(".json")
        ),
    }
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
        return (
            TransientChoice(
                message="Переключиться в чат",
                options=options,
                default=current,
                style=_menu_style,
                key_bindings=_menu_keys,
                show_frame=~is_done,
                bottom_toolbar=" ↑/↓ Выбор · Enter Открыть · Esc Назад ",
            ).prompt()
            or None
        )
    except (EOFError, KeyboardInterrupt):
        return None


def show_tool_call(name: str, arguments, round_number: int) -> None:
    if DEBUG and not VERBOSE:
        show_notice(
            Text(
                plain_text(f"  ◆ {name} · шаг {round_number}"),
                style="dim",
            )
        )
        return
    if not VERBOSE:
        return
    if (
        name == "shell"
        and isinstance(arguments, dict)
        and isinstance(arguments.get("command"), str)
    ):
        preview = plain_text(arguments["command"]).replace("\n", "\\n")
    else:
        preview = plain_text(json.dumps(arguments, ensure_ascii=False))
    if len(preview) > 800:
        preview = preview[:799] + "…"
    show_notice(
        Text.assemble(
            (f"  ◆ {plain_text(name)}", "bold green"),
            (f"  ·  шаг {round_number}", "dim"),
            ("\n    " + preview, "dim"),
        )
    )


def show_tool_result(result: str) -> None:
    if not VERBOSE:
        return
    preview = plain_text(result).strip()
    lines = preview.splitlines()
    excerpt = "\n    ".join(lines[:12])
    truncated = len(lines) > 12 or len(excerpt) > 1600
    show_notice(
        Text.assemble(
            ("  ↳ ", "green"),
            excerpt[:1600] or "(пустой вывод)",
            ("…" if truncated else "", "dim"),
        )
    )


def show_chat_message(message: str, *, display: bool = True):
    panel = Padding(
        Panel(
            Text(plain_text(message)),
            title="Вы",
            title_align="left",
            border_style="green",
            width=72,
            expand=False,
        ),
        (0, 1, 0, 0),
        expand=False,
    )
    if display:
        Console().print(panel)
    return panel


def render_answer(message: str) -> Padding:
    return Padding(
        Panel(
            Markdown(plain_text(message)),
            title="Kakapo",
            title_align="left",
            border_style="green",
            width=88,
        ),
        (0, 1, 0, 0),
        expand=False,
    )


def show_stats(console: Console, elapsed: float, completion_tokens: int | None) -> None:
    if not VERBOSE and not DEBUG:
        return
    details = f"  {elapsed:.1f} с"
    if completion_tokens is not None:
        details += f"  ·  {completion_tokens} токенов"
    show_notice(Text(plain_text(details), style="dim"), console=console)


def show_debug(provider: str, elapsed: float, status: int | None = None) -> None:
    if not DEBUG:
        return
    http = f"HTTP {status}" if isinstance(status, int) else "HTTP status недоступен"
    show_notice(
        Text(
            plain_text(
                f"[debug] {http} · Latency: {elapsed * 1000:.0f}ms · Provider: {provider}"
            ),
            style="dim",
        )
    )


def set_output_mode(*, verbose: bool | None = None, debug: bool | None = None) -> None:
    global VERBOSE, DEBUG
    if verbose is not None:
        VERBOSE = verbose
    if debug is not None:
        DEBUG = debug


def debug_enabled() -> bool:
    return DEBUG
