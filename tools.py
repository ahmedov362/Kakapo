import io
import os
import re
import shlex
import shutil
import stat
import subprocess
import sys
import time
import unicodedata
from contextvars import ContextVar
from datetime import date
from pathlib import Path
from typing import Literal

from PIL import Image

import storage
from analytics_protocol import (
    AUDIENCE_SECTIONS,
    MAX_EXPLICIT_RANGE_DAYS,
    MAX_RESULT_BYTES,
    TRAFFIC_DETAIL_SOURCES,
    AnalyticsResult,
    decode_result,
)
from bounded_process import OutputLimitExceeded, run_bounded
from path_display import display_path
from tui import confirm_command

BASE_DIR = Path(__file__).resolve().parent

OUT_DIR = BASE_DIR / "out"

YT_SCRIPT = BASE_DIR / "yt_analytics.py"

DEFAULT_IMAGE_WIDTH = 75
MAX_IMAGE_WIDTH = 120
IMAGE_WIDTH = DEFAULT_IMAGE_WIDTH
image_display = ContextVar("image_display", default=None)


def plot_chart(kind, title, labels, values, unit=""):
    """Build and display a PNG chart from numeric report data."""
    if os.environ.get("KAKAPO_INSTALL_MODE") == "lite":
        return "Построение PNG доступно в Full. В Lite используй таблицу."
    from chart_builder import build_chart

    try:
        path = build_chart(
            kind, title, labels, values, unit, out_dir=OUT_DIR, root=BASE_DIR
        )
    except ImportError:
        return "Для построения PNG установи Full с matplotlib."
    except (OSError, ValueError) as exc:
        return f"Диаграмма не построена: {exc}"

    label = display_path(path, project_root=BASE_DIR)
    if not sys.stdout.isatty() and image_display.get() is None:
        return f"Диаграмма сохранена: {label}"
    return f"Диаграмма сохранена: {label}\n{show_any_image(path)}"


def set_image_width(width: int) -> None:
    global IMAGE_WIDTH
    if type(width) is not int or not 40 <= width <= MAX_IMAGE_WIDTH:
        raise ValueError(
            f"Ширина изображения должна быть от 40 до {MAX_IMAGE_WIDTH} символов."
        )
    IMAGE_WIDTH = width
    os.environ["KAKAPO_IMAGE_WIDTH"] = str(width)


def draw_terminal_image(path, png_bytes, width=None):
    from image_worker import MAX_OUTPUT, check_size

    if len(png_bytes) > MAX_OUTPUT:
        raise ValueError("Изображение превышает допустимый размер PNG.")
    with Image.open(io.BytesIO(png_bytes), formats=["PNG"]) as pil_img:
        check_size(*pil_img.size)
        terminal = shutil.get_terminal_size()
        requested_width = width
        if requested_width is None:
            try:
                requested_width = int(os.environ.get("KAKAPO_IMAGE_WIDTH", IMAGE_WIDTH))
            except ValueError:
                requested_width = IMAGE_WIDTH
        requested_width = max(40, min(requested_width, MAX_IMAGE_WIDTH))
        from term_image.image import AutoImage, GraphicsImage

        image = AutoImage(
            pil_img, width=max(1, min(requested_width, terminal.columns - 1))
        )
        if not isinstance(image, GraphicsImage):
            return f"Терминал не поддерживает встроенные изображения. Файл: {display_path(path, project_root=BASE_DIR)}"
        max_height = max(1, terminal.lines - 8)
        if image.rendered_height > max_height:
            image.height = max_height
        image.draw(h_align="left", pad_height=1, animate=False)

    return "Картинка успешно выведена"


def show_any_image(path: str | Path, width: int | None = None) -> str:
    """Показывает поддерживаемое изображение в графическом терминале.

    Декодирование ограничено размером и временем; небезопасный SVG отклоняется.

    Args:
        path: путь к картинке (с ~, относительный или абсолютный)
        width: необязательная ширина в символах терминала; по умолчанию настройка /image-width

    Returns:
        статус выполнения или текст ошибки
    """
    try:
        file_path = checked_read_path(path)

        if not file_path.exists():
            return f"Ошибка: файл не найден ({display_path(file_path, project_root=BASE_DIR)})"

        unavailable = f"Просмотр изображения в этом терминале недоступен. Файл: {display_path(file_path, project_root=BASE_DIR)}"
        display = image_display.get()
        if not sys.stdout.isatty() or not (
            os.environ.get("KITTY_WINDOW_ID")
            or os.environ.get("TERM") == "xterm-kitty"
            or os.environ.get("TERM_PROGRAM") in {"WezTerm", "iTerm.app", "Konsole"}
            or os.environ.get("KONSOLE_VERSION")
        ):
            return unavailable

        from image_worker import MAX_INPUT, MAX_OUTPUT

        with storage.open_reader(file_path, root=read_root(file_path)) as source:
            if os.fstat(source.fileno()).st_size > MAX_INPUT:
                return "Изображение больше 10 МиБ."
            data = source.read(MAX_INPUT + 1)
        decoded = subprocess.run(
            [sys.executable, "-I", str(Path(__file__).with_name("image_worker.py"))],
            input=data,
            capture_output=True,
            check=False,
            timeout=8,
            env={"PATH": os.defpath, "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8"},
        )
        if decoded.returncode or len(decoded.stdout) > MAX_OUTPUT:
            return "Изображение отклонено: проверь формат, отсутствие XML-сущностей/внешних ссылок и лимиты 10 МиБ, 20 Мп, 8192 пикселя по стороне."
        png_bytes = decoded.stdout

        if display is not None:
            return display(file_path, png_bytes, width)
        return draw_terminal_image(file_path, png_bytes, width)

    except subprocess.TimeoutExpired:
        return "Декодирование изображения остановлено по таймауту. Панель чата продолжает работать."
    except FileNotFoundError:
        return f"Ошибка: файл не найден ({display_path(path, project_root=BASE_DIR)})"
    except PermissionError:
        return "Отказано в доступе"
    except Exception as e:  # noqa: BLE001 — граница сторонних библиотек изображений
        return f"Ошибка при открытии изображения: {e}"


PROTECTED_KEY_NAMES = frozenset({"id_rsa", "id_ed25519", "id_dsa", "id_ecdsa"})
PROTECTED_NAMES = PROTECTED_KEY_NAMES | frozenset(
    {
        "env",
        ".gitignore",
        ".npmrc",
        ".git",
        ".pypirc",
        ".netrc",
        ".gitconfig",
        ".kakapo_history",
        "profile.txt",
        ".chats",
        ".sessions",
        ".aws",
        ".ssh",
        ".gnupg",
        ".docker",
        ".kube",
        ".config",
        ".report-watch",
        ".yarnrc",
        ".yarnrc.yml",
        ".bash_history",
        ".zsh_history",
        ".python_history",
    }
)
PROTECTED_SUFFIXES = frozenset({".pem", ".key", ".p12", ".pfx", ".jks"})
PROTECTED_WORDS = frozenset(
    {
        "env",
        "secret",
        "secrets",
        "token",
        "tokens",
        "password",
        "passwords",
        "credential",
        "credentials",
        "cred",
        "creds",
        "apikey",
        "passwd",
        "privatekey",
        "keyfile",
        "key",
        "environ",
        "netrc",
        "pgpass",
        "shadow",
        "envrc",
    }
)
PROTECTED_COMPOUNDS = frozenset(
    {
        "apikey",
        "secretkey",
        "accesstoken",
        "refreshtoken",
        "privatekey",
        "accesskey",
        "keyfile",
        "mytoken",
        "serviceaccount",
        "idrsa",
        "ided25519",
        "iddsa",
        "idecdsa",
        "password",
        "passwd",
        "authorizedkeys",
    }
)
CONFUSABLES = str.maketrans(
    {
        "а": "a",
        "в": "b",
        "с": "c",
        "е": "e",
        "ё": "e",
        "н": "h",
        "і": "i",
        "ї": "i",
        "ј": "j",
        "к": "k",
        "м": "m",
        "о": "o",
        "р": "p",
        "ѕ": "s",
        "т": "t",
        "у": "y",
        "х": "x",
        "ӏ": "l",
        "α": "a",
        "β": "b",
        "ϐ": "b",
        "ϲ": "c",
        "ε": "e",
        "ι": "i",
        "κ": "k",
        "μ": "m",
        "ο": "o",
        "ρ": "p",
        "τ": "t",
        "υ": "y",
        "χ": "x",
        "ϳ": "j",
    }
)
LEET = str.maketrans({"0": "o", "1": "i", "3": "e", "4": "a", "5": "s", "7": "t"})
RECOGNIZED_TEXT_SUFFIXES = frozenset(
    {
        ".txt",
        ".md",
        ".rst",
        ".csv",
        ".json",
        ".yml",
        ".yaml",
        ".toml",
        ".ini",
        ".cfg",
        ".properties",
        ".py",
        ".sh",
        ".js",
        ".ts",
        ".pem",
        ".key",
    }
)


def protected_name(path: Path) -> bool:
    """Проверяет все компоненты пути по именам, словам и составным именам.

    Регистр, разделители и цифры не мешают распознаванию секретных имён.
    Составные имена совпадают только на границах слов, а не внутри них.
    Эта эвристика не проверяет содержимое файлов и не разрешает симлинки.
    """
    for raw_part in path.parts:
        part = raw_part.replace("\\", "/").rsplit("/", 1)[-1]
        normalized = unicodedata.normalize(
            "NFKD", unicodedata.normalize("NFKC", part)
        ).casefold()
        normalized = "".join(
            char
            for char in normalized
            if not unicodedata.category(char).startswith("M")
        )
        name = normalized.translate(CONFUSABLES)
        if (
            name in PROTECTED_NAMES
            or name.startswith(".env")
            or name.endswith(".env")
            or PROTECTED_SUFFIXES.intersection(Path(name).suffixes)
            or name.startswith(tuple(PROTECTED_KEY_NAMES))
        ):
            return True
        compact_name = re.sub(r"[^a-z0-9]+", "", name)
        if compact_name.startswith(("idrsa", "ided25519", "iddsa", "idecdsa")):
            return True
        leet_name = name.translate(LEET)
        split_name = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1_\2", part)
        split_name = re.sub(r"([a-z])([A-Z])", r"\1_\2", split_name)
        split_name = unicodedata.normalize(
            "NFKD", unicodedata.normalize("NFKC", split_name)
        ).casefold()
        split_name = "".join(
            char
            for char in split_name
            if not unicodedata.category(char).startswith("M")
        )
        split_name = split_name.translate(CONFUSABLES)
        words = re.findall(r"[a-z]+|[0-9]+", split_name)
        if PROTECTED_WORDS.intersection(words):
            return True
        letter_words = [word for word in words if not word.isdecimal()]
        if any(
            "".join(letter_words[start:end]) in PROTECTED_COMPOUNDS
            for start in range(len(letter_words))
            for end in range(start + 1, min(start + 3, len(letter_words)) + 1)
        ):
            return True
        stem = (
            leet_name[: -len(Path(leet_name).suffix)]
            if Path(leet_name).suffix in RECOGNIZED_TEXT_SUFFIXES
            else leet_name
        )
        compact_letters = "".join(re.findall(r"[a-z]+", stem))
        if compact_letters in PROTECTED_WORDS or compact_letters in PROTECTED_COMPOUNDS:
            return True
    return False


AUTO_READ_SUFFIXES = frozenset(
    {
        ".py",
        ".md",
        ".rst",
        ".txt",
        ".csv",
        ".sh",
        ".js",
        ".ts",
        ".tsx",
        ".jsx",
        ".html",
        ".css",
        ".c",
        ".h",
        ".cpp",
        ".rs",
        ".go",
        ".java",
        ".png",
        ".jpg",
        ".jpeg",
        ".webp",
        ".gif",
        ".bmp",
        ".svg",
    }
)
AUTO_READ_NAMES = frozenset(
    {"pyproject.toml", "uv.lock", "license", "makefile", "dockerfile"}
)


def automatic_read(path: Path, root: Path) -> bool:
    if not path.is_relative_to(root):
        return False
    relative = path.relative_to(root)
    if any(part.startswith(".") for part in relative.parts):
        return False
    return (
        path.suffix.casefold() in AUTO_READ_SUFFIXES
        or path.name.casefold() in AUTO_READ_NAMES
    )


def checked_read_path(path: str | Path) -> Path:
    """Apply the same path policy before reading text or images."""
    requested = BASE_DIR / Path(path).expanduser()
    resolved = requested.resolve()
    if protected_name(requested) or protected_name(resolved):
        raise PermissionError("Отказано в доступе")
    if not (
        automatic_read(requested, BASE_DIR)
        and automatic_read(resolved, BASE_DIR.resolve())
    ):
        if not (sys.stdin.isatty() and sys.stdout.isatty()):
            raise PermissionError(
                "Для подтверждения чтения нужен интерактивный терминал."
            )
        try:
            answer = (
                input(
                    f"Файл требует отдельного разрешения ({str(resolved)!r}). Разрешить чтение? [N/y] "
                )
                .strip()
                .lower()
            )
        except (EOFError, KeyboardInterrupt):
            raise PermissionError("Отказано в доступе") from None
        if answer != "y":
            raise PermissionError("Отказано в доступе")
    with storage.open_reader(resolved, root=read_root(resolved)):
        pass
    return resolved


def read_root(path: Path) -> Path:
    root = BASE_DIR.resolve()
    return root if path.is_relative_to(root) else Path("/")


PRIVATE_KEY_HEADER = re.compile(
    r"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----", re.IGNORECASE
)
CREDENTIAL_ASSIGNMENT = re.compile(
    r"""(?<![A-Z0-9])(?:api[\s_-]*key|client[\s_-]*secret|access[\s_-]*token|refresh[\s_-]*token|private[\s_-]*key|secretkey|accesskey|mytoken|passwords?|passwd|secret|tokens?|credentials?|creds?|cred|key)(?![A-Z0-9])["']?\s*[:=]\s*["']?[^\s,}\]"'#;]+""",
    re.IGNORECASE | re.MULTILINE,
)


def sensitive_content(content: str, path: Path) -> bool:
    return bool(
        PRIVATE_KEY_HEADER.search(content) or CREDENTIAL_ASSIGNMENT.search(content)
    )


READ_LIMIT = 16 * 1024
MAX_SENSITIVE_SCAN_BYTES = 16 * 1024 * 1024


def read_model_text(path: Path) -> tuple[str, int, bool]:
    with storage.open_reader(path, root=read_root(path)) as handle:
        size = os.fstat(handle.fileno()).st_size
        if size > MAX_SENSITIVE_SCAN_BYTES:
            raise ValueError(
                "Файл слишком большой для безопасной проверки содержимого."
            )
        raw = handle.read(MAX_SENSITIVE_SCAN_BYTES + 1)
    if len(raw) > MAX_SENSITIVE_SCAN_BYTES:
        raise ValueError("Файл слишком большой для безопасной проверки содержимого.")
    full_content = raw.decode("utf-8", errors="replace")
    if sensitive_content(full_content, path):
        raise PermissionError("Отказано в доступе")
    return full_content[:READ_LIMIT], size, len(full_content) > READ_LIMIT


def search_project(pattern: str) -> str:
    """Search checked prefixes via grep stdin, never by reopening file paths."""
    deadline = time.monotonic() + 15
    output = []
    examined = 0
    for folder, directories, names in os.walk(BASE_DIR, followlinks=False):
        base = Path(folder)
        directories[:] = [
            name
            for name in directories
            if not name.startswith(".")
            and name not in {"out", "__pycache__"}
            and not protected_name(base / name)
            and not (base / name).is_symlink()
        ]
        for name in names:
            if time.monotonic() >= deadline or examined >= 1000:
                return (
                    "\n".join(output)[:2000]
                    + "\nПоиск ограничен временем или числом файлов."
                )
            examined += 1
            path = base / name
            if (
                path.is_symlink()
                or protected_name(path)
                or not automatic_read(path, BASE_DIR)
            ):
                continue
            try:
                content, _, _ = read_model_text(path)
            except (OSError, UnicodeError, ValueError):
                continue
            if "\x00" in content:
                continue
            grep = shutil.which("grep")
            if not grep:
                return "Ошибка поиска: grep не найден в PATH."
            result = subprocess.run(
                [grep, "-n", "-e", pattern],
                input=content,
                capture_output=True,
                text=True,
                check=False,
                timeout=max(0.01, deadline - time.monotonic()),
            )
            if result.returncode not in {0, 1}:
                return "Ошибка grep: " + result.stderr[:300]
            label = "./" + str(path.relative_to(BASE_DIR))
            output.extend(f"{label}:{line}" for line in result.stdout.splitlines())
            if sum(map(len, output)) >= 2000:
                return "\n".join(output)[:2000] + "\n...(обрезано)"
    return (
        "\n".join(output)
        or "Совпадений нет среди проверенных файлов. Скрытые, служебные и защищённые файлы исключены."
    )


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
        full_path = checked_read_path(path)

        content, size, truncated = read_model_text(full_path)
        if len(content) > 3000 or truncated:
            content = content[:3000] + f"\n...(обрезано; файл {size} байт)"
        return content

    except PermissionError:
        return "Отказано в доступе"
    except ValueError as e:
        return str(e)
    except (FileNotFoundError, UnicodeDecodeError) as e:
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
    traffic_source: str | None = None,
) -> str:
    """Возвращает отчёт авторизованного канала для анализа моделью.

    OAuth-вход выполняется вручную через /report. В Lite доступны таблицы и CSV,
    в Full также PNG. KAKAPO_ANONYMIZE=1 заменяет названия видео согласованными
    метками в пределах отчёта; ID и ссылки сохраняются.
    """
    sections = {
        "overview",
        "channel",
        "top",
        "traffic",
        "daily",
        "compare",
        "video-compare",
        "formats",
        "retention",
        "traffic-detail",
        "livestream",
        *AUDIENCE_SECTIONS,
    }
    if report == "overview" and video_id:
        report = "video-compare" if second_video else "daily"
    if report not in sections:
        return "Выбери отчёт: " + ", ".join(sorted(sections))
    if report in {"retention", "livestream"} and not video_id:
        return "Укажи ссылку, ID или название одного видео или стрима."
    if report == "traffic-detail" and traffic_source not in TRAFFIC_DETAIL_SOURCES:
        return "Укажи источник трафика: " + ", ".join(TRAFFIC_DETAIL_SOURCES)
    if traffic_source is not None and report != "traffic-detail":
        return "Источник трафика можно указать только для traffic-detail."
    if type(days) is not int or days < 1:
        return "Укажи целое число дней не меньше 1."
    if bool(start_date) != bool(end_date):
        return "Укажи обе даты в формате YYYY-MM-DD."
    if start_date and end_date:
        if not isinstance(start_date, str) or not isinstance(end_date, str):
            return "Укажи даты строками в формате YYYY-MM-DD."
        try:
            start_value = date.fromisoformat(start_date)
            end_value = date.fromisoformat(end_date)
        except ValueError:
            return "Укажи даты в формате YYYY-MM-DD."
        if end_value < start_value:
            return "Дата окончания не может быть раньше даты начала."
        if (end_value - start_value).days + 1 > MAX_EXPLICIT_RANGE_DAYS:
            return f"Явный диапазон ограничен {MAX_EXPLICIT_RANGE_DAYS} днями; для всей истории используй all_time."
    cmd = [
        sys.executable,
        str(YT_SCRIPT),
        str(days),
        "--json",
        "--no-browser",
        "--section",
        "traffic" if report == "compare" else report,
    ]
    if traffic_source is not None:
        cmd.append("--traffic-source=" + traffic_source)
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
        result = run_bounded(
            cmd, timeout=90, max_stdout=MAX_RESULT_BYTES, max_stderr=32 * 1024
        )
        if result.returncode:
            if "Настрой OAuth" in result.stderr:
                return result.stderr.strip()
            if result.returncode == 2:
                return (
                    result.stderr.splitlines()[-1]
                    if result.stderr
                    else "Проверь параметры отчёта."
                )
            if result.stderr.startswith("YouTube API HTTP "):
                return result.stderr.strip()
            return f"YouTube Analytics не смог собрать отчёт (код {result.returncode})."
        try:
            output = decode_result(result.stdout)
        except (ValueError, TypeError, KeyError, RecursionError):
            return "YouTube Analytics вернул некорректный структурированный ответ."
        notes = []
        if show_chart and sys.stdout.isatty():
            for name in output.metadata["charts"]:
                display_result = show_any_image(OUT_DIR / name)
                if display_result != "Картинка успешно выведена":
                    notes.append(display_result)
        if notes:
            output = AnalyticsResult(
                str(output) + "\n" + "\n".join(notes), output.metadata
            )
        return output
    except subprocess.TimeoutExpired:
        return "YouTube API не ответил за 90 секунд."
    except OutputLimitExceeded:
        return "Ответ YouTube Analytics превысил допустимый размер и был остановлен."


def write_file(path: str, content: str, mode: Literal["w", "a"] = "w") -> str:
    """Записывает или дозаписывает текст в файл.

    РАЗРЕШЕНО писать ТОЛЬКО в out/ внутри проекта.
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
    if not isinstance(content, str):
        return "Ошибка: содержимое должно быть текстом."
    if len(content) > MAX_WRITE_BYTES:
        return f"Отказ: размер файла ограничен {MAX_WRITE_BYTES // (1024 * 1024)} МиБ."
    try:
        payload = content.encode("utf-8")
    except UnicodeEncodeError:
        return "Ошибка: содержимое не кодируется в UTF-8."
    if len(payload) > MAX_WRITE_BYTES:
        return f"Отказ: размер файла ограничен {MAX_WRITE_BYTES // (1024 * 1024)} МиБ."

    try:
        requested = BASE_DIR / Path(path).expanduser()
        root = BASE_DIR.resolve()
        output = root / "out"
        # OUT_DIR must identify the fixed output directory, never a new trust root.
        if OUT_DIR != BASE_DIR / "out" or output.is_symlink():
            return "Каталог out/ не должен быть симлинком."
        if protected_name(requested):
            return "Отказано в доступе"
        # Keep lexical components: resolving first could hide a symlink.
        relative = requested.relative_to(BASE_DIR / "out")
        if not relative.parts or any(part in {".", ".."} for part in relative.parts):
            return "Запись разрешена только в каталоге out/."
        resolved = requested.resolve()
        if not resolved.is_relative_to(output):
            return "Запись разрешена только в каталоге out/."
        if protected_name(resolved):
            return "Отказано в доступе"
        # Anchor traversal to directory descriptors; reject replaced/symlinked components.
        flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
        directory_fd = os.open(root, flags)
        try:
            for component in ("out", *relative.parts[:-1]):
                try:
                    os.mkdir(component, mode=0o700, dir_fd=directory_fd)
                except FileExistsError:
                    pass
                next_fd = os.open(component, flags, dir_fd=directory_fd)
                os.close(directory_fd)
                directory_fd = next_fd
            file_flags = os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK
            if mode == "a":
                file_flags |= os.O_APPEND
            fd = os.open(relative.name, file_flags, 0o600, dir_fd=directory_fd)
            with os.fdopen(fd, "ab" if mode == "a" else "wb") as handle:
                info = os.fstat(handle.fileno())
                if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                    return "Отказано в доступе"
                if info.st_uid != os.getuid():
                    return "Отказано в доступе"
                if mode == "a" and info.st_size + len(payload) > MAX_WRITE_BYTES:
                    return f"Отказ: итоговый файл превысит лимит {MAX_WRITE_BYTES // (1024 * 1024)} МиБ."
                os.fchmod(handle.fileno(), 0o600)
                if mode == "w":
                    os.ftruncate(handle.fileno(), 0)
                handle.write(payload)
        finally:
            os.close(directory_fd)
        action = "дописано" if mode == "a" else "записано"
        return f"OK: {action} {len(content)} символов в {resolved}"
    except ValueError:
        return "Запись разрешена только в каталоге out/."
    except (OSError, RuntimeError) as e:
        return f"Ошибка записи файла: {e}"


def shell(command: str) -> str:
    """Выполняет безопасную shell-команду и возвращает вывод.

    Без подтверждения: ls, pwd, whoami без аргументов и echo.
    Остальные команды требуют интерактивного подтверждения, если они не заблокированы.
    Вывод усекается до 2000 символов. Выполняется из папки Kakapo/.

    Args:
        command: строка с командой, например "ls" или "grep -r TODO ."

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
        "chgrp",
        "setfacl",
        "cp",
        "mv",
        "ln",
        "tee",
        "install",
        "base64",
        "xxd",
        "touch",
        "mkdir",
        "rmdir",
        "unlink",
        "truncate",
        "fallocate",
        "shred",
        "rsync",
        "curl",
        "wget",
        "tar",
        "unzip",
        "bash",
        "sh",
        "dash",
        "zsh",
        "fish",
        "python",
        "python2",
        "python3",
        "pypy",
        "perl",
        "ruby",
        "node",
        "nodejs",
        "php",
        "awk",
        "gawk",
        "mawk",
        "sed",
        "env",
        "xargs",
        "timeout",
        "nohup",
        "nice",
        "stdbuf",
        "setsid",
        "busybox",
        "command",
        "exec",
        "lua",
        "luajit",
        "rscript",
        "java",
        "js",
        "deno",
        "tclsh",
        "sqlite3",
        "vim",
        "vi",
        "nvim",
        "emacs",
        "ed",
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
        grep_pattern = None
        if Path(cmd[0]).name.casefold() in {"grep", "egrep", "fgrep"}:
            grep_args = cmd[1:]
            pattern = None
            positional = []
            index = 0
            while index < len(grep_args):
                arg = grep_args[index]
                if arg == "--":
                    positional.extend(grep_args[index + 1 :])
                    break
                if arg in {
                    "-n",
                    "-i",
                    "-r",
                    "-R",
                    "-w",
                    "-x",
                    "-E",
                    "-F",
                    "--recursive",
                    "--ignore-case",
                    "--line-number",
                    "--word-regexp",
                    "--line-regexp",
                    "--extended-regexp",
                    "--fixed-strings",
                }:
                    index += 1
                    continue
                if re.fullmatch(r"-[nriRwExF]+", arg):
                    index += 1
                    continue
                if arg in {"-e", "--regexp"}:
                    index += 1
                    if index >= len(grep_args) or pattern is not None:
                        return "Для безопасного поиска укажи один шаблон grep."
                    pattern = grep_args[index]
                    index += 1
                    continue
                if arg.startswith("--") and arg.startswith("--color="):
                    index += 1
                    continue
                if arg.startswith("-e") and len(arg) > 2:
                    if pattern is not None:
                        return "Для безопасного поиска укажи один шаблон grep."
                    pattern = arg[2:]
                    index += 1
                    continue
                if arg.startswith("-"):
                    return "Эта опция grep недоступна в безопасном поиске."
                positional.append(arg)
                index += 1
            if pattern is None and positional:
                pattern = positional.pop(0)
            if pattern is None or not pattern:
                return "Использование: grep [параметры] ШАБЛОН [файл…]"
            grep_pattern = pattern
            cmd = ["grep", "-r", pattern, "."]
        elif Path(cmd[0]).name.casefold() in BLACKLIST_CMDS or re.fullmatch(
            r"(?:python|pypy)(?:\d+(?:\.\d+)*)?|(?:bash|sh|dash|zsh)\d*|perl\d*|ruby\d*|node(?:js)?\d*|php\d*|(?:gawk|mawk)",
            Path(cmd[0]).name.casefold(),
        ):
            return "Эту команду нельзя использовать!"
        executable = Path(cmd[0]).name.casefold()
        if executable in {"git-config", "git-clean"}:
            return "Эта команда Git заблокирована."
        if executable in {"find", "gfind"} and any(
            arg in {"-fprint", "-fprint0", "-fprintf", "-fls", "-ok", "-okdir"}
            for arg in cmd[1:]
        ):
            return "Запись в файл и запуск команд через find заблокированы."
        if executable == "git" and len(cmd) > 1:
            subcommand = cmd[1]
            # Accept a subcommand in the first position only. Git global
            # options can change the repository or execution configuration.
            if subcommand.startswith("-"):
                return "Глобальные опции Git в shell заблокированы; укажи обычную подкоманду без -c/-C и перенаправления репозитория."
            if subcommand in {
                "config",
                "clean",
                "difftool",
                "mergetool",
                "filter-branch",
                "submodule",
            }:
                return "Эта команда Git может запускать настроенные команды или изменять файлы и заблокирована."
            if subcommand == "bisect" and any(arg == "run" for arg in cmd[2:]):
                return "git bisect run запускает внешнюю команду и заблокирован."
            if subcommand in {"rebase", "rebase--interactive"} and "--exec" in cmd[2:]:
                return "git rebase --exec запускает внешнюю команду и заблокирован."
            if subcommand in {"clone", "worktree", "init"}:
                return "Эта команда Git может создавать файлы вне каталога out/ и заблокирована."
            if any(
                arg in {"grep", "show", "cat-file", "archive", "-p", "--patch"}
                for arg in cmd[1:]
            ):
                return "Эта форма Git может читать содержимое файлов; для поиска используй grep -r по разрешённым файлам."
        if len(cmd) == 2 and cmd[0] == "grep" and not cmd[1].startswith("-"):
            cmd = ["grep", "-r", cmd[1], "."]
        approval_command = shlex.join(cmd)
        search_note = ""
        if grep_pattern is not None or (
            len(cmd) == 4
            and cmd[0] == "grep"
            and cmd[1] in {"-r", "--recursive"}
            and not cmd[2].startswith("-")
            and cmd[3] in {".", "./"}
        ):
            search_note = "Поиск только по разрешённым файлам; файлы с чувствительным содержимым и большие файлы исключены."
        if not search_note and (
            any(arg in BLACKLIST_FLAGS - {"-r", "-R"} for arg in cmd[1:])
            or (
                Path(cmd[0]).name in {"rm", "grep", "chown", "chmod"}
                and any(
                    re.fullmatch(r"-[A-Za-z]*[rR][A-Za-z]*", arg) for arg in cmd[1:]
                )
            )
        ):
            return "Этот флаг нельзя использовать!"
        if not search_note and Path(cmd[0]).name.casefold() in SHELL_FILE_READERS:
            return "Чтение файлов через shell запрещено; используй read_file или безопасный grep по проекту."
        protected_args = (cmd[1:2] + cmd[3:]) if search_note else cmd[1:]
        if any(shell_argument_is_protected(arg) for arg in protected_args):
            return "Shell-командам запрещён доступ к защищённым именам файлов."
        if (
            not search_note
            and Path(cmd[0]).name.casefold() in SHELL_FILE_READERS
            and any(any(char in arg for char in "*?[]") for arg in cmd[1:])
        ):
            return "Шаблоны файлов в shell-командах чтения запрещены; укажи проверенный путь явно."
        automatic = cmd[0] == "echo" or cmd in (["ls"], ["pwd"], ["whoami"])
        if not sys.stdin.isatty() and not automatic:
            return "Для подтверждения команды нужен интерактивный терминал."
        if not automatic and not confirm_command(
            approval_command, BASE_DIR, search_note
        ):
            return "Пользователь отказал в выполнении команды."

        if search_note:
            return search_project(grep_pattern if grep_pattern is not None else cmd[2])

        r = run_bounded(
            cmd,
            timeout=15,
            max_stdout=64 * 1024,
            max_stderr=32 * 1024,
            cwd=BASE_DIR,
            env=safe_shell_environment(),
        )
        out = "\n".join(part.rstrip() for part in (r.stdout, r.stderr) if part)
        if len(out) > 2000:
            out = out[:2000] + f"\n...(обрезано, всего {len(out)} символов)"
        if (
            r.returncode == 1
            and not out
            and (cmd[0] == "grep" or cmd[:2] == ["git", "grep"])
        ):
            return "Совпадений нет среди проверенных файлов. Скрытые и служебные файлы исключены из поиска по проекту."
        if r.returncode != 0:
            return f"Ошибка! Код: {r.returncode}: {out.strip() or 'команда не вернула пояснение'}"
        return out or "Команда завершена без вывода."
    except (OSError, ValueError, UnicodeError, subprocess.SubprocessError) as e:
        return f"Произошла ошибка: {e}"
    except OutputLimitExceeded:
        return "Вывод команды превысил лимит 64 КиБ и был остановлен."


MAX_WRITE_BYTES = 10 * 1024 * 1024
SAFE_SHELL_ENV = frozenset(
    {
        "PATH",
        "LANG",
        "LC_ALL",
        "LC_COLLATE",
        "LC_CTYPE",
        "LC_MESSAGES",
        "LC_MONETARY",
        "LC_NUMERIC",
        "LC_TIME",
        "LC_ADDRESS",
        "LC_IDENTIFICATION",
        "LC_MEASUREMENT",
        "LC_NAME",
        "LC_PAPER",
        "LC_TELEPHONE",
        "TERM",
        "HOME",
        "TMPDIR",
        "TMP",
        "TEMP",
    }
)


def safe_shell_environment(source: dict[str, str] | None = None) -> dict[str, str]:
    source = os.environ if source is None else source
    return {name: value for name, value in source.items() if name in SAFE_SHELL_ENV}


SHELL_FILE_READERS = frozenset(
    {
        "cat",
        "tac",
        "head",
        "tail",
        "more",
        "less",
        "nl",
        "od",
        "xxd",
        "hexdump",
        "strings",
        "base64",
        "md5sum",
        "sha1sum",
        "sha224sum",
        "sha256sum",
        "sha384sum",
        "sha512sum",
        "b2sum",
        "cksum",
        "wc",
        "cut",
        "sort",
        "uniq",
        "fold",
        "rev",
        "grep",
        "egrep",
        "fgrep",
        "rg",
        "ripgrep",
        "ag",
        "ack",
        "pcregrep",
        "zgrep",
        "bzgrep",
        "xzgrep",
        "zcat",
        "bzcat",
        "xzcat",
        "jq",
        "yq",
        "csvcut",
        "csvgrep",
    }
)


def shell_argument_is_protected(argument: str) -> bool:
    candidates = [argument, *re.split(r"[=,]", argument)]
    if argument.startswith("-") and not argument.startswith("--"):
        candidates.extend(
            argument[offset:] for offset in range(2, min(len(argument), 10))
        )
    return any(protected_name(Path(candidate)) for candidate in candidates if candidate)
