import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import tools


class ToolSecurityTests(unittest.TestCase):
    def test_secret_names(self):
        for name in (
            "api_key.txt",
            "secretkey.txt",
            "client_secret.json",
            "access_token.json",
            "refreshToken.txt",
            "token222.txt",
            "secret123.txt",
            "privatekey.pem",
            "passwd.txt",
            "keyfile.txt",
            "id_rsa",
            "mytoken2.txt",
            "accesskey.txt",
        ):
            with self.subTest(name=name):
                self.assertTrue(tools.protected_name(Path(name)))
        for name in ("secretary_notes.txt", "tokenomics.md"):
            self.assertFalse(tools.protected_name(Path(name)))

    def test_protected_path_components(self):
        for name in (
            ".aws/config",
            ".ssh/config",
            ".gnupg/data",
            "secrets/data.json",
            ".env.production",
            "APIKey.json",
            "api-key.json",
            "id_rsa.pub",
            ".npmrc",
            "config/.npmrc",
            "key.pem",
            "cert.PEM",
            "key.pem.bak",
            ".git/config",
            "repo/.git/objects/data",
            ".pypirc",
            ".netrc",
            ".gitconfig",
            ".kakapo_history",
            "profile.txt",
            "out/.chats/chat.json",
            "out/.sessions/history.json",
            "key.key",
            "cert.p12",
            "cert.pfx",
            "store.jks",
            "key.txt",
            "id_rsa_backup",
            "production.env",
            "apiKey.json",
            "secretKey.json",
        ):
            with self.subTest(name=name):
                self.assertTrue(tools.protected_name(Path(name)))
        for name in (
            "monkeyfile.txt",
            "tokenomics.md",
            "secretary_notes.txt",
            "docs/public_data.json",
            "npmrc.md",
            "pem.md",
            ".github/config",
            "docs/git/config",
        ):
            with self.subTest(name=name):
                self.assertFalse(tools.protected_name(Path(name)))

    def test_symlink_names_and_targets_are_protected(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            out = base / "out"
            out.mkdir()
            public = out / "data.txt"
            public.write_text("public", encoding="utf-8")
            secret = out / "secret.txt"
            secret.write_text("sensitive", encoding="utf-8")
            (out / "token.txt").symlink_to(public)
            (out / "alias.txt").symlink_to(secret)
            (out / "public_alias.txt").symlink_to(public)
            with (
                patch.object(tools, "BASE_DIR", base),
                patch.object(tools, "OUT_DIR", out),
            ):
                for name in ("token.txt", "alias.txt"):
                    with self.subTest(name=name):
                        self.assertEqual(
                            tools.read_file(out / name), "Отказано в доступе"
                        )
                        self.assertEqual(
                            tools.write_file(str(out / name), "changed"),
                            "Отказано в доступе",
                        )
                self.assertEqual(tools.read_file(out / "public_alias.txt"), "public")
                self.assertFalse(
                    tools.write_file(
                        str(out / "public_alias.txt"), "updated"
                    ).startswith("OK:")
                )
            self.assertEqual(public.read_text(encoding="utf-8"), "public")
            self.assertEqual(secret.read_text(encoding="utf-8"), "sensitive")

    def test_output_symlinks_and_traversal_are_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp) / "project"
            base.mkdir()
            external = Path(tmp) / "external"
            external.mkdir()
            out = base / "out"
            with (
                patch.object(tools, "BASE_DIR", base),
                patch.object(tools, "OUT_DIR", out),
            ):
                out.symlink_to(external, target_is_directory=True)
                for name in ("out/marker.txt", "out/.sessions/marker.txt"):
                    self.assertFalse(tools.write_file(name, "marker").startswith("OK:"))
                out.unlink()
                out.mkdir()
                (out / "linked").symlink_to(external, target_is_directory=True)
                (out / "internal").symlink_to(out, target_is_directory=True)
                for name in (
                    "out/linked/marker.txt",
                    "out/internal/marker.txt",
                    "out/../marker.txt",
                ):
                    self.assertFalse(tools.write_file(name, "marker").startswith("OK:"))
                self.assertTrue(
                    tools.write_file("out/reports/marker.txt", "one").startswith("OK:")
                )
                self.assertTrue(
                    tools.write_file("out/reports/marker.txt", "two", "a").startswith(
                        "OK:"
                    )
                )
                self.assertEqual((out / "reports/marker.txt").read_text(), "onetwo")
                self.assertTrue(
                    tools.write_file("out/reports/marker.txt", "x").startswith("OK:")
                )
                self.assertEqual((out / "reports/marker.txt").read_text(), "x")
                self.assertEqual(list(external.iterdir()), [])

    def test_date_file_requires_approval(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp) / "project"
            base.mkdir()
            (base / "out").mkdir()
            external = Path(tmp) / "external.txt"
            internal = base / "out/token.json"
            for path in (external, internal):
                path.write_text("AUDIT_MARKER")
            with (
                patch.object(tools, "BASE_DIR", base),
                patch.object(tools.sys.stdin, "isatty", return_value=False),
                patch.object(tools.subprocess, "run") as run,
            ):
                for command in (f"date -f {external}", f"date --file={external}"):
                    self.assertIn("подтверждения", tools.shell(command))
                for command in (f"date -f {internal}", f"date --file={internal}"):
                    self.assertIn("защищённым именам", tools.shell(command))
                run.assert_not_called()
            with (
                patch.object(tools.sys.stdin, "isatty", return_value=True),
                patch.object(tools, "confirm_command", return_value=False) as confirm,
                patch.object(tools.subprocess, "run") as run,
            ):
                self.assertIn("защищённым именам", tools.shell(f"date -f {internal}"))
                confirm.assert_not_called()
                run.assert_not_called()

    def test_text_and_images_share_read_policy(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp) / "project"
            base.mkdir()
            external = Path(tmp) / "external.png"
            external.write_text("AUDIT_MARKER")
            with patch.object(tools, "BASE_DIR", base):
                for name in (
                    ".npmrc",
                    ".pypirc",
                    ".netrc",
                    "key.pem",
                    ".git/config",
                    "out/.chats/chat.json",
                    "out/.sessions/history.json",
                    ".kakapo_history",
                ):
                    path = base / name
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_text("AUDIT_MARKER")
                    self.assertEqual(tools.read_file(name), "Отказано в доступе")
                    self.assertEqual(tools.show_any_image(name), "Отказано в доступе")
                for path in (external, Path(tmp) / "missing.png"):
                    with patch("builtins.input", return_value="n"):
                        self.assertEqual(
                            tools.show_any_image(path), "Отказано в доступе"
                        )
                        self.assertEqual(tools.read_file(path), "Отказано в доступе")

    def test_operators_are_rejected_without_execution(self):
        with patch.object(tools.subprocess, "run") as run:
            for command in ("echo hi>out/x", "echo hi >out/x", "echo hi|cat"):
                self.assertIn("не поддерживаются", tools.shell(command))
            run.assert_not_called()
        self.assertIn("hi>out/x", tools.shell("echo 'hi>out/x'"))

    def test_flags_are_checked_in_command_context(self):
        with (
            patch.object(tools.sys.stdin, "isatty", return_value=True),
            patch.object(tools, "confirm_command", return_value=True),
            patch.object(
                tools,
                "run_bounded",
                return_value=SimpleNamespace(stdout="OK", stderr="", returncode=0),
            ) as run,
        ):
            for command in (
                "find . -name '*.py' -print",
                "find . -maxdepth 1 -type d",
                "git status --short",
            ):
                self.assertEqual(tools.shell(command), "OK")
            for command in (
                "rm -Rf out/example",
                "/bin/rm -r out/example",
                "cp source destination",
            ):
                self.assertIn("нельзя", tools.shell(command))
            self.assertEqual(run.call_count, 3)
        with (
            patch.object(tools.sys.stdin, "isatty", return_value=True),
            patch.object(tools.sys.stdout, "isatty", return_value=True),
            patch.object(tools, "confirm_command", return_value=True),
            patch.object(
                tools, "search_project", return_value="безопасный поиск"
            ) as search,
        ):
            self.assertEqual(tools.shell("grep -rn secret ."), "безопасный поиск")
        search.assert_called_once_with("secret")
