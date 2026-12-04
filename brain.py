"""Kakapo — мозг агента.

Бэкенды (env KAKAPO_BACKEND):
  ollama  — локально, приватно (по умолчанию, поведение как раньше)
  groq    — облако Groq, быстро и бесплатно (потребуется GROQ_API_KEY)

Env:
  KAKAPO_BACKEND=ollama|groq   (по умолчанию ollama)
  KAKAPO_MODEL=<id модели>     (по умолчанию qwen3-32k / qwen/qwen3.8-27b)
  GROQ_API_KEY=<ключ>          (в git не коммитить!)

Возвращает нормализованный ответ в обеих ветках, поэтому main.py
снаружи ничего не знает: reply.message.content / reply.message.tool_calls[]
с полями .id / .function.name / .function.arguments (dict).
"""

import json
import os
import time
from types import SimpleNamespace

import tools

BACKEND = os.environ.get("KAKAPO_BACKEND", "ollama").lower()
DEFAULT_MODEL = {"ollama": "qwen3-32k", "groq": "qwen/qwen3.8-27b"}
MODEL = os.environ.get("KAKAPO_MODEL", DEFAULT_MODEL.get(BACKEND, "qwen3-32k"))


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
        {"path": {"type": "string", "description": "путь к файлу (с ~ или абсолютный)"}},
        ["path"],
    ),
    _fn(
        "write_file",
        "Записывает текст в файл. ТОЛЬКО в ~/Projects/Kakapo/out/ и ~/yt-agent/out/; "
        "любой другой путь — отказ. Создаёт родительские папки при необходимости.",
        {
            "path": {"type": "string", "description": "путь к файлу (с ~ или абсолютный)"},
            "content": {"type": "string", "description": "текст, который нужно записать"},
        },
        ["path", "content"],
    ),
 _fn(
        "shell",
        "Выполняет безопасную shell-команду и возвращает вывод (до 2000 символов). "
        "Разрешены только: ls, pwd, cat, head, date, echo, wc, grep, whoami. "
        "Перенаправление (>, >>) и пайпы (|) НЕ поддерживаются; рабочие директория ~/Projects/Kakapo."
        "НЕ использовать для создания/изменения файлов — для этого write_file."
        "Рабочая папка — ~/Projects/Kakapo.",
        {"command": {"type": "string", "description": "строка с командой, например 'ls' или 'cat demo.py'"}},
        ["command"],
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
    tcs = [
        _tool_namespace(tc.function.name, tc.function.arguments)
        for tc in (m.tool_calls or [])
    ]
    return SimpleNamespace(
        message=SimpleNamespace(content=m.content, tool_calls=tcs or None),
        finish_reason="tool_calls" if tcs else "stop",
    )


def _ask_groq(messages):
    key = os.environ.get("GROQ_API_KEY")
    if not key:
        raise RuntimeError(
            "GROQ_API_KEY не найден в env. Запусти: "
            "GROQ_API_KEY=$(tr -d '[:space:]' < ~/TOKEN.txt) uv run python main.py"
        )

    from openai import OpenAI

    client = OpenAI(base_url="https://api.groq.com/openai/v1", api_key=key)
    kwargs = {
        "model": MODEL,
        "messages": messages,
        "tools": TOOL_SCHEMAS,
        "tool_choice": "auto",
    }
    if MODEL.startswith("openai/gpt-oss"):
        kwargs["reasoning_effort"] = "low"

    t0 = time.perf_counter()
    resp = client.chat.completions.create(**kwargs)
    msg = resp.choices[0].message

    tcs = []
    for tc in msg.tool_calls or []:
        try:
            arguments = json.loads(tc.function.arguments or "{}")
        except json.JSONDecodeError:
            arguments = {}
        tcs.append(_tool_namespace(tc.function.name, arguments, tc_id=tc.id))

    # OpenAI-протокол требует: assistant c tool_calls ДО соответствующих role=tool
    assistant_msg = {"role": "assistant", "content": msg.content or ""}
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
    messages.append(assistant_msg)

    usage = getattr(resp, "usage", None)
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
        message=SimpleNamespace(content=msg.content, tool_calls=tcs or None),
        finish_reason=resp.choices[0].finish_reason,
    )


def ask(messages):
    if BACKEND == "groq":
        return _ask_groq(messages)
    return _ask_ollama(messages)
