"""Kakapo — мозг агента.

Бэкенды (env KAKAPO_BACKEND):
  ollama  — локально, приватно (по умолчанию, поведение как раньше)
  groq    — облако Groq, быстро и бесплатно (потребуется GROQ_API_KEY)
"""

import json
import math
import os
import re
import time
from types import SimpleNamespace

from openai import (
    APITimeoutError,
    BadRequestError,
    DefaultHttpxClient,
    OpenAI,
    RateLimitError,
)
from rich.console import Console
from rich.live import Live

from analytics_protocol import AUDIENCE_SECTIONS, TRAFFIC_DETAIL_SOURCES
from security import ollama_endpoint, provider_api_key
from tui import render_answer, show_debug, show_notice, show_stats

console = Console()

BACKEND = os.environ.get("KAKAPO_BACKEND", "ollama").lower()
# Любой OpenAI-совместимый сервер можно настроить через KAKAPO_BASE_URL,
# KAKAPO_MODEL и KAKAPO_API_KEY. Удобные короткие пресеты — ниже.
COMPAT_PRESETS = {
    "lmstudio": ("http://localhost:1234/v1", "local-model"),
    "ollama-openai": ("http://localhost:11434/v1", "qwen3:8b"),
    "openrouter": ("https://openrouter.ai/api/v1", "openai/gpt-4o-mini"),
    "groq": ("https://api.groq.com/openai/v1", "qwen/qwen3.8-27b"),
}
PRESET_URL, PRESET_MODEL = COMPAT_PRESETS.get(BACKEND, ("", ""))
BASE_URL = os.environ.get("KAKAPO_BASE_URL", PRESET_URL)
DEFAULT_MODEL = {"ollama": "qwen3:8b", **{k: v[1] for k, v in COMPAT_PRESETS.items()}}
MODEL = os.environ.get("KAKAPO_MODEL", DEFAULT_MODEL.get(BACKEND, PRESET_MODEL or ""))
COMPAT_BACKENDS = {"openai", "openai-compatible", *COMPAT_PRESETS}


def _fn(name, description, properties, required):
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {
                "type": "object",
                "properties": properties,
                "required": required,
            },
        },
    }


TOOL_SCHEMAS = [
    _fn(
        "read_file",
        "Читает текстовый файл и возвращает содержимое. "
        "Запрещено читать client_secret.json / token.json / .env / .gitignore "
        "и файлы с именами секретов, токенов, паролей и API-ключей.",
        {
            "path": {
                "type": "string",
                "description": "путь к файлу (с ~ или относительный от папки проекта)",
            }
        },
        ["path"],
    ),
    _fn(
        "write_file",
        "Записывает или дозаписывает текстовый файл. ТОЛЬКО в папку out/; "
        "любой другой путь — отказ. Создаёт родительские папки при необходимости. "
        "Используй mode='w' для полной записи и mode='a' для дозаписи в конец.",
        {
            "path": {
                "type": "string",
                "description": "путь к файлу в папке out/ (например, out/report.txt)",
            },
            "content": {
                "type": "string",
                "description": "текст, который нужно записать или дозаписать",
            },
            "mode": {
                "type": "string",
                "enum": ["w", "a"],
                "description": "w — перезаписать; a — дозаписать в конец",
            },
        },
        ["path", "content"],
    ),
    _fn(
        "shell",
        "Выполняет shell-команду в папке проекта и возвращает вывод (до 2000 символов). "
        "Без подтверждения разрешены: ls, pwd, echo, whoami. Поиск через grep -r по проекту требует подтверждения. "
        "Перенаправление (>, >>) и пайпы (|) НЕ поддерживаются. "
        "НЕ использовать для создания/изменения файлов — для этого write_file.",
        {
            "command": {
                "type": "string",
                "description": "строка с командой, например 'ls' или 'grep -r TODO .'",
            }
        },
        ["command"],
    ),
    _fn(
        "yt_analytics",
        "Читает аналитику авторизованного YouTube-канала. Выбирай отчёт под вопрос пользователя.",
        {
            "days": {
                "type": "integer",
                "description": "Число полных дней. В compare это длина каждого из двух соседних периодов. По умолчанию 28; используй N, указанное пользователем.",
            },
            "all_time": {
                "type": "boolean",
                "description": "Отчёт за всю историю канала с даты его создания. Не сочетать с датами.",
            },
            "report": {
                "type": "string",
                "enum": [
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
                ],
                "description": (
                    "overview — полный отчёт, channel — текущие счётчики канала, "
                    "top — топ видео за период, traffic — источники трафика, formats — Shorts, обычные видео и стримы, "
                    "subscribed — подписанные и неподписанные, countries — страны, devices — устройства, "
                    "demographics — возраст и пол, sharing — сервисы репостов, playlists — топ плейлистов, "
                    "livestream — одновременные зрители одного стрима по минутам, "
                    "retention — удержание одного ролика, traffic-detail — детализация выбранного источника, "
                    "daily — динамика по дням, compare — канал, форматы и трафик против предыдущего периода, video-compare — два видео за одинаковые первые дни"
                ),
            },
            "start_date": {
                "type": "string",
                "description": "Дата начала YYYY-MM-DD, включительно, вместе с end_date",
            },
            "end_date": {
                "type": "string",
                "description": "Дата конца YYYY-MM-DD, включительно, не позднее вчера",
            },
            "video_id": {
                "type": "string",
                "description": "Ссылка YouTube, ID или название ролика",
            },
            "traffic_source": {"type": "string", "enum": list(TRAFFIC_DETAIL_SOURCES)},
            "second_video": {
                "type": "string",
                "description": "Второе видео для video-compare",
            },
            "show_chart": {
                "type": "boolean",
                "description": "Показывать графики аналитики в терминале. Обычно true.",
            },
        },
        [],
    ),
    _fn(
        "plot_chart",
        "Строит и показывает новую PNG-диаграмму по числам из отчёта. "
        "pie — части одного целого, bar или horizontal-bar — сравнение категорий, "
        "line — динамика по упорядоченным датам. Не включай пропущенные значения как нули.",
        {
            "kind": {
                "type": "string",
                "enum": ["pie", "bar", "horizontal-bar", "line"],
            },
            "title": {"type": "string"},
            "labels": {"type": "array", "items": {"type": "string"}},
            "values": {"type": "array", "items": {"type": "number"}},
            "unit": {"type": "string", "description": "Единица измерения для оси"},
        },
        ["kind", "title", "labels", "values"],
    ),
    _fn(
        "show_any_image",
        "Выводит изображение (PNG, JPG, SVG, WEBP и др.) прямо в терминал пользователя. "
        "Используй, когда пользователь просит показать график, картинку или визуализацию "
        "(например, out/traffic_sources.png после вызова yt_analytics).",
        {
            "path": {
                "type": "string",
                "description": "путь к файлу изображения (например, 'out/traffic_sources.png')",
            },
            "width": {
                "type": "integer",
                "description": "необязательная ширина изображения в символах терминала; по умолчанию настройка /image-width",
            },
        },
        ["path"],
    ),
]


def _tool_namespace(name, arguments, tc_id=None):
    return SimpleNamespace(
        id=tc_id,
        function=SimpleNamespace(name=name, arguments=arguments),
    )


def response_token_limit():
    try:
        max_tokens = int(os.environ.get("KAKAPO_MAX_TOKENS", "4096"))
        if max_tokens < 1:
            raise ValueError
    except ValueError as exc:
        raise ValueError(
            "KAKAPO_MAX_TOKENS должен быть положительным целым числом."
        ) from exc
    return max_tokens


def _ask_ollama(messages, allow_tools=True):
    import httpx
    from ollama import Client, ResponseError

    try:
        timeout = float(os.environ.get("KAKAPO_OLLAMA_TIMEOUT", "600"))
        if not 0 < timeout < float("inf"):
            raise ValueError
    except ValueError as exc:
        raise ValueError(
            "KAKAPO_OLLAMA_TIMEOUT должен быть положительным числом секунд."
        ) from exc
    t0 = time.perf_counter()
    parts, calls = [], []
    final = None
    last_render = 0.0
    try:
        stream = Client(
            host=ollama_endpoint(), timeout=timeout, follow_redirects=False
        ).chat(
            model=MODEL,
            messages=messages,
            think=False,
            stream=True,
            options={"num_predict": response_token_limit()},
            tools=TOOL_SCHEMAS if allow_tools else None,
        )
        with Live(console=console, refresh_per_second=15) as live:
            try:
                for chunk in stream:
                    final = chunk
                    if chunk.message.content:
                        parts.append(chunk.message.content)
                        now = time.monotonic()
                        if now - last_render >= 0.1:
                            live.update(render_answer("".join(parts)))
                            last_render = now
                    calls.extend(chunk.message.tool_calls or [])
            finally:
                stream.close()
            if parts:
                live.update(render_answer("".join(parts)))
    except (ResponseError, httpx.HTTPError, ConnectionError) as exc:
        raise RuntimeError(f"Ollama ({MODEL}): {exc}") from exc
    if final is None or not final.done:
        raise RuntimeError(
            "Поток Ollama завершился без подтверждения окончания ответа."
        )
    content = "".join(parts)
    if final.done_reason == "length":
        show_notice("Ответ обрезан лимитом модели.", console=console)
        if calls:
            raise ValueError("Незавершённый вызов инструмента отменён.")
    if not content and not calls:
        show_notice("Провайдер вернул пустой ответ.", console=console)
    elapsed = time.perf_counter() - t0
    show_stats(console, elapsed, final.eval_count)
    show_debug(BACKEND, elapsed)
    tcs = [_tool_namespace(tc.function.name, tc.function.arguments) for tc in calls]
    assistant_message = {"role": "assistant", "content": content}
    if calls:
        assistant_message["tool_calls"] = [
            tc.model_dump(exclude_none=True) for tc in calls
        ]
    return SimpleNamespace(
        message=SimpleNamespace(content=content, tool_calls=tcs or None),
        assistant_message=assistant_message,
        finish_reason=final.done_reason or ("tool_calls" if tcs else "stop"),
    )


def _start_openai_stream(client, kwargs, messages):
    attempt = 0
    waited = 0
    while True:
        try:
            stream = client.chat.completions.create(**kwargs)
            return stream
        except BadRequestError as e:
            if "tool call validation failed" in str(e) and attempt == 0:
                kwargs["messages"] = [
                    *messages,
                    {
                        "role": "user",
                        "content": "Ошибка вызова инструмента: используй ТОЛЬКО точные имена из списка tools.",
                    },
                ]
                attempt += 1
                continue
            raise

        except (RateLimitError, APITimeoutError) as exc:
            delay = 5 * (attempt + 1)
            hints = []
            if isinstance(exc, RateLimitError):
                header = exc.response.headers.get("retry-after", "").strip()
                if re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", header):
                    hints.append(float(header))
                match = re.search(
                    r"try again in ([0-9]+(?:\.[0-9]+)?)s", str(exc), re.I
                )
                if match:
                    hints.append(float(match[1]))
            if hints:
                delay = max(1, min(121, max(hints)))
                delay = math.ceil(delay)
            elif attempt >= 2:
                raise
            if waited + delay > 120:
                show_notice(
                    "Лимит автоматического ожидания — 120 секунд.", console=console
                )
                raise
            show_notice(
                f"[таймаут/лимит, жду {delay} сек...]", console=console, flush=True
            )
            time.sleep(delay)
            waited += delay
            attempt += 1


def _ask_openai_compatible(messages, allow_tools=True):
    if not BASE_URL:
        raise RuntimeError(
            "Для KAKAPO_BACKEND=openai укажи KAKAPO_BASE_URL, "
            "KAKAPO_MODEL и при необходимости KAKAPO_API_KEY."
        )
    key = provider_api_key(BACKEND, BASE_URL) or "lm-studio"
    kwargs = {
        "model": MODEL,
        "messages": messages,
        "tools": TOOL_SCHEMAS,
        "tool_choice": "auto",
        "stream": True,
        "stream_options": {"include_usage": True},
    }
    if not allow_tools:
        del kwargs["tools"], kwargs["tool_choice"]
    if MODEL.startswith("openai/gpt-oss"):
        kwargs["reasoning_effort"] = "low"

    t0 = time.perf_counter()
    kwargs["max_tokens"] = response_token_limit()
    text_parts, tc_map = [], {}
    usage = None
    finish_reason = None

    with (
        OpenAI(
            base_url=BASE_URL,
            api_key=key,
            timeout=120.0,
            max_retries=0,
            http_client=DefaultHttpxClient(follow_redirects=False),
        ) as client,
        _start_openai_stream(client, kwargs, messages) as stream,
        Live(console=console, refresh_per_second=15) as live,
    ):
        last_render = 0.0
        for chunk in stream:
            if getattr(chunk, "usage", None):
                usage = chunk.usage
            if not chunk.choices:
                continue

            choice = chunk.choices[0]
            if choice.finish_reason:
                finish_reason = choice.finish_reason

            delta = choice.delta
            if delta.content:
                text_parts.append(delta.content)
                now = time.monotonic()
                if now - last_render >= 0.1:
                    live.update(render_answer("".join(text_parts)))
                    last_render = now
            for tc in delta.tool_calls or []:
                item = tc_map.setdefault(tc.index, {"id": "", "name": "", "args": ""})
                item["id"] += tc.id or ""
                if tc.function:
                    if tc.function.name:
                        item["name"] += tc.function.name
                    if tc.function.arguments:
                        item["args"] += tc.function.arguments
        if text_parts:
            live.update(render_answer("".join(text_parts)))

    content_str = "".join(text_parts)
    tcs = []
    for idx in sorted(tc_map):
        item = tc_map[idx]
        try:
            arguments = json.loads(item["args"] or "{}")
        except json.JSONDecodeError as exc:
            raise ValueError(
                f"Модель передала некорректный JSON для {item['name']}."
            ) from exc
        tcs.append(_tool_namespace(item["name"], arguments, tc_id=item["id"]))

    if finish_reason == "length":
        show_notice("Ответ обрезан лимитом токенов.", console=console)
        if tcs:
            raise ValueError("Незавершённый вызов инструмента отменён.")
    elif not tcs and not content_str.strip():
        show_notice("Провайдер вернул пустой ответ.", console=console)

    assistant_msg = {"role": "assistant", "content": content_str}
    if tcs:
        assistant_msg["tool_calls"] = [
            {
                "id": tc.id,
                "type": "function",
                "function": {
                    "name": tc.function.name,
                    "arguments": json.dumps(tc.function.arguments, ensure_ascii=False),
                },
            }
            for tc in tcs
        ]

    elapsed = time.perf_counter() - t0
    show_stats(console, elapsed, getattr(usage, "completion_tokens", None))
    response = getattr(stream, "response", None)
    show_debug(BACKEND, elapsed, getattr(response, "status_code", None))

    return SimpleNamespace(
        message=SimpleNamespace(content=content_str, tool_calls=tcs or None),
        assistant_message=assistant_msg,
        finish_reason=finish_reason or ("tool_calls" if tcs else "stop"),
    )


def ask(messages, allow_tools=True):
    if BACKEND in COMPAT_BACKENDS:
        return _ask_openai_compatible(messages, allow_tools)
    if BACKEND == "ollama":
        return _ask_ollama(messages, allow_tools)
    raise RuntimeError(f"Неизвестный KAKAPO_BACKEND: {BACKEND}")
