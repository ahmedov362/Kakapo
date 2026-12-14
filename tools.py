from pathlib import Path
import shlex
import subprocess
import io
from typing import Literal
from PIL import Image
from term_image.image import AutoImage
from wand.image import Image as WandImage



BASE_DIR = Path(__file__).resolve().parent

OUT_DIR = BASE_DIR / "out"

YT_SCRIPT = BASE_DIR / "yt_analytics.py"


def show_any_image(path: str | Path, width: int = 80) -> str:
    """Выводит картинку любого формата (включая SVG) в терминал.

    Args:
        path: путь к картинке (с ~, относительный или абсолютный)
        width: ширина картинки в символах терминала (по умолчанию 80)

    Returns:
        статус выполнения или текст ошибки
    """
    try:
        file_path = Path(path).expanduser()

        if not file_path.exists():
            return f"Ошибка: файл не найден ({file_path})"

        with WandImage(filename=str(file_path)) as img:
            png_bytes = img.make_blob("png")

        pil_img = Image.open(io.BytesIO(png_bytes))
        
        term_img = AutoImage(pil_img)
        term_img.width = width
        print(term_img)  # Выведет строго слева и БЕЗ единой лишней пустой строки снизу!

        return "Картинка успешно выведена"

    except Exception as e:
        return f"Ошибка при открытии изображения: {e}"

def read_file(path):
    """Читает текстовый файл (до 3000 символов).

    Внешние пути требуют подтверждения; имена с `secret`, `token`, `password`,
    `.env` или `.gitignore` запрещены.

    Args:
        path: путь к файлу.

    Returns:
        Содержимое, отказ или ошибка.
    """
    try:
        full_path = Path(path).expanduser().resolve()
        base_dir = BASE_DIR.resolve()

        keywords = ("secret", "token", "password", ".env", ".gitignore")
        if any(word in full_path.name.lower() for word in keywords):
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

def yt_analytics(days: int = 28):
    """
    Отчёт по источникам трафика моего YouTube-канала за последние 
    N дней (1–90, по умолчанию 28).Нужен VPN. Вызов без параметров обычно не нужен
    """
    days = max(1, min(90, int(days)))
    cmd = [
    str(BASE_DIR / ".venv" / "bin" / "python"),
    str(YT_SCRIPT),
    str(days),
    ]
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=90)
        out = (result.stdout or "") + (("\n" + result.stderr) if result.stderr else "")
        if result.returncode:
            out = f"Код {result.returncode}:\n" + out
        return out[:3000]
    except subprocess.TimeoutExpired:
        return "YouTube API долго не отвечает (проверь VPN)"
    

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

    p = Path(path).expanduser().resolve()
    allowed_dirs = (
        OUT_DIR,
    )

    if not any(p.is_relative_to(d.resolve()) for d in allowed_dirs):
        return "Это не твои папки, доступ запрещен!"

    try:
        keywords = ("secret", "token", "password",".env",".gitignore")
        name = p.name.lower()
        if any(w in name for w in keywords):
            return "Отказано в доступе"

        p.parent.mkdir(parents=True, exist_ok=True)

        # Если дозаписываем в непустой файл без переноса строки в конце — добавляем \n
        if mode == "a" and p.exists() and p.stat().st_size > 0:
            with p.open("rb") as f:
                f.seek(-1, 2)
                if f.read(1) != b"\n":
                    content = "\n" + content
        with p.open(mode, encoding="utf-8") as f:
            f.write(content)
        action = "дописано" if mode == "a" else "записано"
        return f"OK: {action} {len(content)} символов в {p}"
    except OSError as e:
        return f"Ошибка записи файла: {e}"



def shell(command: str) -> str:
    """Выполняет безопасную shell-команду и возвращает вывод.

    Разрешены только: ls, pwd, head, date, echo whoami.
    Все прочие команды (rm, curl, python3 и т.д.) — требуют подтверждения [N/y].
    Вывод усекается до 2000 символов. Выполняется из папки Kakapo/.

    Args:
        command: строка с командой, например "ls" или "cat demo.py"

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
        cmd = shlex.split(command)
        for i, arg in enumerate(cmd):
            if arg.startswith("~"):
                cmd[i] = str(Path(arg).expanduser())
        if not cmd:
            return "Пустая строка!"
        elif cmd[0] in BLACKLIST_CMDS:
            return "Эту команду нельзя использовать!"
        elif set(cmd) & BLACKLIST_FLAGS:
            return "Этот флаг нельзя использовать!"
        elif cmd[0] not in allowed_commands:
            while True:
                a = input(f"Этой команды({cmd[0]}) нет в списке одобренных.\nВыполнить?[N/y]").lower()
                if a == "n":
                    return "Пользователь отказал в выполнении команды."
                elif a == "y":
                    break
                else:
                    print(f"Введино некоректное значение {a}.\nМожно ввести тольно N или y ")
                    continue
        
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=15, cwd=BASE_DIR)
        out = r.stdout if r.stdout else r.stderr
        if len(out) > 2000:
            out = out[:2000] + f"\n...(обрезано, всего {len(out)} символов)"
        if r.returncode != 0:
            return f"Ошибка! Код: {r.returncode}: {out.strip()}"
        return out
    except Exception as e:
        return f"Произошла ошибка: {e}"



