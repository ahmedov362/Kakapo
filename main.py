import json
import os
from pathlib import Path
from prompt_toolkit import PromptSession
from prompt_toolkit.history import FileHistory
from tui import show_banner
import brain
import tools
import sessions_update

TOOLS = {
    "read_file": tools.read_file,
    "write_file": tools.write_file,
    "yt_analytics": tools.yt_analytics,
    "show_any_image": tools.show_any_image,
    "shell": tools.shell,
}

SYSTEM = Path(__file__).parent.joinpath("system_prompt.txt").read_text(encoding="utf-8")
messages = [{"role": "system", "content": SYSTEM}]
show_banner()

session = PromptSession(history=FileHistory(".kakapo_history"))

while True:
    try:
        q = session.prompt("Kakapo> ").strip()
        if not q:
            continue
        if q == "/exit":
            break

        messages.append({"role": "user", "content": q})
        reply = brain.ask(messages)
        try:
            sessions_update.touch(q)
        except Exception:
            pass

        for round_num in range(8):
            if not reply.message.tool_calls:
                if os.environ.get("KAKAPO_BACKEND", "ollama") == "ollama":
                    messages.append({"role": "assistant", "content": reply.message.content})
                break

            print(f"[раунд] {round_num}")
            for call in reply.message.tool_calls:
                name = call.function.name
                args = call.function.arguments
                tool_fn = TOOLS.get(name)
                print(f"[tool] {name}({args})")

                if isinstance(args, str):
                    try:
                        args = json.loads(args)
                    except Exception:
                        args = {}

                if tool_fn is None:
                    result = f"{name} неизвестен"
                else:
                    result = tool_fn(**args)
                    print(f"[result] {str(result)[:200]}")

                tm = {"role": "tool", "content": str(result)}
                if os.environ.get("KAKAPO_BACKEND", "ollama") == "ollama":
                    tm["tool_name"] = name
                if getattr(call, "id", None):
                    tm["tool_call_id"] = call.id
                messages.append(tm)

            reply = brain.ask(messages)
        else:
            print("Не уложился в 5 шагов")

    except (EOFError, KeyboardInterrupt):
        print("\nВыход.")
        break

