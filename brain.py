"""Kakapo — мозг агента.

Бэкенды (env KAKAPO_BACKEND):
  ollama  — локально, приватно (по умолчанию, поведение как раньше)
  groq    — облако Groq, быстро и бесплатно (потребуется GROQ_API_KEY)
"""

import json
import os
import time
from types import SimpleNamespace
from rich.console import Console
from rich.live import Live
from rich.markdown import Markdown
from openai import OpenAI, BadRequestError, RateLimitError, APITimeoutError
import tools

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
        "без явного разрешения пользователя.",
        {"path": {"type": "string", "description": "путь к файлу (с ~ или относительный от папки проекта)"}},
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
        "Без подтверждения разрешены: ls, pwd, cat, head, date, echo, wc, grep, whoami. "
        "Перенаправление (>, >>) и пайпы (|) НЕ поддерживаются. "
        "НЕ использовать для создания/изменения файлов — для этого write_file.",
        {"command": {"type": "string", "description": "строка с командой, например 'ls' или 'cat demo.py'"}},
        ["command"],
    ),
    _fn(
        "yt_analytics",
        "Свежий отчёт по источникам трафика моего YouTube-канала за последние N дней "
        "(int, 1-90, по умолчанию 28): таблица просмотров и минут по источникам трафика, "
        "обновляет traffic_sources.csv и traffic_sources.png в папке out/. Нужен включённый VPN.",
        {"days": {"type": "integer", "description": "число дней, 1-90", "default": 28}},
        [],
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
                "description": "ширина изображения в символах терминала (по умолчанию 55)",
                "default": 55,
            },
        },
        ["path"],
    ),
]


def _stats(t0, prompt_tokens, completion_tokens, reasoning_tokens):
    dt = max(time.perf_counter() - t0, 1e-6)
    cps = (completion_tokens or 0) / dt
    rt = f" · reasoning {reasoning_tokens}" if reasoning_tokens else ""
    print(
        f"[stats] {completion_tokens or 0} tok answer{rt} · {dt:.1f}с · "
        f"{cps:.1f} tok/s · промпт {prompt_tokens or 0}"
    )


def _tool_namespace(name, arguments, tc_id=None):
    return SimpleNamespace(
        id=tc_id,
        function=SimpleNamespace(name=name, arguments=arguments),
    )


def _ask_ollama(messages):
    from ollama import chat

    t0 = time.perf_counter()
    resp = chat(
        model=MODEL,
        messages=messages,
        think=False,
        tools=[tools.read_file, tools.write_file, tools.shell],
    )
    prompt = getattr(resp, "prompt_eval_count", None)
    completion = getattr(resp, "eval_count", None)
    _stats(t0, prompt, completion, None)
    m = resp.message
    if m.content:
        console.print(Markdown(m.content))
    tcs = [
        _tool_namespace(tc.function.name, tc.function.arguments)
        for tc in (m.tool_calls or [])
    ]
    return SimpleNamespace(
        message=SimpleNamespace(content=m.content, tool_calls=tcs or None),
        assistant_message=m.model_dump(exclude_none=True),
        finish_reason="tool_calls" if tcs else "stop",
    )


def _ask_openai_compatible(messages):
    if not BASE_URL:
        raise RuntimeError(
            "Для KAKAPO_BACKEND=openai укажи KAKAPO_BASE_URL, "
            "KAKAPO_MODEL и при необходимости KAKAPO_API_KEY."
        )
    key = os.environ.get("KAKAPO_API_KEY") or os.environ.get("GROQ_API_KEY") or "lm-studio"
    client = OpenAI(base_url=BASE_URL, api_key=key, timeout=120.0, max_retries=0)
    kwargs = {
        "model": MODEL,
        "messages": messages,
        "tools": TOOL_SCHEMAS,
        "tool_choice": "auto",
        "stream": True,
        "stream_options": {"include_usage": True},
    }
    if MODEL.startswith("openai/gpt-oss"):
        kwargs["reasoning_effort"] = "low"

    t0 = time.perf_counter()


    kwargs["max_tokens"] = 999 if BACKEND == "groq" else 4096
    for attempt in range(3):
        try:
            stream = client.chat.completions.create(**kwargs)
            break
        except BadRequestError as e:
            if "tool call validation failed" in str(e) and attempt == 0:
                kwargs["messages"] = [*messages, {
                    "role": "user",
                    "content": "Ошибка вызова инструмента: используй ТОЛЬКО точные имена из списка tools."
                }]
                continue
            raise

        except (RateLimitError, APITimeoutError):
            if attempt < 2:
                print("\n[таймаут/лимит, жду 5 сек...]")
                time.sleep(5)
                continue
            raise
    text_parts, tc_map = [], {}
    usage = None
    finish_reason = None

    with Live(Markdown(""), console=console, refresh_per_second=15) as live:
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
                live.update(Markdown("".join(text_parts)))
            for tc in delta.tool_calls or []:
                item = tc_map.setdefault(tc.index, {"id": "", "name": "", "args": ""})
                item["id"] += tc.id or ""
                if tc.function:
                    if tc.function.name:
                        item["name"] += tc.function.name
                    if tc.function.arguments:
                        item["args"] += tc.function.arguments

    content_str = "".join(text_parts)
    tcs = []
    for idx in sorted(tc_map):
        item = tc_map[idx]
        try:
            arguments = json.loads(item["args"] or "{}")
        except json.JSONDecodeError:
            arguments = {}
        tcs.append(_tool_namespace(item["name"], arguments, tc_id=item["id"]))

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

    prompt_tokens = getattr(usage, "prompt_tokens", None)
    completion_tokens = getattr(usage, "completion_tokens", None)
    reasoning_tokens = None
    try:
        reasoning_tokens = getattr(
            getattr(usage, "completion_tokens_details", None),
            "reasoning_tokens",
            None,
        )
    except Exception:
        reasoning_tokens = None
    _stats(t0, prompt_tokens, completion_tokens, reasoning_tokens)

    return SimpleNamespace(
        message=SimpleNamespace(content=content_str, tool_calls=tcs or None),
        assistant_message=assistant_msg,
        finish_reason=finish_reason or ("tool_calls" if tcs else "stop"),
    )


def ask(messages):
    if BACKEND in COMPAT_BACKENDS:
        return _ask_openai_compatible(messages)
    if BACKEND == "groq":  # legacy alias, also supported as a compatible preset
        return _ask_openai_compatible(messages)
    if BACKEND == "ollama":
        return _ask_ollama(messages)
    raise RuntimeError(f"Неизвестный KAKAPO_BACKEND: {BACKEND}")
