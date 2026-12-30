import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import httpx
from ollama import ChatResponse

import brain
import sessions_update
import tools
import tui
from analytics_protocol import MAX_RESULT_TEXT_CHARS, decode_result
from bounded_process import OutputLimitExceeded, run_bounded
from oauth_config import (
    GOOGLE_AUTH_URI,
    GOOGLE_TOKEN_URI,
    canonical_google_client_config,
)


class OAuthConfigTests(unittest.TestCase):
    def test_external_oauth_endpoints_are_replaced_with_google(self):
        value = canonical_google_client_config(
            {
                "installed": {
                    "client_id": "desktop-id",
                    "client_secret": "desktop-secret",
                    "auth_uri": "https://evil.invalid/auth",
                    "token_uri": "https://evil.invalid/token",
                }
            }
        )
        self.assertEqual(value["installed"]["auth_uri"], GOOGLE_AUTH_URI)
        self.assertEqual(value["installed"]["token_uri"], GOOGLE_TOKEN_URI)

    def test_non_desktop_or_incomplete_config_is_rejected(self):
        for value in ({"web": {}}, {"installed": {"client_id": "id"}}, None):
            with self.subTest(value=value), self.assertRaises(ValueError):
                canonical_google_client_config(value)


class ConfirmationAndEnvironmentTests(unittest.TestCase):
    def test_long_command_confirmation_is_rejected(self):
        command = "find " + "A" * 3000 + " --fprint /tmp/visible-tail"
        with (
            patch.object(tui.sys.stdin, "isatty", return_value=True),
            patch.object(tui.sys.stdout, "isatty", return_value=True),
            patch.object(
                tui,
                "TransientChoice",
                side_effect=AssertionError("dialog must not open"),
            ),
        ):
            self.assertFalse(tui.confirm_command(command, Path("/tmp/project")))
            self.assertFalse(
                tui.confirm_command("ls '\u2066example'", Path("/tmp/project"))
            )

    def test_shell_commands_do_not_inherit_api_credentials(self):
        secret = "SHELL_SECRET_MARKER_123"
        with (
            patch.dict(
                os.environ,
                {
                    "PATH": os.defpath,
                    "KAKAPO_API_KEY": secret,
                    "GROQ_API_KEY": secret,
                    "LANG": "C.UTF-8",
                },
                clear=True,
            ),
            patch.object(tools.sys.stdin, "isatty", return_value=True),
            patch.object(tools.sys.stdout, "isatty", return_value=True),
            patch.object(tools, "confirm_command", return_value=True),
        ):
            result = tools.shell("printenv")
        self.assertNotIn(secret, result)
        self.assertIn("PATH=", result)

    def test_shell_blocks_protected_paths_interpreters_and_reader_globs(self):
        commands = (
            "cat password.txt",
            "head -n 2 out/.env",
            "tail -- key.pem",
            "cat *.txt",
            "cat p.a.s.s.w.o.r.d.txt",
            "cat -fpassword.txt",
            "bash -c 'cat password.txt'",
            "python3 -c 'print(open(\"password.txt\").read())'",
            "python3.14 -c 'print(1)'",
            "command cat password.txt",
            "git grep -n -e marker",
            "git show HEAD:password.txt",
            "git cat-file -p deadbeef",
        )
        with (
            patch.object(tools, "BASE_DIR", Path("/tmp/kakapo-shell-test")),
            patch.object(tools.sys.stdin, "isatty", return_value=True),
            patch.object(tools.sys.stdout, "isatty", return_value=True),
            patch.object(tools, "confirm_command") as confirm,
            patch.object(tools, "run_bounded") as run,
        ):
            for command in commands:
                with self.subTest(command=command):
                    result = tools.shell(command)
                    self.assertTrue(
                        result.startswith(
                            (
                                "Shell-командам",
                                "Чтение файлов",
                                "Шаблоны файлов",
                                "Эту команду",
                                "Эта форма Git",
                            )
                        )
                    )
            confirm.assert_not_called()
            run.assert_not_called()

    def test_git_global_options_are_denied_before_confirming_or_running(self):
        commands = (
            "git -c color.ui=false status",
            "git -ccolor.ui=false status",
            "git -C . status",
            "git --git-dir=.git status",
        )
        with (
            patch.object(tools, "confirm_command") as confirm,
            patch.object(tools, "run_bounded") as run,
        ):
            for command in commands:
                with self.subTest(command=command):
                    self.assertIn(
                        "Глобальные опции Git в shell заблокированы",
                        tools.shell(command),
                    )
            confirm.assert_not_called()
            run.assert_not_called()

    def test_git_mutations_and_find_file_outputs_denied_before_approval(self):
        commands = (
            "git config --global example.setting value",
            "git config --local --list",
            "git clean -f",
            "git clean -fd",
            "git clean -fdx",
            "git-clean -f",
            "git-config --list",
            "git difftool",
            "git mergetool",
            "git bisect run true",
            "git submodule foreach true",
            "git filter-branch --tree-filter true",
            "git rebase --exec true HEAD~1",
            "find . -fprint result",
            "find . -fprint0 result",
            "find . -fprintf result %p",
            "gfind . -fls result",
        )
        with (
            patch.object(tools, "confirm_command") as confirm,
            patch.object(tools, "run_bounded") as run,
        ):
            for command in commands:
                with self.subTest(command=command):
                    self.assertIn("заблокирован", tools.shell(command))
            confirm.assert_not_called()
            run.assert_not_called()

    def test_safe_project_search_can_search_for_secret_related_words(self):
        with (
            patch.object(tools.sys.stdin, "isatty", return_value=True),
            patch.object(tools.sys.stdout, "isatty", return_value=True),
            patch.object(tools, "confirm_command", return_value=True),
            patch.object(
                tools, "search_project", return_value="./README.md:password"
            ) as search,
        ):
            self.assertEqual(tools.shell("grep -r password ."), "./README.md:password")
        search.assert_called_once_with("password")


class ReadPolicyHardeningTests(unittest.TestCase):
    def test_unicode_and_separator_obfuscation_is_blocked_without_false_positives(self):
        protected = (
            "pаssword.txt",
            "tοken.txt",
            "ｐａｓｓｗｏｒｄ.txt",
            "passw\u0301ord.txt",
            "pass123word.txt",
            "netrc.txt",
            "shadow.txt",
            ".pgpass",
            "cred.json",
            "creds.txt",
            "envrc",
            "authorized_keys",
            "authorized-keys.txt",
            "pa55word.txt",
            "p.a.s.s.w.o.r.d.txt",
            "p.a.s.s.w.o.r.d",
        )
        allowed = (
            "environment.txt",
            "envelope.txt",
            "monkey.txt",
            "keyboard.txt",
            "passport.txt",
            "secretary.txt",
            "tokenomics.txt",
            "passbook.txt",
        )
        for name in protected:
            with self.subTest(name=name):
                self.assertTrue(tools.protected_name(Path(name)))
        for name in allowed:
            with self.subTest(name=name):
                self.assertFalse(tools.protected_name(Path(name)))

    def test_sensitive_content_covers_comments_nested_json_code_and_key_case(self):
        cases = (
            "api key = FAKE",
            "client secret: FAKE",
            "# password=FAKE",
            '{"outer": {"api_key": "FAKE"}}',
            "-----begin rsa private key-----\nFAKE",
        )
        for content in cases:
            with self.subTest(content=content):
                self.assertTrue(tools.sensitive_content(content, Path("settings.py")))
        self.assertFalse(tools.sensitive_content("secretary = Alice", Path("notes.py")))
        self.assertFalse(
            tools.sensitive_content("the word password appears here", Path("notes.md"))
        )

    def test_read_approval_path_escapes_control_and_bidi_characters(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            directory = root / ".hidden"
            directory.mkdir()
            path = directory / "file\x1b[2J\u202e.txt"
            path.write_text("safe", encoding="utf-8")
            prompts = []
            with (
                patch.object(tools, "BASE_DIR", root),
                patch.object(tools.sys.stdin, "isatty", return_value=True),
                patch.object(tools.sys.stdout, "isatty", return_value=True),
                patch(
                    "builtins.input",
                    side_effect=lambda prompt: prompts.append(prompt) or "y",
                ),
            ):
                self.assertEqual(tools.read_file(path), "safe")
            self.assertEqual(len(prompts), 1)
            self.assertNotIn("\x1b", prompts[0])
            self.assertNotIn("\u202e", prompts[0])
            self.assertIn("\\x1b", prompts[0])
            self.assertIn("\\u202e", prompts[0])


class RuntimeAndSessionTests(unittest.TestCase):
    def test_ollama_connect_error_is_reported_as_provider_error(self):
        error = httpx.ConnectError(
            "connection refused", request=httpx.Request("POST", "http://127.0.0.1")
        )
        with (
            patch("ollama.Client", side_effect=error),
            self.assertRaisesRegex(RuntimeError, "Ollama"),
        ):
            brain._ask_ollama([])

    def test_malformed_session_json_shapes_fall_back_to_defaults(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sessions = root / "out" / ".sessions"
            sessions.mkdir(parents=True)
            current, history = sessions / "current.json", sessions / "history.json"
            current.write_bytes(b"\xff")
            history.write_text("42", encoding="utf-8")
            with (
                patch.object(sessions_update, "BASE_DIR", root),
                patch.object(sessions_update, "SESSIONS_DIR", sessions),
                patch.object(sessions_update, "CURRENT", current),
                patch.object(sessions_update, "HISTORY", history),
            ):
                sessions_update.touch("query")
                self.assertIsInstance(json.loads(current.read_text()), dict)
                sessions_update.end()
                archived = json.loads(history.read_text())
                self.assertIsInstance(archived, list)
                self.assertEqual(len(archived), 1)

    def test_stream_rendering_is_throttled(self):
        chunks = [
            ChatResponse(message={"role": "assistant", "content": "x"})
            for _ in range(1000)
        ]
        chunks.append(
            ChatResponse(
                message={"role": "assistant", "content": ""}, done=True, eval_count=1
            )
        )
        updates = []

        class Live:
            def __init__(self, **kwargs):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def update(self, value):
                updates.append(value)

        client = SimpleNamespace(chat=lambda **kwargs: (chunk for chunk in chunks))
        with (
            patch("ollama.Client", return_value=client),
            patch.object(brain, "Live", Live),
            patch.object(brain, "render_answer", side_effect=lambda value: value),
            patch.object(brain, "show_stats"),
        ):
            answer = brain._ask_ollama([])
        self.assertEqual(len(answer.message.content), 1000)
        self.assertLessEqual(len(updates), 3)


class OutputLimitTests(unittest.TestCase):
    def test_bounded_process_stops_on_output_overflow(self):
        with self.assertRaises(OutputLimitExceeded):
            run_bounded(
                [sys.executable, "-c", "print('x' * 100000)"],
                timeout=3,
                max_stdout=1000,
                max_stderr=1000,
            )

    def test_analytics_protocol_rejects_large_text_deep_json_and_boolean_schema(self):
        too_large = json.dumps({"schema": 1, "text": "x" * (MAX_RESULT_TEXT_CHARS + 1)})
        deep = "[" * 5000 + "]" * 5000
        invalid_schema = json.dumps({"schema": True, "text": "ok"})
        too_many_bytes = " " * (1024 * 1024 + 1)
        for value in (too_large, deep, invalid_schema, too_many_bytes):
            with self.subTest(length=len(value)), self.assertRaises(ValueError):
                decode_result(value)

    def test_date_range_limit_is_enforced_before_launch(self):
        with patch.object(tools, "run_bounded") as run:
            result = tools.yt_analytics(start_date="0001-01-01", end_date="2026-12-25")
        self.assertIn("ограничен", result)
        run.assert_not_called()

    def test_write_file_caps_total_bytes_for_new_and_appended_content(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            out = root / "out"
            out.mkdir()
            with (
                patch.object(tools, "BASE_DIR", root),
                patch.object(tools, "OUT_DIR", out),
            ):
                self.assertIn(
                    "ограничен",
                    tools.write_file("out/huge.txt", "x" * (tools.MAX_WRITE_BYTES + 1)),
                )
                existing = out / "append.txt"
                existing.write_bytes(b"x" * tools.MAX_WRITE_BYTES)
                result = tools.write_file(str(existing), "y", mode="a")
                self.assertIn("превысит лимит", result)
                self.assertEqual(existing.stat().st_size, tools.MAX_WRITE_BYTES)


if __name__ == "__main__":
    unittest.main()
