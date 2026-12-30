import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from main import compact_context
from tui import render_answer, render_history_lines


class ContextAndHistoryTests(unittest.TestCase):
    def test_budget_preserves_current_tool_call_and_result(self):
        system = {"role": "system", "content": "System"}
        old = {"role": "user", "content": "Old question"}
        recent = {"role": "assistant", "content": "First " + "x" * 3000 + " Last"}
        user = {"role": "user", "content": "Current question"}
        call = {"role": "assistant", "content": None, "tool_calls": [{"id": "call_1"}]}
        result = {"role": "tool", "content": "42", "tool_call_id": "call_1"}

        messages = compact_context([system, old, recent], 600, [user, call, result])

        self.assertEqual(messages[0], system)
        self.assertEqual(messages[-3:], [user, call, result])
        self.assertNotIn(old, messages)
        self.assertTrue(messages[1]["content"].startswith("First "))
        self.assertTrue(messages[1]["content"].endswith(" Last"))
        self.assertLessEqual(
            sum(len(message.get("content") or "") for message in messages), 600
        )
        self.assertGreater(len(recent["content"]), 3000)

    def test_markdown_links_do_not_leak_terminal_link_sequences(self):
        lines = render_history_lines(
            [render_answer("[top_videos.csv](out/top_videos.csv)")], 100
        )
        rendered = "\n".join(lines)
        self.assertNotIn("\x1b]8;", rendered)
        self.assertEqual(rendered.count("top_videos.csv"), 1)

    def test_report_and_context_commands_offline(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for source in [*Path(".").glob("*.py"), Path("system_prompt.txt")]:
                shutil.copy(source, root)
            (root / "yt_analytics.py").write_text(
                "import json, sys\n"
                "assert '--all-time' in sys.argv and '--json' in sys.argv\n"
                "print('FONT_WARNING', file=sys.stderr)\n"
                "print(json.dumps({'schema': 1, 'text': 'REPORT_RETAINED', 'charts': []}))\n",
                encoding="utf-8",
            )
            observe = """
from contextlib import contextmanager
import main

@contextmanager
def observe(session, transcript):
    yield
    assert 'REPORT_RETAINED' in transcript

main.chat_screen = observe
main.main()
"""
            env = dict(
                os.environ,
                XDG_CONFIG_HOME=tmp,
                KAKAPO_BACKEND="ollama",
                KAKAPO_SETUP_REQUIRED="0",
                KAKAPO_CONTEXT_CHARS="24000",
            )
            result = subprocess.run(
                [sys.executable, "-c", observe],
                cwd=root,
                env=env,
                text=True,
                input="/report all\n/max-tokens 2048\n/context\n/report-mode full\n/chat 999\n/exit\n",
                capture_output=True,
                check=True,
                timeout=15,
            )
            self.assertIn("Лимит ответа: 2048 токенов", result.stdout)
            self.assertIn("Режим отчётов: full", result.stdout)
            self.assertIn("Чат #999 не найден", result.stdout)
            self.assertNotIn("FONT_WARNING", result.stderr)
            saved = json.loads((root / "out/.chats/chat_1.json").read_text())
            self.assertEqual(
                [(entry["role"], entry["content"]) for entry in saved],
                [("user", "/report all"), ("assistant", "REPORT_RETAINED")],
            )

    def test_bad_tool_arguments_return_a_tool_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for source in [*Path(".").glob("*.py"), Path("system_prompt.txt")]:
                shutil.copy(source, root)
            observe = """
from types import SimpleNamespace
import brain
import main

calls = 0

def ask(messages, *, allow_tools):
    global calls
    calls += 1
    if calls == 1:
        tool = SimpleNamespace(
            id="call_1", function=SimpleNamespace(name="yt_analytics", arguments=[])
        )
        return SimpleNamespace(
            assistant_message={"role": "assistant", "content": "", "tool_calls": []},
            message=SimpleNamespace(tool_calls=[tool]),
        )
    last = messages[-1]
    assert last["role"] == "tool" and last["tool_call_id"] == "call_1"
    assert "объектом JSON" in last["content"]
    return SimpleNamespace(
        assistant_message={"role": "assistant", "content": "RECOVERED"},
        message=SimpleNamespace(tool_calls=None),
    )

brain.ask = ask
main.main()
assert calls == 2, calls
"""
            env = dict(
                os.environ,
                XDG_CONFIG_HOME=tmp,
                KAKAPO_BACKEND="ollama",
                KAKAPO_SETUP_REQUIRED="0",
            )
            subprocess.run(
                [sys.executable, "-c", observe],
                cwd=root,
                env=env,
                text=True,
                input="Покажи аналитику\n/exit\n",
                capture_output=True,
                check=True,
                timeout=15,
            )
            saved = json.loads((root / "out/.chats/chat_1.json").read_text())
            self.assertEqual(saved[-1]["content"], "RECOVERED")
