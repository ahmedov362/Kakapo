import io
import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Literal

from PIL import Image

from tui import confirm_command

BASE_DIR = Path(__file__).resolve().parent

OUT_DIR = BASE_DIR / "out"

YT_SCRIPT = BASE_DIR / "yt_analytics.py"


def show_any_image(path: str | Path, width: int = 55) -> str:
    """Выводит картинку любого формата (включая SVG) в терминал.

    Args:
        path: путь к картинке (с ~, относительный или абсолютный)
        width: ширина картинки в символах терминала (по умолчанию 80)

    Returns:
        статус выполнения или текст ошибки
    """
    try:
        file_path = (BASE_DIR / Path(path).expanduser())

        if not file_path.exists():
            return f"Ошибка: файл не найден ({file_path})"

        unavailable = f"Просмотр изображения в этом терминале недоступен. Файл: {file_path.resolve()}"
        if not sys.stdout.isatty() or not (
            os.environ.get("KITTY_WINDOW_ID") or os.environ.get("TERM") == "xterm-kitty"
            or os.environ.get("TERM_PROGRAM") in {"WezTerm", "iTerm.app", "Konsole"}
            or os.environ.get("KONSOLE_VERSION")
        ):
            return unavailable

        from term_image.image import AutoImage, GraphicsImage
        from wand.image import Image as WandImage

        with WandImage(filename=str(file_path)) as img:
            png_bytes = img.make_blob("png")

        with Image.open(io.BytesIO(png_bytes)) as pil_img:
            terminal = shutil.get_terminal_size()
            image = AutoImage(pil_img, width=max(1, min(width, terminal.columns - 1)))
            if not isinstance(image, GraphicsImage):
                return unavailable
            max_height = max(1, terminal.lines - 8)
            if image.rendered_height > max_height:
                image.height = max_height
            image.draw(h_align="left", pad_height=1, animate=False)

        return "Картинка успешно выведена"

    except Exception as e:  # noqa: BLE001 — граница сторонних библиотек изображений
        return f"Ошибка при открытии изображения: {e}"

def protected_name(path: Path) -> bool:
    name = path.name.casefold()
    split_name = re.sub(r"([a-z])([A-Z])", r"\1_\2", path.name).casefold()
    words = re.findall(r"[a-z]+", split_name)
    joined = "".join(words)
    protected = {"secret", "secrets", "token", "tokens", "password", "passwords",
                 "credentials", "apikey", "passwd", "privatekey", "keyfile"}
    compounds = ("apikey", "secretkey", "accesstoken", "refreshtoken", "privatekey",
                 "accesskey", "keyfile", "mytoken")
    return (name in {"env", ".gitignore", "id_rsa", "id_ed25519", "id_dsa", "id_ecdsa"}
            or name.startswith(".env") or any(word in protected for word in words)
            or any(part in joined for part in compounds))



def read_file(path):
    """Читает текстовый файл (до 3000 символов).

    Внешние пути требуют подтверждения; имена секретов, ключей, токенов, паролей,
    `.env` и `.gitignore` запрещены.

    Args:
        path: путь к файлу.

    Returns:
        Содержимое, отказ или ошибка.
    """
    try:
        full_path = (BASE_DIR / Path(path).expanduser()).resolve()
        base_dir = BASE_DIR.resolve()

        if protected_name(full_path):
            return "Отказано в доступе"

        if not full_path.is_relative_to(base_dir):
            try:
                answer = input(
                    f"Путь вне каталога проекта ({full_path}). "
                    "Разрешить чтение? [N/y] "
                ).strip().lower()
            except (EOFError, KeyboardInterrupt):
                return "Отказано в доступе"

            if answer != "y":
                return "Пользователь отказал в чтении"

        content = full_path.read_text(encoding="utf-8")
        if len(content) > 3000:
            content = content[:3000] + f"\n...(обрезано, всего {len(content)} символов)"
        return content

    except (FileNotFoundError, PermissionError, UnicodeDecodeError) as e:
        return str(e)
    except (OSError, RuntimeError) as e:
        return f"Ошибка пути: {e}"

def yt_analytics(
    days: int = 28,
    report: str = "overview",
    start_date: str | None = None,
    end_date: str | None = None,
    video_id: str | None = None,
    second_video: str | None = None,
    show_chart: bool = True,
    all_time: bool = False,
) -> str:
    """Возвращает отчёт YouTube Analytics для анализа моделью."""
    sections = {"overview", "channel", "top", "traffic", "daily", "compare", "video-compare"}
    if report == "overview" and video_id:
        report = "video-compare" if second_video else "daily"
    if report not in sections:
        return "Выбери отчёт: overview, channel, top, traffic, daily, compare или video-compare."
    if type(days) is not int or days < 1:
        return "Укажи целое число дней не меньше 1."
    if bool(start_date) != bool(end_date):
        return "Укажи обе даты в формате YYYY-MM-DD."
    cmd = [sys.executable, str(YT_SCRIPT), str(days), "--no-browser", "--section",
           "traffic" if report == "compare" else report]
    if report == "compare":
        cmd.append("--compare")
    if start_date and end_date:
        cmd.extend(["--from-date=" + start_date, "--to-date=" + end_date])
    if all_time:
        if start_date or end_date:
            return "Для всей истории не указывай start_date и end_date."
        cmd.append("--all-time")
    if video_id:
        cmd.append("--video=" + video_id)
    if second_video:
        if report != "video-compare":
            return "Для второго видео выбери отчёт video-compare."
        cmd.extend(["--video-b=" + second_video])
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=90, check=False)
        if result.returncode:
            if "Настрой OAuth" in result.stderr:
                return result.stderr.strip()
            if result.returncode == 2:
                return result.stderr.splitlines()[-1] if result.stderr else "Проверь параметры отчёта."
            if result.stderr.startswith("YouTube API HTTP "):
                return result.stderr.strip()
            return f"YouTube Analytics не смог собрать отчёт (код {result.returncode})."
        output = result.stdout.strip()
        if show_chart and sys.stdout.isatty():
            chart_paths = re.findall(r"^График: (.+)$", output, flags=re.MULTILINE)
            for chart_path in chart_paths:
                display_result = show_any_image(chart_path, width=55)
                if display_result != "Картинка успешно выведена":
                    output += f"\n{display_result}"
        return output
    except subprocess.TimeoutExpired:
        return "YouTube API не ответил за 90 секунд."


def write_file(path: str, content: str, mode: Literal["w", "a"] = "w") -> str:
    """Записывает или дозаписывает текст в файл.

    РАЗРЕШЕНО писать ТОЛЬКО в /out/.
    Любой другой путь — отказ. Создает родительские папки при необходимости.

    Args:
        path: путь к файлу (с ~ или абсолютный)
        content: текст, который нужно записать
        mode: режим записи — "w" для полной перезаписи (по умолчанию) или "a" для дозаписи в конец файла

    Returns:
        строка-подтверждение с размером записанных данных, либо отказ, либо текст ошибки
    """
    if mode not in ("w", "a"):
        return "Ошибка: параметр mode должен быть 'w' или 'a'"

    p = (BASE_DIR / Path(path).expanduser()).resolve()
    allowed_dirs = (
        OUT_DIR,
    )

    if not any(p.is_relative_to(d.resolve()) for d in allowed_dirs):
        return "Запись разрешена только в каталоге out/."

    if any(p.is_relative_to(OUT_DIR / directory) for directory in (".chats", ".sessions")):
        return "Служебный каталог Kakapo защищён от записи."

    try:
        if protected_name(p):
            return "Отказано в доступе"

        p.parent.mkdir(parents=True, exist_ok=True)

        with p.open(mode, encoding="utf-8") as f:
            f.write(content)
        action = "дописано" if mode == "a" else "записано"
        return f"OK: {action} {len(content)} символов в {p}"
    except OSError as e:
        return f"Ошибка записи файла: {e}"



def shell(command: str) -> str:
    """Выполняет безопасную shell-команду и возвращает вывод.

    Разрешены только: ls, pwd, date, echo whoami.
    Остальные команды требуют интерактивного подтверждения, если они не заблокированы.
    Вывод усекается до 2000 символов. Выполняется из папки Kakapo/.

    Args:
        command: строка с командой, например "ls" или "cat README.md"

    Returns:
        вывод команды, либо сообщение об отказе/ошибке
    """
    BLACKLIST_CMDS = {
    "sudo",
    "su",
    "doas",
    "mkfs",
    "dd",
    "fdisk",
    "parted",
    "wipefs",
    "shutdown",
    "poweroff",
    "halt",
    "chmod",
    "chown",
    }

    BLACKLIST_FLAGS = {
        "-delete",
        "-exec",
        "-execdir",
        "--no-preserve-root",
        "--hard",
        "-rf",
        "-fr",
        "-r",
        "-R",
        "--recursive",
        "--force",
    }


    try:
        allowed_commands = ["ls","pwd","date","echo","whoami"]
        lexer = shlex.shlex(command, posix=True, punctuation_chars="|&;<>")
        lexer.whitespace_split = True
        lexer.commenters = ""
        cmd = list(lexer)
        if any(arg in {"|", "||", "&&", ">", ">>", "<", ";"} for arg in cmd):
            return "Пайпы и перенаправления не поддерживаются."
        for i, arg in enumerate(cmd):
            if arg.startswith("~"):
                cmd[i] = str(Path(arg).expanduser())
        if not cmd:
            return "Пустая строка!"
        elif Path(cmd[0]).name in BLACKLIST_CMDS:
            return "Эту команду нельзя использовать!"
        if len(cmd) == 2 and cmd[0] == "grep" and not cmd[1].startswith("-"):
            cmd = ["grep", "-r", cmd[1], "."]
        approval_command = shlex.join(cmd)
        search_note = ""
        if (len(cmd) == 4 and cmd[0] == "grep" and cmd[1] in {"-r", "--recursive"}
                and not cmd[2].startswith("-") and cmd[3] in {".", "./"}):
            search_note = "Поиск по текстовым файлам проекта с исключением служебных путей."
            cmd = [
                "grep", "-rIn", "--exclude-dir=.?*", "--exclude-dir=out",
                "--exclude-dir=__pycache__", "--exclude=.*", "--exclude=*[sS][eE][cC][rR][eE][tT]*",
                "--exclude=*[tT][oO][kK][eE][nN]*", "--exclude=*[pP][aA][sS][sS][wW][oO][rR][dD]*",
                "--exclude=*credentials*", "--exclude=profile.txt", "-e", cmd[2], "--", ".",
            ]
        elif any(arg in BLACKLIST_FLAGS - {"-r", "-R"} for arg in cmd[1:]) or (
            Path(cmd[0]).name in {"rm", "grep", "chown", "chmod"}
            and any(re.fullmatch(r"-[A-Za-z]*[rR][A-Za-z]*", arg) for arg in cmd[1:])
        ):
            return "Этот флаг нельзя использовать!"
        if not sys.stdin.isatty() and cmd[0] not in allowed_commands:
            return "Для подтверждения команды нужен интерактивный терминал."
        if (cmd[0] not in allowed_commands or (cmd[0] == "ls" and len(cmd) > 1)) and not confirm_command(approval_command, BASE_DIR, search_note):
            return "Пользователь отказал в выполнении команды."

        r = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=15, cwd=BASE_DIR, check=False)
        out = "\n".join(part.rstrip() for part in (r.stdout, r.stderr) if part)
        if len(out) > 2000:
            out = out[:2000] + f"\n...(обрезано, всего {len(out)} символов)"
        if r.returncode == 1 and not out and (cmd[0] == "grep" or cmd[:2] == ["git", "grep"]):
            return "Совпадений нет среди проверенных файлов. Скрытые и служебные файлы исключены из поиска по проекту."
        if r.returncode != 0:
            return f"Ошибка! Код: {r.returncode}: {out.strip() or 'команда не вернула пояснение'}"
        return out or "Команда завершена без вывода."
    except (OSError, ValueError, UnicodeError, subprocess.SubprocessError) as e:
        return f"Произошла ошибка: {e}"
