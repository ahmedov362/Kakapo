import tools, brain
from pathlib import Path
from datetime import datetime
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
                    print(f"[tool] {name}({args})")            # в фае каждого вызова
                    if tooll is None:
                        messages.append({"role":"tool","tool_name":name,"content":f"{name} неизвестен"})
                        continue
                    else:
                        result = tooll(**args)
                        print(f"[result] {str(result)[:200]}")     # после result
                    messages.append({"role": "tool", "tool_name": name, "content": str(result)})
            reply = brain.ask(messages)
        else:
            print("Не уложился в 5 шагов")
    except (EOFError, KeyboardInterrupt) as e:
        print(f"Ошибка: {e}")
        break
