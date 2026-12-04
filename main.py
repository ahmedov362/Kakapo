import tools, brain, json, os
from pathlib import Path
from datetime import datetime
import tools, brain, json, os
TOOLS = {"read_file": tools.read_file, "write_file": tools.write_file, "shell": tools.shell};
SYSTEM = Path(__file__).parent.joinpath("system_prompt.txt").read_text(encoding="utf-8")
messages = [{"role": "system", "content": SYSTEM}];
while True: 
    try: 
        q = input("Kakapo> ") 
        if q == "/exit":
            break
        messages.append({"role": "user", "content": q}) 
        reply = brain.ask(messages)   # первый заход
        for _ in range(5):
            print(f"[раунд] {_}")                      # в начало for
            if not reply.message.tool_calls:
                print(reply.message.content)
                messages.append({"role": "assistant", "content": reply.message.content})
                break
            
            else:
                for call in reply.message.tool_calls:
                    name = call.function.name
                    args = call.function.arguments
                    tooll = TOOLS.get(name)
                    print(f"[tool] {name}({args})")

                    if isinstance(args, str):            # если осталось строкой
                        try:
                            args = json.loads(args)
                        except Exception:
                            args = {}

                    if tooll is None:
                        result = f"{name} неизвестен"
                    else:
                        result = tooll(**args)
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
    except (EOFError, KeyboardInterrupt) as e:
        print(f"Ошибка: {e}")
        break
