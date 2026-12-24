import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import tools


class ToolSecurityTests(unittest.TestCase):
    def test_secret_names(self):
        for name in ("api_key.txt", "secretkey.txt", "client_secret.json",
                     "access_token.json", "refreshToken.txt", "token222.txt", "secret123.txt",
                     "privatekey.pem", "passwd.txt", "keyfile.txt", "id_rsa",
                     "mytoken2.txt", "accesskey.txt"):
            with self.subTest(name=name):
                self.assertTrue(tools.protected_name(Path(name)))
        for name in ("secretary_notes.txt", "tokenomics.md"):
            self.assertFalse(tools.protected_name(Path(name)))

    def test_operators_are_rejected_without_execution(self):
        with patch.object(tools.subprocess, "run") as run:
            for command in ("echo hi>out/x", "echo hi >out/x", "echo hi|cat"):
                self.assertIn("не поддерживаются", tools.shell(command))
            run.assert_not_called()
        self.assertIn("hi>out/x", tools.shell("echo 'hi>out/x'"))

    def test_flags_are_checked_in_command_context(self):
        with patch.object(tools.sys.stdin, "isatty", return_value=True), patch.object(
            tools, "confirm_command", return_value=True
        ), patch.object(tools.subprocess, "run", return_value=SimpleNamespace(
            stdout="OK", stderr="", returncode=0
        )) as run:
            for command in ("find . -name '*.py' -print", "sort -r README.md", "cp -r source destination"):
                self.assertEqual(tools.shell(command), "OK")
            for command in ("rm -Rf out/example", "/bin/rm -r out/example", "grep -rn secret ."):
                self.assertIn("нельзя", tools.shell(command))
            self.assertEqual(run.call_count, 3)
