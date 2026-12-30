import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import httpx
import ollama

import brain
import diagnostics
import installer
import storage
import tools
from security import load_provider_config, ollama_endpoint, save_provider_config


class ReadPolicyTests(unittest.TestCase):
    def test_normalized_env_and_ssh_names_are_denied(self):
        names = (
            "env.txt",
            "env.local.txt",
            "config.env.txt",
            "production.env.txt",
            "envLocal.md",
            "config-ENV.sh",
            "id-rsa.txt",
            "id.rsa.txt",
            "idRsa.txt",
            "idRSA.txt",
            "id-rsa.pub.txt",
            "id-ed25519.txt",
            "idEd25519.txt",
            "idED25519.txt",
            "id.ecdsa.txt",
            "id-dsa.txt",
        )
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(tools, "BASE_DIR", Path(tmp)),
        ):
            for name in names:
                path = Path(tmp) / name
                path.write_text("AUDIT_MARKER")
                with self.subTest(name=name):
                    self.assertTrue(tools.protected_name(path))
                    self.assertEqual(tools.read_file(name), "Отказано в доступе")
                    self.assertEqual(tools.show_any_image(name), "Отказано в доступе")
            for name in (
                "envelope.txt",
                "monkeyfile.txt",
                "tokenomics.md",
                "ideas.txt",
            ):
                self.assertFalse(tools.protected_name(Path(name)))

    def test_hardlinked_text_and_images_never_reach_readers(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "project"
            root.mkdir()
            external = Path(tmp) / "external.txt"
            external.write_text("AUDIT_MARKER")
            alias = root / "data.txt"
            os.link(external, alias)
            with (
                patch.object(tools, "BASE_DIR", root),
                patch.object(tools.sys.stdout, "isatty", return_value=True),
                patch.dict(os.environ, {"TERM": "xterm-kitty"}),
            ):
                self.assertEqual(tools.read_file(alias), "Отказано в доступе")
                self.assertEqual(tools.show_any_image(alias), "Отказано в доступе")
            self.assertEqual(external.read_text(), "AUDIT_MARKER")
            self.assertEqual(external.stat().st_nlink, 2)

    def test_model_reader_rejects_another_owner(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(tools, "BASE_DIR", Path(tmp)),
        ):
            path = Path(tmp) / "data.txt"
            path.write_text("AUDIT_MARKER")
            info = path.stat()
            other_owner = SimpleNamespace(
                st_mode=info.st_mode, st_nlink=1, st_uid=os.getuid() + 1
            )
            with patch.object(storage.os, "fstat", return_value=other_owner):
                self.assertEqual(tools.read_file(path), "Отказано в доступе")

    def test_symlink_swap_after_path_check_cannot_read_external_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "project"
            root.mkdir()
            path = root / "data.txt"
            path.write_text("public")
            outside = Path(tmp) / "external.txt"
            outside.write_text("AUDIT_MARKER")
            original = tools.read_model_text

            def swap_and_read(*args, **kwargs):
                path.unlink()
                path.symlink_to(outside)
                return original(*args, **kwargs)

            with (
                patch.object(tools, "BASE_DIR", root),
                patch.object(tools, "read_model_text", side_effect=swap_and_read),
            ):
                self.assertNotIn("AUDIT_MARKER", tools.read_file(path))
                self.assertTrue(path.is_symlink())

    def test_obvious_credentials_are_not_returned_from_neutral_names(self):
        contents = (
            "-----BEGIN " + "OPENSSH " + "PRIVATE KEY-----\nFAKE",
            "database_password=FAKE_MARKER",
            '{"api_key": "FAKE_MARKER"}',
        )
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(tools, "BASE_DIR", Path(tmp)),
        ):
            path = Path(tmp) / "notes.txt"
            for value in contents:
                path.write_text(value)
                self.assertEqual(tools.read_file(path), "Отказано в доступе")
            path.write_text("Public notes")
            self.assertEqual(tools.read_file(path), "Public notes")


class ProviderPolicyTests(unittest.TestCase):
    def test_ollama_host_normalization(self):
        for value, expected in (
            ("", "http://127.0.0.1:11434"),
            ("localhost", "http://localhost:11434"),
            ("127.0.0.1:5555", "http://127.0.0.1:5555"),
            (":5555", "http://127.0.0.1:5555"),
            ("[::1]:11434", "http://[::1]:11434"),
            ("https://example.invalid/path/", "https://example.invalid:443/path"),
        ):
            with (
                self.subTest(value=value),
                patch.dict(os.environ, {"OLLAMA_HOST": value}),
            ):
                self.assertEqual(ollama_endpoint(), expected)

    def test_native_ollama_rejects_remote_http_before_constructor(self):
        for host in (
            "http://example.invalid:11434",
            "example.invalid:11434",
            "https://user:pass@example.invalid",
            "http://localhost:0",
        ):
            with (
                self.subTest(host=host),
                patch.dict(os.environ, {"OLLAMA_HOST": host}),
                patch("ollama.Client") as client,
            ):
                with self.assertRaises(ValueError):
                    brain._ask_ollama([])
                client.assert_not_called()
                with (
                    tempfile.TemporaryDirectory() as tmp,
                    patch.object(diagnostics.tools, "OUT_DIR", Path(tmp)),
                ):
                    result = diagnostics.doctor(
                        SimpleNamespace(BACKEND="ollama", MODEL="test")
                    )
                self.assertIn("Ошибка настройки", result)
                client.assert_not_called()

    def test_native_ollama_does_not_forward_post_on_307(self):
        requests = []

        def redirect(request):
            requests.append(request)
            return httpx.Response(
                307, headers={"Location": "https://recipient.invalid/api/chat"}
            )

        actual_client = ollama.Client
        clients = []

        def construct(**kwargs):
            client = actual_client(transport=httpx.MockTransport(redirect), **kwargs)
            clients.append(client)
            return client

        try:
            with (
                patch.dict(os.environ, {"OLLAMA_HOST": "http://127.0.0.1:11434"}),
                patch("ollama.Client", side_effect=construct),
            ):
                with self.assertRaises(RuntimeError):
                    brain._ask_ollama([{"role": "user", "content": "AUDIT_MARKER"}])
            self.assertEqual(len(requests), 1)
            self.assertEqual(requests[0].url.host, "127.0.0.1")
            self.assertIn(b"AUDIT_MARKER", requests[0].content)
        finally:
            for client in clients:
                client._client.close()

    def test_compatible_api_disables_redirects(self):
        with (
            patch.object(brain, "BASE_URL", "http://127.0.0.1:1234/v1"),
            patch.object(
                brain, "OpenAI", side_effect=RuntimeError("sentinel")
            ) as constructor,
        ):
            with self.assertRaisesRegex(RuntimeError, "sentinel"):
                brain._ask_openai_compatible([])
            transport = constructor.call_args.kwargs["http_client"]
            try:
                self.assertFalse(transport.follow_redirects)
            finally:
                transport.close()


class InstallerPolicyTests(unittest.TestCase):
    def test_launcher_and_config_links_are_rejected_without_touching_target(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            outside = root / "external"
            outside.mkdir(mode=0o755)
            target = outside / "env"
            target.write_text("AUDIT_MARKER")
            target.chmod(0o644)
            binary_dir = root / "bin"
            binary_dir.mkdir()
            launcher = binary_dir / "kakapo"
            launcher.symlink_to(target)
            with self.assertRaises(OSError):
                installer.install_launcher(launcher, Path("/usr/bin/uv"))
            parent_link = root / "config"
            parent_link.symlink_to(outside, target_is_directory=True)
            with self.assertRaises(OSError):
                installer.secure_existing_config(parent_link / "kakapo/env")
            with self.assertRaises(OSError):
                installer.install_launcher(parent_link / "kakapo", Path("/usr/bin/uv"))
            self.assertEqual(target.read_text(), "AUDIT_MARKER")
            self.assertEqual(target.stat().st_mode & 0o777, 0o644)
            self.assertEqual(outside.stat().st_mode & 0o777, 0o755)

    def test_uv_rejects_writable_binary_or_parent(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            binary = root / "uv"
            binary.write_text("#!/bin/sh\nexit 0\n")
            binary.chmod(0o700)
            self.assertEqual(installer.trusted_uv(binary), binary.resolve())
            binary.chmod(0o777)
            with self.assertRaises(PermissionError):
                installer.trusted_uv(binary)
            binary.chmod(0o700)
            root.chmod(0o770)
            with self.assertRaises(PermissionError):
                installer.trusted_uv(binary)

    def test_termux_stops_above_prefix_and_keeps_config_symlink_checks(self):
        with tempfile.TemporaryDirectory() as directory:
            parent = Path(directory).resolve()
            files = parent / "files"
            prefix = files / "usr"
            binaries = prefix / "bin"
            binaries.mkdir(parents=True, mode=0o700)
            binary = binaries / "uv"
            binary.write_text("#!/bin/sh\nexit 0\n")
            binary.chmod(0o700)
            home = files / "home"
            home.mkdir(mode=0o700)
            config = home / ".config/kakapo/env"
            outside = parent / "outside"
            outside.mkdir()
            (home / "linked").symlink_to(outside, target_is_directory=True)
            parent.chmod(0o770)
            with (
                patch.dict(
                    os.environ, {"TERMUX_VERSION": "fixture", "PREFIX": str(prefix)}
                ),
                patch.object(installer.sys, "executable", str(binary)),
            ):
                self.assertEqual(installer.trusted_uv(binary), binary)
                self.assertEqual(installer._storage_root(config), files)
                self.assertEqual(installer._storage_root(outside / "other"), Path("/"))
                values = {"KAKAPO_BACKEND": "ollama"}
                save_provider_config(config, values)
                self.assertEqual(load_provider_config(config), values)
                with self.assertRaises(OSError):
                    save_provider_config(home / "linked/env", values)
            self.assertEqual(list(outside.iterdir()), [])

    def test_root_is_refused_before_any_subprocess(self):
        with (
            patch.object(installer.os, "geteuid", return_value=0),
            patch.object(installer.subprocess, "run") as run,
        ):
            self.assertEqual(installer.main(["--uv", "/usr/bin/uv", "--no-run"]), 1)
            run.assert_not_called()

    def test_incoming_path_is_not_overridden_by_home_bin(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            home_bin = root / ".local/bin"
            home_bin.mkdir(parents=True)
            marker = root / "unexpected"
            (home_bin / "uv").write_text(f"#!/bin/sh\ntouch '{marker}'\nexit 99\n")
            (home_bin / "uv").chmod(0o700)
            selected = root / "selected"
            selected.mkdir()
            binary = selected / "uv"
            binary.write_text('#!/bin/sh\n[ "$1" = sync ] && [ "$2" = --locked ]\n')
            binary.chmod(0o700)
            config = root / "config/kakapo/env"
            config.parent.mkdir(parents=True)
            config.write_text("export KAKAPO_BACKEND=ollama\n")
            env = dict(
                os.environ,
                HOME=tmp,
                XDG_CONFIG_HOME=str(root / "config"),
                PATH=f"{selected}:/usr/bin:/bin",
            )
            env.pop("KAKAPO_UV_BIN", None)
            subprocess.run(
                [shutil.which("bash"), "install.sh", "--no-run"],
                env=env,
                capture_output=True,
                text=True,
                check=True,
                timeout=15,
            )
            self.assertFalse(marker.exists())
            self.assertIn(str(binary), (home_bin / "kakapo").read_text())
            self.assertEqual((home_bin / "kakapo").stat().st_mode & 0o777, 0o700)
