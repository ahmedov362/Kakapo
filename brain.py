from ollama import chat
import tools
MODEL = "qwen3-32k"
def ask(messages):
    return chat(model=MODEL, messages=messages, think=False,
                tools=[tools.read_file, tools.write_file, tools.shell])
