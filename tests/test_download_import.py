import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from oauth_config import import_downloaded_client


class DownloadImportTest(unittest.TestCase):
    def test_selection_and_existing_destination(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            folders = [root / "Downloads", root / "Загрузки"]
            paths = [folder / "client_secret.json" for folder in folders]
            data = b'{"installed":{"client_id":"test","client_secret":"fixture"}}'
            for path in paths:
                path.parent.mkdir()
                path.write_bytes(data)
            target = root / "out" / "client_secret.json"
            with (
                patch("oauth_config.download_directories", return_value=folders),
                patch(
                    "oauth_config.storage.termux_storage_root", return_value=root
                ) as select_root,
            ):
                self.assertEqual(
                    import_downloaded_client(target, root=root),
                    (False, list(map(str, paths))),
                )
                self.assertFalse(target.exists())
                paths[1].unlink()
                self.assertEqual(
                    import_downloaded_client(target, root=root), (True, [str(paths[0])])
                )
                self.assertEqual(target.stat().st_mode & 0o777, 0o600)
                paths[0].write_bytes(b"changed")
                self.assertEqual(
                    import_downloaded_client(target, root=root), (False, [])
                )
                self.assertEqual(target.read_bytes(), data)
                select_root.assert_any_call(folders[0])
