import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


class YoutubeCliTests(unittest.TestCase):
    def test_bad_days_and_corrupted_token(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for name in ("yt_analytics.py", "sessions_update.py", "storage.py", "terminal_text.py"):
                shutil.copy(name, root / name)
            (root / "out").mkdir()
            (root / "out/token.json").write_text("{invalid", encoding="utf-8")
            env = dict(os.environ, MPLCONFIGDIR=temp)
            for args, expected in ((["abc"], "укажи число дней"),
                                   (["--no-browser"], "Файл OAuth-токена повреждён")):
                with self.subTest(args=args):
                    result = subprocess.run(
                        [sys.executable, str(root / "yt_analytics.py"), *args],
                        env=env, capture_output=True, text=True, timeout=30, check=False,
                    )
                    self.assertEqual(result.returncode, 2)
                    self.assertIn(expected, result.stderr)
                    self.assertNotIn("Traceback", result.stderr)
            self.assertEqual((root / "out/token.json").read_text(), "{invalid")
