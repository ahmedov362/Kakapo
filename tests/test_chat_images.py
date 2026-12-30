import base64
import io
import tempfile
import unittest
from pathlib import Path

from PIL import Image

import storage
from chat_images import load_images, snapshot_path


class ChatImageHistoryTests(unittest.TestCase):
    def test_bad_snapshot_row_does_not_hide_valid_images(self):
        png = io.BytesIO()
        Image.new("RGB", (4, 4)).save(png, format="PNG")
        encoded = base64.b64encode(png.getvalue()).decode("ascii")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            chat = root / "chat_1.json"
            storage.atomic_write_json(
                snapshot_path(chat),
                [
                    ["out/invalid.png", encoded, None, []],
                    ["out/old.png", encoded, None],
                    ["out/current.png", encoded, 75, "anchor"],
                ],
                root=root,
            )
            self.assertEqual(
                load_images(chat, root=root),
                [
                    ("out/old.png", png.getvalue(), None, None),
                    ("out/current.png", png.getvalue(), 75, "anchor"),
                ],
            )
