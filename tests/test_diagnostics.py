import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import diagnostics


class DiagnosticsTests(unittest.TestCase):
    def test_local_provider_and_missing_oauth(self):
        backend = SimpleNamespace(BACKEND="ollama", MODEL="local")
        response = SimpleNamespace(models=[SimpleNamespace(model="local:latest")])
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(diagnostics.tools, "OUT_DIR", Path(tmp)),
            patch("ollama.Client") as client,
        ):
            client.return_value.list.return_value = response
            result = diagnostics.doctor(backend)
        self.assertIn("модель найдена", result)
        self.assertIn("нет авторизации", result)

    def test_provider_errors_do_not_leak_key(self):
        backend = SimpleNamespace(BACKEND="ollama", MODEL="local")
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(diagnostics.tools, "OUT_DIR", Path(tmp)),
            patch.dict(os.environ, {"KAKAPO_API_KEY": "private-key"}),
            patch("ollama.Client", side_effect=ValueError("private-key")),
        ):
            result = diagnostics.doctor(backend)
        self.assertNotIn("private-key", result)
        self.assertIn("Ошибка", result)

    def test_remote_http_never_constructs_client(self):
        backend = SimpleNamespace(
            BACKEND="openai", MODEL="test", BASE_URL="http://example.invalid/v1"
        )
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(diagnostics.tools, "OUT_DIR", Path(tmp)),
            patch("diagnostics.OpenAI") as client,
        ):
            self.assertIn("Ошибка настройки", diagnostics.doctor(backend))
            client.assert_not_called()
