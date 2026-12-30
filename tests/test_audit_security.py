import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import main
import sessions_update
import storage
import tools
from security import load_provider_config, save_provider_config
from video_context import VideoContext


class AuditSecurityTests(unittest.TestCase):
    def test_credential_files_are_denied_for_text_and_images(self):
        names = (
            ".docker/config.json",
            ".kube/config",
            ".config/gh/hosts.yml",
            ".config/github/hosts.yml",
            ".yarnrc",
            ".yarnrc.yml",
            "service-account.json",
            "service_account.json",
            "service-account-prod.json",
            ".bash_history",
            ".zsh_history",
            ".python_history",
        )
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(tools, "BASE_DIR", Path(tmp)),
        ):
            for name in names:
                path = Path(tmp) / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("AUDIT_MARKER")
                with self.subTest(name=name):
                    self.assertTrue(tools.protected_name(path))
                    self.assertEqual(tools.read_file(name), "Отказано в доступе")
                    self.assertEqual(tools.show_any_image(name), "Отказано в доступе")

    def test_pipe_cannot_approve_external_read(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp) / "project"
            base.mkdir()
            outside = Path(tmp) / "outside.txt"
            outside.write_text("AUDIT_MARKER")
            code = (
                "from pathlib import Path; import tools; "
                "tools.BASE_DIR=Path(__import__('sys').argv[1]); "
                "print(tools.read_file(__import__('sys').argv[2]))"
            )
            result = subprocess.run(
                [sys.executable, "-c", code, str(base), str(outside)],
                input="y\n",
                text=True,
                capture_output=True,
                check=True,
            )
            self.assertNotIn("AUDIT_MARKER", result.stdout)
            self.assertIn("Отказано", result.stdout)

    def test_unknown_configs_and_hidden_paths_need_tty_approval(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(tools, "BASE_DIR", Path(tmp)),
        ):
            for name in ("config.json", ".unknown/settings.txt", "data.custom"):
                path = Path(tmp) / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("AUDIT_MARKER")
                with (
                    patch.object(tools.sys.stdin, "isatty", return_value=False),
                    patch("builtins.input", return_value="y") as prompt,
                ):
                    self.assertEqual(tools.read_file(name), "Отказано в доступе")
                    prompt.assert_not_called()
                with (
                    patch.object(tools.sys.stdin, "isatty", return_value=True),
                    patch.object(tools.sys.stdout, "isatty", return_value=True),
                    patch("builtins.input", return_value="y"),
                ):
                    self.assertEqual(tools.read_file(name), "AUDIT_MARKER")

    def test_existing_output_permissions_are_tightened(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            out = root / "out"
            out.mkdir()
            path = out / "existing.txt"
            with (
                patch.object(tools, "BASE_DIR", root),
                patch.object(tools, "OUT_DIR", out),
            ):
                for mode in ("w", "a"):
                    path.write_text("old")
                    path.chmod(0o644)
                    self.assertTrue(
                        tools.write_file(str(path), "new", mode).startswith("OK:")
                    )
                    self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_service_files_reject_symlinks_and_preserve_external_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "project"
            root.mkdir()
            external = Path(tmp) / "external"
            external.mkdir()
            marker = external / "marker.json"
            marker.write_text('{"marker":"AUDIT_MARKER"}')
            out = root / "out"
            out.symlink_to(external, target_is_directory=True)
            with patch.object(sessions_update, "BASE_DIR", root):
                with self.assertRaises(OSError):
                    sessions_update.atomic_write_json(
                        out / "marker.json", {"changed": True}
                    )
            out.unlink()
            out.mkdir()
            for service in (".chats", ".sessions"):
                link = out / service
                link.symlink_to(external, target_is_directory=True)
                with self.assertRaises(OSError):
                    storage.read_text(link / "marker.json", root=root)
                with self.assertRaises(OSError):
                    storage.atomic_write_json(link / "marker.json", {}, root=root)
                link.unlink()
            final = out / "marker.json"
            final.symlink_to(marker)
            with self.assertRaises(OSError):
                storage.atomic_write_json(final, {}, root=root)
            with self.assertRaises(OSError):
                storage.read_text(final, root=root)
            self.assertEqual(json.loads(marker.read_text()), {"marker": "AUDIT_MARKER"})
            self.assertEqual(len(list(external.iterdir())), 1)

    def test_directory_replacement_cannot_redirect_atomic_write(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "project"
            root.mkdir()
            out = root / "out"
            out.mkdir()
            external = Path(tmp) / "external"
            external.mkdir()
            original = os.replace

            def replace_with_swap(source, destination, **kwargs):
                out.rename(root / "original_out")
                out.symlink_to(external, target_is_directory=True)
                original(source, destination, **kwargs)

            with patch("storage.os.replace", side_effect=replace_with_swap):
                storage.atomic_write_json(out / "marker.json", {"ok": True}, root=root)
            self.assertEqual(list(external.iterdir()), [])
            self.assertEqual(
                json.loads((root / "original_out/marker.json").read_text()),
                {"ok": True},
            )

    def test_startup_rejects_output_and_service_symlinks(self):
        for component in ("out", "out/.chats", "out/.sessions", "out/.sessions/videos"):
            with (
                self.subTest(component=component),
                tempfile.TemporaryDirectory() as tmp,
            ):
                root = Path(tmp) / "project"
                root.mkdir()
                for source in [*Path(".").glob("*.py"), Path("system_prompt.txt")]:
                    shutil.copy(source, root)
                external = Path(tmp) / "external"
                external.mkdir()
                link = root / component
                link.parent.mkdir(parents=True, exist_ok=True)
                link.symlink_to(external, target_is_directory=True)
                env = dict(
                    os.environ,
                    XDG_CONFIG_HOME=tmp,
                    KAKAPO_BACKEND="ollama",
                    KAKAPO_SETUP_REQUIRED="0",
                )
                result = subprocess.run(
                    [sys.executable, "main.py"],
                    cwd=root,
                    env=env,
                    input="/exit\n",
                    capture_output=True,
                    text=True,
                    timeout=15,
                    check=False,
                )
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("симлинки запрещены", result.stderr)
                self.assertNotIn("Traceback", result.stderr)
                self.assertEqual(list(external.iterdir()), [])

    def test_video_context_rejects_symlinked_parent(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            external = root / "external"
            external.mkdir()
            link = root / "videos"
            link.symlink_to(external, target_is_directory=True)
            context = VideoContext(link / "chat.json", root=root)
            with self.assertRaises(OSError):
                context.remember({"id": "aaaaaaaaaaa", "title": "marker"})
            self.assertEqual(list(external.iterdir()), [])

    def test_profile_requires_opt_in_for_remote_provider_and_after_switch(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(tools, "BASE_DIR", Path(tmp)),
            patch.dict(os.environ, {}, clear=True),
        ):
            (Path(tmp) / "profile.txt").write_text("AUDIT_PROFILE")
            local = SimpleNamespace(BACKEND="ollama", BASE_URL="")
            remote = SimpleNamespace(
                BACKEND="openai", BASE_URL="https://api.example.invalid/v1"
            )
            self.assertIn("AUDIT_PROFILE", main.system_message("system", local))
            self.assertEqual(main.system_message("system", remote), "system")
            os.environ["OLLAMA_HOST"] = "http://remote.invalid:11434"
            self.assertEqual(main.system_message("system", local), "system")
            os.environ["KAKAPO_SHARE_PROFILE"] = "1"
            self.assertIn("AUDIT_PROFILE", main.system_message("system", remote))

    def test_config_is_private_data_not_executable_shell(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config/env"
            marker = Path(tmp) / "executed"
            value = f"$(touch {marker})"
            save_provider_config(path, {"KAKAPO_API_KEY": value})
            self.assertEqual(load_provider_config(path), {"KAKAPO_API_KEY": value})
            self.assertFalse(marker.exists())
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            path.chmod(0o644)
            with self.assertRaises(PermissionError):
                load_provider_config(path)
            path.chmod(0o600)
            alias = path.parent / "alias"
            alias.symlink_to(path)
            with self.assertRaises(OSError):
                load_provider_config(alias)
            with self.assertRaises(OSError):
                save_provider_config(alias, {"KAKAPO_API_KEY": "changed"})
            path.write_text(f"touch {marker}\n")
            with self.assertRaises(ValueError):
                load_provider_config(path)
            self.assertFalse(marker.exists())

    def test_installed_launcher_never_sources_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "project"
            root.mkdir()
            for source in [
                *Path(".").glob("*.py"),
                Path("system_prompt.txt"),
                Path("pyproject.toml"),
                Path("install.sh"),
            ]:
                shutil.copy(source, root)
            config = Path(tmp) / "config/kakapo/env"
            config.parent.mkdir(parents=True)
            marker = Path(tmp) / "executed"
            binaries = Path(tmp) / "bin"
            binaries.mkdir()
            (binaries / "magick").write_text("#!/bin/sh\nexit 0\n")
            (binaries / "uv").write_text(
                "#!/bin/sh\n"
                'if [ "$1" = sync ]; then [ "$2" = --locked ]; exit $?; fi\n'
                '[ "$1" = run ] && [ "$2" = --locked ] && [ "$3" = python ] || exit 91\n'
                'shift 3\nexec "$AUDIT_PYTHON" "$@"\n'
            )
            for binary in binaries.iterdir():
                binary.chmod(0o700)
            env = dict(
                os.environ,
                HOME=tmp,
                XDG_CONFIG_HOME=str(Path(tmp) / "config"),
                PATH=f"{binaries}:{os.environ['PATH']}",
                AUDIT_PYTHON=sys.executable,
                KAKAPO_BACKEND="ollama",
                KAKAPO_SETUP_REQUIRED="0",
            )
            for contents, expected in (
                (f"touch {marker}\n", 1),
                (f"export KAKAPO_API_KEY='$(touch {marker})'\n", 0),
            ):
                config.write_text(contents)
                subprocess.run(
                    ["bash", "install.sh", "--no-run"],
                    cwd=root,
                    env=env,
                    text=True,
                    capture_output=True,
                    check=True,
                    timeout=15,
                )
                result = subprocess.run(
                    [str(Path(tmp) / ".local/bin/kakapo")],
                    env=env,
                    input="/exit\n",
                    text=True,
                    capture_output=True,
                    check=False,
                    timeout=15,
                )
                self.assertEqual(result.returncode, expected, result.stderr)
                self.assertFalse(marker.exists())

    def test_private_reports_support_csv_and_png(self):
        with tempfile.TemporaryDirectory() as tmp:
            code = """
from pathlib import Path
import pandas as pd
from matplotlib.figure import Figure
import storage
import sys
root = Path(sys.argv[1])
with storage.private_writer(root / "report.csv", root=root) as handle:
    pd.DataFrame({"value": [1, 2]}).to_csv(handle, index=False)
figure = Figure()
figure.subplots().plot([1, 2])
with storage.private_writer(root / "report.png", root=root, binary=True) as handle:
    figure.savefig(handle, format="png")
"""
            subprocess.run(
                [sys.executable, "-c", code, tmp],
                env=dict(os.environ, MPLCONFIGDIR=tmp),
                capture_output=True,
                text=True,
                check=True,
                timeout=30,
            )
            csv = Path(tmp) / "report.csv"
            png = Path(tmp) / "report.png"
            self.assertEqual(csv.read_text(), "value\n1\n2\n")
            self.assertTrue(png.read_bytes().startswith(b"\x89PNG\r\n\x1a\n"))
            for path in (csv, png):
                self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_failed_atomic_write_preserves_original(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / "data.json"
            path.write_text("original")
            with self.assertRaises(RuntimeError):
                with storage.private_writer(path, root=root) as handle:
                    handle.write("partial")
                    raise RuntimeError("interrupted")
            self.assertEqual(path.read_text(), "original")
            self.assertEqual(list(root.iterdir()), [path])
