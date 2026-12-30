import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


class StartupTests(unittest.TestCase):
    def test_help_and_import_skip_setup(self):
        with tempfile.TemporaryDirectory() as config:
            for args in [["main.py", "--help"], ["-c", "import main, yt_analytics"]]:
                subprocess.run(
                    [sys.executable, *args],
                    env={**os.environ, "XDG_CONFIG_HOME": config},
                    stdin=subprocess.DEVNULL,
                    check=True,
                )
            self.assertEqual(list(Path(config).iterdir()), [])

    def test_reinstall_preserves_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = root / "config/kakapo/env"
            config.parent.mkdir(parents=True)
            config.write_text("export KAKAPO_BACKEND=openrouter\n")
            binaries = root / "bin"
            binaries.mkdir()
            for name in ("magick", "uv"):
                stub = binaries / name
                stub.write_text("#!/bin/sh\nexit 0\n")
                stub.chmod(0o700)
            env = dict(
                os.environ,
                HOME=tmp,
                XDG_CONFIG_HOME=str(root / "config"),
                PATH=f"{binaries}:{os.environ['PATH']}",
            )
            mode_file = config.with_name("install-mode")
            launcher = root / ".local/bin/kakapo"
            for flag, mode in (
                ("--lite", "lite"),
                (None, "lite"),
                ("--full", "full"),
                (None, "full"),
                ("--lite", "lite"),
            ):
                with self.subTest(flag=flag):
                    args = ["bash", "install.sh", "--no-run"]
                    if flag:
                        args.append(flag)
                    subprocess.run(args, env=env, stdin=subprocess.DEVNULL, check=True)
                    self.assertEqual(mode_file.read_text().strip(), mode)
                    self.assertIn(f"KAKAPO_INSTALL_MODE={mode}", launcher.read_text())
                    self.assertEqual(
                        "--no-default-groups" in launcher.read_text(), mode == "lite"
                    )
                    self.assertEqual(
                        config.read_text(), "export KAKAPO_BACKEND=openrouter\n"
                    )

    def test_chat_recovers_and_handles_unknown_command_offline(self):
        import shutil

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for source in [*Path(".").glob("*.py"), Path("system_prompt.txt")]:
                shutil.copy(source, root)
            chats = root / "out/.chats"
            chats.mkdir(parents=True)
            (chats / "chat_1.json").write_text("{")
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
                input="/chat 1\n/unknown\n/new\n/exit\n",
                text=True,
                capture_output=True,
                check=True,
                timeout=15,
            )
            self.assertIn("Неизвестная команда", result.stdout)
            self.assertTrue(list(chats.glob("*.broken")))
            self.assertFalse(result.stderr, result.stderr)

    def test_startup_does_not_restore_old_chat(self):
        import shutil

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for source in [*Path(".").glob("*.py"), Path("system_prompt.txt")]:
                shutil.copy(source, root)
            chats = root / "out/.chats"
            chats.mkdir(parents=True)
            old = '[{"role":"user","content":"AUDIT_OLD_CHAT"}]'
            (chats / "chat_1.json").write_text(old)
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
                text=True,
                capture_output=True,
                check=True,
                timeout=15,
            )
            self.assertEqual((chats / "chat_1.json").read_text(), old)
            self.assertEqual((chats / "chat_2.json").read_text(), "[]")
            self.assertNotIn("AUDIT_OLD_CHAT", result.stdout)
