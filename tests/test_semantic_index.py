from __future__ import annotations

import hashlib
import io
import json
import math
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from contextlib import closing, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "wsl"))

import catalog
import review_server
import semantic_index



class CatalogFixture(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = self.root / "source"
        self.source.mkdir()
        self.database = self.root / "catalog.sqlite3"
        self.identity = "semantic-fixture"
        self.photos = {}
        for name, data in {
            "a.jpg": b"first photo", "duplicate.jpg": b"first photo", "b.png": b"second photo",
            "archived.HEIC": b"archived photo", "missing.jpg": b"missing photo", "video.MOV": b"video",
        }.items():
            (self.source / name).write_bytes(data)
            self.photos[name] = hashlib.sha256(data).hexdigest()
        self.scan()
        (self.source / "missing.jpg").unlink()
        self.scan()
        archive = self.root / "archive" / "batch"
        archive.mkdir(parents=True)
        (self.source / "archived.HEIC").rename(archive / "archived.HEIC")
        self.scan()
        with closing(sqlite3.connect(self.database)) as connection, connection:
            self.source_id = catalog.get_source_id(connection, self.identity)
            batch = connection.execute(
                """INSERT INTO archive_batches(source_id, name, archive_root, created_at, updated_at)
                   VALUES (?, 'batch', ?, 'now', 'now')""",
                (self.source_id, str(archive.parent)),
            ).lastrowid
            connection.execute(
                """INSERT INTO archive_items(batch_id, source_id, sha256, original_relative_path, state)
                   VALUES (?, ?, ?, 'archived.HEIC', 'archived')""",
                (batch, self.source_id, self.photos["archived.HEIC"]),
            )

    def scan(self):
        with redirect_stdout(io.StringIO()):
            catalog.command_scan(SimpleNamespace(
                database=str(self.database), source=str(self.source), source_identity=self.identity,
            ))


class StorageTests(CatalogFixture):
    def test_existing_schema_can_initialize_embeddings_idempotently(self):
        with closing(sqlite3.connect(self.database)) as connection:
            connection.execute("DROP TABLE asset_embeddings")
            catalog.initialize_schema(connection)
            catalog.initialize_schema(connection)
            self.assertEqual(connection.execute("PRAGMA user_version").fetchone()[0], catalog.SCHEMA_VERSION)
            indexes = connection.execute("PRAGMA index_list(asset_embeddings)").fetchall()
            self.assertIn("idx_asset_embeddings_source_model", {index[1] for index in indexes})
            self.assertEqual(semantic_index.total_assets(connection, self.source_id), 3)


if __name__ == "__main__":
    unittest.main()
