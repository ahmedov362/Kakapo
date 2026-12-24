import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import main


class ConfigurationTests(unittest.TestCase):
    def test_change_provider_clears_old_credentials(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {
            "KAKAPO_API_KEY": "old-key", "GROQ_API_KEY": "old-groq",
            "KAKAPO_BASE_URL": "https://old.invalid"
        }), patch.object(main, "CONFIG_DIR", Path(tmp)), patch.object(
            main, "CONFIG_FILE", Path(tmp) / "env"
        ), patch("sys.stdin.isatty", return_value=True), patch(
            "builtins.input", side_effect=["1", ""]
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
            with patch.object(main, "CONFIG_FILE", config), patch(
                "sys.stdin.isatty", return_value=True
            ), patch("builtins.input", side_effect=KeyboardInterrupt):
                self.assertFalse(main.configure_provider())
            self.assertEqual(config.read_text(), "unchanged")
