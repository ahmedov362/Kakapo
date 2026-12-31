"""Проверки настроек без отправки истории чата модели."""

import json
import os
import subprocess
import sys

from openai import APIError, DefaultHttpxClient, OpenAI

import storage
import tools
from oauth_config import YOUTUBE_SETUP_URL
from security import ollama_endpoint, provider_api_key


def doctor(brain):
    lines = [f"Провайдер: {brain.BACKEND} · модель: {brain.MODEL}"]
    try:
        if brain.BACKEND == "ollama":
            from ollama import Client

            models = {
                item.model
                for item in Client(
                    host=ollama_endpoint(), timeout=10, follow_redirects=False
                )
                .list()
                .models
            }
        else:
            key = provider_api_key(brain.BACKEND, brain.BASE_URL)
            if brain.BACKEND in {"groq", "openrouter"} and not key:
                raise ValueError("Ключ отсутствует. Запусти /setup.")
            if not brain.BASE_URL:
                raise ValueError("Base URL отсутствует. Запусти /setup.")
            with OpenAI(
                base_url=brain.BASE_URL,
                api_key=key or "local",
                timeout=10,
                max_retries=0,
                http_client=DefaultHttpxClient(follow_redirects=False),
            ) as client:
                models = {item.id for item in client.models.list()}
        lines.append("OK · сервер отвечает.")
        if brain.MODEL in models or brain.MODEL + ":latest" in models:
            lines.append("OK · модель найдена в списке сервера.")
        else:
            lines.append(
                "Внимание · модель отсутствует в списке. Проверь имя через /setup."
            )
    except APIError as exc:
        lines.append(
            f"Ошибка провайдера · HTTP {getattr(exc, 'status_code', None) or 'соединение'}. "
            "Проверь адрес, ключ, доступность сервера через /setup."
        )
    except (OSError, ValueError, RuntimeError) as exc:
        lines.append(f"Ошибка настройки · {type(exc).__name__}. Проверь /setup.")
    except Exception as exc:  # noqa: BLE001 — граница стороннего клиента, секреты не выводятся
        lines.append(
            f"Проверка провайдера не завершена · {type(exc).__name__}. Проверь сервер."
        )

    token = tools.OUT_DIR / "token.json"
    if not token.exists():
        lines.append(
            f"YouTube · нет авторизации. Проверь файлы командой /youtube-setup, затем запусти /report. {YOUTUBE_SETUP_URL}"
        )
    else:
        try:
            data = json.loads(
                storage.read_text(token, root=tools.BASE_DIR, private=True)
            )
            if not isinstance(data, dict) or not data.get("refresh_token"):
                raise ValueError
            result = subprocess.run(
                [
                    sys.executable,
                    str(tools.YT_SCRIPT),
                    "1",
                    "--section",
                    "daily",
                    "--no-browser",
                    "--check",
                ],
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            if result.returncode:
                lines.append(
                    "YouTube · запрос не прошёл. Запусти /report для диагностики и авторизации."
                )
            else:
                lines.append("OK · авторизация и запрос YouTube Analytics работают.")
        except (ValueError, OSError):
            lines.append(
                "YouTube · файл токена повреждён или недоступен. Проверь /report."
            )
        except subprocess.TimeoutExpired:
            lines.append(
                "YouTube · проверка не завершилась за 30 секунд. Проверь сеть."
            )
    graphics = bool(
        os.environ.get("KITTY_WINDOW_ID")
        or os.environ.get("TERM") == "xterm-kitty"
        or os.environ.get("TERM_PROGRAM") in {"WezTerm", "iTerm.app", "Konsole"}
        or os.environ.get("KONSOLE_VERSION")
    )
    lines.append(
        "Картинки · "
        + (
            "терминал заявляет поддержку графики; проверь реальное изображение."
            if graphics and sys.stdout.isatty()
            else "здесь будут показаны пути к изображениям."
        )
    )
    lines.append("Проверка YouTube может обновить OAuth-токен.")
    return "\n".join(lines)
