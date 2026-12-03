from pathlib import Path
import shlex
import subprocess

def read_file(path):
    """Читает текстовый файл и возвращает его содержимое
    запрещено читать client_secret.json / token.json / 
    .env без разрешения пользователя

    Args:
        path: путь к файлу (с ~ или абсолютный)

    Returns:
        содержимое файла или текст ошибки
    """
    try:
        path = Path(path).expanduser()
        keywords = ("secret", "token", "password",".env",".gitignore")
        name = path.name.lower()
        if any(w in name for w in keywords):
            return "Отказано в доступе"
        else:
            content= path.read_text(encoding="utf-8")
            return content
    except (FileNotFoundError, PermissionError, UnicodeDecodeError) as e:
        return str(e)    



def write_file(path: str, content: str) -> str:
    """Записывает текст в файл.

    РАЗРЕШЕНО писать ТОЛЬКО в ~/Projects/Kakapo/out/ и ~/yt-agent/out/.
    Любой другой путь — отказ. Создает родительские папки при необходимости.

    Args:
        path: путь к файлу (с ~ или абсолютный)
        content: текст, который нужно записать

    Returns:
        строка-подтверждение с размером файла, либо отказ, либо текст ошибки
    """
    path = Path(path).expanduser()
    p = path.resolve()
    kakapo_dir = Path("/home/akmedovshamil/Projects/Kakapo/out/")
    yt_agent_dir = Path("/home/akmedovshamil/yt-agent/out/")
    if p.is_relative_to(kakapo_dir):
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
        return f"OK: записано {len(content)} байт в {p}"
    elif p.is_relative_to(yt_agent_dir):
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
        return f"OK: записано {len(content)} байт в {p}"
    else:
        return "Это не твои папки доступ запрешен!"


def shell(command: str) -> str:
    """Выполняет безопасную shell-команду и возвращает вывод.

    Разрешены только: ls, pwd, cat, head, date, echo, wc, grep, whoami.
    Все прочие команды (rm, sudo, curl, python3 и т.д.) — отказ.
    Вывод усекается до 2000 символов. Выполняется из папки ~/Projects/Kakapo.

    Args:
        command: строка с командой, например "ls" или "cat demo.py"

    Returns:
        вывод команды, либо сообщение об отказе/ошибке
    """
    try:
        cwd=Path.home()/"Projects"/"Kakapo"
        allowed_commands = ["ls","pwd","cat","head","date","echo","wc","grep","whoami"]
        cmd = shlex.split(command)
        for i, arg in enumerate(cmd):
            if arg.startswith("~"):
                cmd[i] = str(Path(arg).expanduser())
        if not cmd:
            return "Пустая строка!"
        elif cmd[0] not in allowed_commands:
            return "Это команды нет в списке одобренах"
        else:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=15, cwd=Path.home()/"Projects"/"Kakapo")
            out = r.stdout if r.stdout else r.stderr
            if len(out) > 2000:
                out = out[:2000] + f"\n...(обрезано, всего {len(out)} символов)"
            if r.returncode != 0:
                return f"Ошибка! Код: {r.returncode}: {out.strip()}"
            return out
    except Exception as e:
        return f"Произошла ошибка: {e}"
