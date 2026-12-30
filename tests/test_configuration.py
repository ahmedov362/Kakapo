import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import main
from security import prepare_private_file, validate_provider_url


class ConfigurationTests(unittest.TestCase):
    def test_change_provider_clears_old_credentials(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.dict(
                os.environ,
                {
                    "KAKAPO_API_KEY": "old-key",
                    "GROQ_API_KEY": "old-groq",
                    "KAKAPO_BASE_URL": "https://old.invalid",
                },
            ),
            patch.object(main, "CONFIG_DIR", Path(tmp)),
            patch.object(main, "CONFIG_FILE", Path(tmp) / "env"),
            patch("sys.stdin.isatty", return_value=True),
            patch("builtins.input", side_effect=["1", ""]),
        ):
            self.assertTrue(main.configure_provider())
            self.assertEqual(os.environ["KAKAPO_BACKEND"], "ollama")
            self.assertNotIn("KAKAPO_API_KEY", os.environ)
            self.assertNotIn("GROQ_API_KEY", os.environ)
            self.assertNotIn("KAKAPO_BASE_URL", os.environ)
            self.assertEqual((Path(tmp) / "env").stat().st_mode & 0o777, 0o600)

    def test_cancel_preserves_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "env"
            config.write_text("unchanged")
            with (
                patch.object(main, "CONFIG_FILE", config),
                patch("sys.stdin.isatty", return_value=True),
                patch("builtins.input", side_effect=KeyboardInterrupt),
            ):
                self.assertFalse(main.configure_provider())
            self.assertEqual(config.read_text(), "unchanged")


class SecurityConfigurationTests(unittest.TestCase):
    def test_provider_urls(self):
        for url in (
            "https://api.example.com/v1",
            "http://localhost:1234/v1",
            "http://127.0.0.1:11434/v1",
            "http://[::1]:1234/v1",
        ):
            with self.subTest(url=url):
                validate_provider_url(url)
        for url in (
            "http://example.invalid/v1",
            "https://user:pass@example.com/v1",
            "http://localhost.example.com/v1",
            "file:///tmp/api",
            "https://example.com:bad/v1",
            "https://example.com/v1?key=value",
        ):
            with self.subTest(url=url), self.assertRaises(ValueError):
                validate_provider_url(url)

    def test_client_rejects_remote_http_and_foreign_key(self):
        import brain

        with (
            patch.object(brain, "BACKEND", "openai"),
            patch.dict(os.environ, {"GROQ_API_KEY": "fake-groq"}, clear=True),
            patch.object(
                brain, "OpenAI", side_effect=RuntimeError("client sentinel")
            ) as client,
        ):
            with patch.object(brain, "BASE_URL", "http://example.invalid/v1"):
                with self.assertRaises(ValueError):
                    brain._ask_openai_compatible([])
                client.assert_not_called()
            with patch.object(brain, "BASE_URL", "https://example.invalid/v1"):
                with self.assertRaisesRegex(RuntimeError, "client sentinel"):
                    brain._ask_openai_compatible([])
                self.assertEqual(client.call_args.kwargs["api_key"], "lm-studio")

    def test_history_permissions_and_symlinks(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "history"
            previous = os.umask(0o022)
            try:
                prepare_private_file(path)
                self.assertEqual(path.stat().st_mode & 0o777, 0o600)
                path.write_text("marker")
                path.chmod(0o644)
                prepare_private_file(path)
                self.assertEqual(path.stat().st_mode & 0o777, 0o600)
                self.assertEqual(path.read_text(), "marker")
                alias = Path(tmp) / "alias"
                alias.symlink_to(path)
                with self.assertRaises(OSError):
                    prepare_private_file(alias)
            finally:
                os.umask(previous)
