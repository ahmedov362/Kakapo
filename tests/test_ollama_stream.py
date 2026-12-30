import unittest
from types import SimpleNamespace
from unittest.mock import patch

from ollama import ChatResponse

import brain


class OllamaStreamTests(unittest.TestCase):
    def test_accumulates_text_and_tool_call(self):
        chunks = [
            ChatResponse(message={"role": "assistant", "content": "При"}),
            ChatResponse(
                message={
                    "role": "assistant",
                    "content": "вет",
                    "tool_calls": [
                        {
                            "function": {
                                "name": "read_file",
                                "arguments": {"path": "README.md"},
                            }
                        }
                    ],
                }
            ),
            ChatResponse(
                message={"role": "assistant", "content": ""}, done=True, eval_count=2
            ),
        ]
        client = SimpleNamespace(chat=lambda **kwargs: (chunk for chunk in chunks))
        with patch("ollama.Client", return_value=client):
            result = brain._ask_ollama([{"role": "user", "content": "hi"}])
        self.assertEqual(result.message.content, "Привет")
        self.assertEqual(result.assistant_message["content"], "Привет")
        self.assertEqual(
            result.message.tool_calls[0].function.arguments, {"path": "README.md"}
        )

    def test_interrupted_stream_does_not_execute_tools(self):
        client = SimpleNamespace(
            chat=lambda **kwargs: (
                chunk
                for chunk in [
                    ChatResponse(message={"role": "assistant", "content": "partial"})
                ]
            )
        )
        with patch("ollama.Client", return_value=client):
            with self.assertRaises(RuntimeError):
                brain._ask_ollama([])
