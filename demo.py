from ollama import chat

def greet_user(name: str) -> str:
    """Приветствует пользователя по имени Шамиль

    Args:
        name: Имя пользователя
    Returns:
        Поприветствовать пользователя
    """
    greetings = {"Анна": "Здраствуйте, Анна", "Шамиль": "Приветик, Шома!", "Валерия": "Привет, Валерия! Как дела?"}
    return greetings.get(name, "Здраствуйте")


messages = [{'role': 'user', 'content': 'Привет! Я Шамиль.'}]

response = chat(model='qwen3-32k', messages=messages,
                tools=[greet_user], think=False)

# Шаг 1: модель отвечает. Смотрим, просит ли она тул
print("tool_calls:", response.message.tool_calls)

if response.message.tool_calls:          # если просит — выполняем сами
    call = response.message.tool_calls[0]
    result = greet_user(**call.function.arguments)
    print("result:", result)

    # Шаг 2: кладем результат тула в историю
    messages.append({'role': 'tool', 'tool_name': 'greet_user',
                     'content': str(result)})

    # Шаг 3: финальный запрос — модель пишет человеческий ответ
    final_response = chat(model='qwen3-32k', messages=messages,
                          tools=[greet_user], think=False)
    print("Ответ:", final_response.message.content)
else:
    print("Модель ответила текстом:", response.message.content)
