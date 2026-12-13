from contextlib import closing
import json
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "wsl"))
import local_maintenance


class BackupTests(unittest.TestCase):
    def test_backup_keeps_default_and_per_library_albums(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            runtime = root / "runtime"
            (runtime / "albums/libraries").mkdir(parents=True)
            with closing(sqlite3.connect(root / "catalog.sqlite3")) as db:
                db.execute("PRAGMA user_version = 30")
            albums = {"albums.json": "旅行", "albums/libraries/0123456789abcdef.json": "游戏"}
            for path, name in albums.items():
                (runtime / path).write_text(json.dumps({"albums": [{"name": name}]}), encoding="utf-8")
            local_maintenance.backup(SimpleNamespace(runtime_root=runtime, data_root=root, library=None))
            with ZipFile(next((runtime / "backups").glob("*.zip"))) as archive:
                paths = {item["path"] for item in json.loads(archive.read("manifest.json"))["files"]}
                for path, name in albums.items():
                    self.assertIn(f"runtime/{path}", paths)
                    self.assertEqual(json.loads(archive.read(f"runtime/{path}"))["albums"][0]["name"], name)
