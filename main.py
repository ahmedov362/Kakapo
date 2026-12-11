import json
import os
from pathlib import Path
from prompt_toolkit import PromptSession
from prompt_toolkit.history import FileHistory
from tui import show_banner
import brain
import tools
from prompt_toolkit import PromptSession
from prompt_toolkit.completion import Completer, Completion
from prompt_toolkit.history import FileHistory
from openai import APIError

class SlashCompleter(Completer):

  def __init__(self, commands):
    self.commands = commands

  def get_completions(self, document, complete_event):
    text = document.text_before_cursor
    if text.startswith('/') and ' ' not in text:
      for cmd, desc in self.commands.items():
        if cmd.startswith(text):
          yield Completion(
              text=cmd, start_position=-len(text), display_meta=desc
          )


# Ваши команды и описания к ним
commands = {
    '/help': 'Показать справку',
    '/new': 'Новый чат',
    '/del': 'Удалить чат (номер)',
    '/chats': 'Список чатов',
    '/chat': 'Переключение в другой чат',
    '/exit': 'Выйти из программы',
}


TOOLS = {
    "read_file": tools.read_file,
    "write_file": tools.write_file,
    "yt_analytics": tools.yt_analytics,
    "show_any_image": tools.show_any_image,
    "shell": tools.shell,
}

SYSTEM = Path(__file__).parent.joinpath("system_prompt.txt").read_text(encoding="utf-8")

CHATS_DIR = Path(__file__).parent / "out" / ".chats"
CHATS_DIR.mkdir(parents=True, exist_ok=True)

def load_chat(chat_id: str):
    f = CHATS_DIR / f"chat_{chat_id}.json"
    msgs = [{"role": "system", "content": SYSTEM}]
    if f.exists():
        msgs.extend(json.loads(f.read_text(encoding="utf-8"))[-6:])
    return f, msgs

chat_file, messages = load_chat("1")
show_banner()

session = PromptSession(
    history=FileHistory('.kakapo_history'),
    completer=SlashCompleter(commands),
    complete_while_typing=True,
)


while True:
    try:
        q = session.prompt("Kakapo> ").strip()
        if not q:
            continue
        elif q == "/exit":
            break
        elif q == "/help":
            print("\nДоступные команды:")
            for cmd, desc in commands.items():
                print(f"  {cmd:<8} — {desc}")
            print()
            continue
        elif q == "/new":
            next_id = str(len(list(CHATS_DIR.glob("chat_*.json"))) + 1)
            chat_file, messages = load_chat(next_id)
            print(f"Создан новый чат #{next_id}")
            continue
        elif q.startswith("/del "):
            cid = q.split(maxsplit=1)[1].strip()
            target = CHATS_DIR / f"chat_{cid}.json"
            if target.exists():
                target.unlink()
                print(f"Чат #{cid} удалён")
                if chat_file == target:
                    chat_file, messages = load_chat("1")
                    print("Переключено на чат #1")
            else:
                print(f"Чат #{cid} не найден")
            continue
        elif q == "/chats":
            for p in sorted(CHATS_DIR.glob("chat_*.json")):
                print(" -", p.stem)
            continue
        elif q.startswith("/chat "):
            cid = q.split(maxsplit=1)[1].strip()
            chat_file, messages = load_chat(cid)
            print(f"Переключено на чат #{cid}")
            continue
        messages.append({"role": "user", "content": q})
        reply = brain.ask(messages)
        clean = [m for m in messages[1:] if m.get("role") in ("user", "assistant") and m.get("content")]
        chat_file.write_text(json.dumps(clean[-6:], ensure_ascii=False, indent=2), encoding="utf-8")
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
    except APIError as e:
        print(f"Ошибка: {e}")
        err = str(e)[:500]
        messages.append({"role": "user", "content": str(e)})
    except (EOFError, KeyboardInterrupt):
        print("\nВыход.")
        break

