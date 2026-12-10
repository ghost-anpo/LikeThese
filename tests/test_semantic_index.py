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

MODEL = semantic_index.DEFAULT_MODEL_ID


class VectorTests(unittest.TestCase):
    def test_matrix_cache_reuses_blobs_and_invalidates_on_insert(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "vectors.sqlite3"
            with closing(sqlite3.connect(database)) as writer:
                catalog.initialize_schema(writer)
                entries = [
                    ("a", semantic_index.pack_vector_f16([3, 4]), 2),
                    ("b", semantic_index.pack_vector_f16([0, 2]), 2),
                ]

                def insert(rows):
                    with writer:
                        writer.executemany(
                            """INSERT INTO asset_embeddings
                               (source_id, model_id, sha256, vector_f16, dim, indexed_at)
                               VALUES (1, ?, ?, ?, ?, '2026-12-07')""",
                            [(MODEL, *row) for row in rows],
                        )

                statements = []
                query = [1, 0]

                def rank():
                    with closing(sqlite3.connect(database)) as reader:
                        reader.set_trace_callback(statements.append)
                        return semantic_index.rank_cached_embeddings(reader, 1, MODEL, query)

                insert(entries)
                expected = semantic_index.cosine_top_k(query, entries, min_score=-1.0)
                self.assertEqual(rank(), expected)
                self.assertEqual(rank(), expected)
                self.assertEqual(sum("vector_f16" in sql for sql in statements), 1)

                new_row = ("c", semantic_index.pack_vector_f16([2, 0]), 2)
                insert([new_row])
                self.assertEqual(
                    rank(), semantic_index.cosine_top_k(query, [*entries, new_row], min_score=-1.0),
                )
                self.assertEqual(sum("vector_f16" in sql for sql in statements), 2)

    def test_normalize_and_float16_round_trip(self):
        vector = semantic_index.normalize_vector([3, -4, 0])
        self.assertAlmostEqual(math.hypot(*vector), 1)
        blob = semantic_index.pack_vector_f16(vector)
        self.assertEqual(len(blob), 6)
        for actual, expected in zip(semantic_index.unpack_vector_f16(blob, 3), vector):
            self.assertAlmostEqual(actual, expected, places=3)
        self.assertEqual(semantic_index.pack_vector_f16([1]), b"\x00\x3c")
        self.assertEqual(semantic_index.normalize_vector([0, 0]), [0.0, 0.0])
        with self.assertRaises(ValueError):
            semantic_index.unpack_vector_f16(blob, 2)

    def test_cosine_ranking_threshold_and_limit_on_both_paths(self):
        entries = [
            (sha, semantic_index.pack_vector_f16(vector), len(vector))
            for sha, vector in [
                ("negative", [-2, 0]), ("partial", [3, 4]), ("orthogonal", [0, 1]),
                ("best", [2, 0]), ("wrong-dimension", [1, 0, 0]),
            ]
        ]
        entries.append(("wrong-size", b"", 2))

        def check():
            scores = semantic_index.cosine_top_k([10, 0], entries, min_score=-1)
            self.assertEqual([sha for sha, _ in scores], ["best", "partial", "orthogonal", "negative"])
            for (_, score), expected in zip(scores, [1, 0.6, 0, -1]):
                self.assertAlmostEqual(score, expected, places=6)
            self.assertEqual(semantic_index.cosine_top_k([10, 0], entries, limit=1), [("best", 1)])
            self.assertEqual(semantic_index.cosine_top_k([10, 0], entries, min_score=0.7), [("best", 1)])

        check()
        with patch.dict(sys.modules, {"numpy": None}):
            check()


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

    def test_select_and_upsert_are_incremental_per_source_and_model(self):
        first = self.photos["a.jpg"]
        second = self.photos["b.png"]
        archived = self.photos["archived.HEIC"]
        with closing(sqlite3.connect(self.database)) as connection, connection:
            entries = semantic_index.select_unindexed_assets(connection, self.source_id, MODEL)
            by_sha = {row["sha256"]: row for row in entries}
            self.assertCountEqual([row["sha256"] for row in entries], [first, second, archived])
            self.assertEqual(by_sha[first]["relative_path"], "a.jpg")
            self.assertEqual(by_sha[archived]["archive_name"], "batch")
            self.assertEqual(len(semantic_index.select_unindexed_assets(connection, self.source_id, MODEL, 1)), 1)
            semantic_index.upsert_embeddings(connection, self.source_id, "other-model", [(second, [1, 0])], "now")
            semantic_index.upsert_embeddings(connection, self.source_id + 1, MODEL, [(archived, [1, 0])], "now")
            self.assertEqual(semantic_index.upsert_embeddings(
                connection, self.source_id, MODEL, [(first, [3, 4])], "yesterday",
            ), 1)
            semantic_index.upsert_embeddings(connection, self.source_id, MODEL, [(first, [0, 4])], "now")
            entries = semantic_index.select_unindexed_assets(connection, self.source_id, MODEL)
            self.assertCountEqual([row["sha256"] for row in entries], [second, archived])
            entries = semantic_index.search_entries(connection, self.source_id, MODEL)
            self.assertEqual(entries, [(first, semantic_index.pack_vector_f16([0, 1]), 2)])
            self.assertEqual(semantic_index.indexed_count(connection, self.source_id, MODEL), 1)

    def test_cli_indexes_in_batches_and_resumes(self):
        for index in range(100):
            (self.source / f"extra-{index}.jpg").write_bytes(f"photo-{index}".encode())
        self.scan()
        (self.source / "a.jpg").write_bytes(b"changed after the last scan")
        arguments = SimpleNamespace(
            database=str(self.database), source_identity=self.identity, model_id=MODEL,
            source_root=str(self.source), limit=0, batch_size=32,
        )
        output = io.StringIO()
        with patch.object(semantic_index, "Siglip2Encoder") as encoder, redirect_stdout(output):
            encoder.return_value.encode_images.side_effect = lambda paths, _: {p: [1, 2] for p in paths}
            semantic_index._index(arguments)
            semantic_index._index(arguments)
            encoder.assert_called_once_with(MODEL)
            batch_sizes = [len(call.args[0]) for call in encoder.return_value.encode_images.call_args_list]
            self.assertEqual(batch_sizes, [32, 32, 32, 7])
            indexed_paths = {
                path.name for call in encoder.return_value.encode_images.call_args_list for path in call.args[0]
            }
            self.assertIn("duplicate.jpg", indexed_paths)
            self.assertNotIn("a.jpg", indexed_paths)
        self.assertEqual([json.loads(line) for line in output.getvalue().splitlines()], [
            {"status": "progress", "indexed": 100, "skipped": 0, "total": 103},
            {"status": "complete", "indexed": 103, "skipped": 0, "total": 103},
            {"status": "complete", "indexed": 0, "skipped": 0, "total": 0},
        ])


class SemanticApiTests(CatalogFixture):
    def setUp(self):
        super().setUp()
        self.token = "semantic-test-token-0123456789abcdef"
        self.application = review_server.ReviewApplication({
            "host": "127.0.0.1", "port": 0, "token": self.token,
            "assetsRoot": str(self.root), "previewRoot": str(self.root / "preview"),
            "database": str(self.database), "sourceIdentity": self.identity,
            "taxonomyPath": str(ROOT / "config" / "taxonomy.json"),
            "windowsEntry": str(ROOT / "image-library.ps1"), "runtimeRoot": str(self.root / "runtime"),
        })
        thread = threading.Thread(target=self.application.run, daemon=True)
        thread.start()
        deadline = time.monotonic() + 5
        while self.application.server is None and time.monotonic() < deadline:
            time.sleep(0.01)
        server = self.application.server
        self.assertIsNotNone(server)
        self.addCleanup(thread.join, 5)
        self.addCleanup(server.shutdown)
        self.base = f"http://127.0.0.1:{server.server_port}"
        self.opener = build_opener(ProxyHandler({}))

    def get(self, path, *, authenticated=True, expected=200):
        headers = {"X-Review-Token": self.token} if authenticated else {}
        try:
            response = self.opener.open(Request(self.base + path, headers=headers), timeout=5)
        except HTTPError as error:
            response = error
        with response:
            payload = json.load(response)
            self.assertEqual(response.code, expected, payload)
            return payload

    def test_empty_index_and_authentication(self):
        self.get("/api/semantic-status", authenticated=False, expected=403)
        self.get("/api/semantic-search?q=trees", authenticated=False, expected=403)
        self.get("/api/semantic-search?q=%20", expected=400)
        self.get("/api/semantic-search?q=trees&minScore=nan", expected=400)
        with patch.object(self.application, "_semantic_venv_available", return_value=True):
            self.assertEqual(self.get("/api/semantic-status"), {
                "ready": False, "indexedCount": 0, "totalAssets": 3, "modelId": MODEL, "venvAvailable": True,
            })
        with patch.object(self.application, "encode_semantic_query") as encode:
            self.assertEqual(self.get("/api/semantic-search?q=trees"), {
                "ready": False, "indexedCount": 0, "query": "trees", "modelId": MODEL, "items": [],
            })
            encode.assert_not_called()

    def test_ranked_gallery_cards_include_archives_and_skip_stale_content(self):
        first, second, archived, stale = (
            self.photos[name] for name in ("a.jpg", "b.png", "archived.HEIC", "missing.jpg")
        )
        with closing(sqlite3.connect(self.database)) as connection, connection:
            semantic_index.upsert_embeddings(connection, self.source_id, MODEL, [
                (first, [3, 4]), (second, [1, 0]), (archived, [4, 3]), (stale, [1, 0]),
            ], "now")
            # A source scan can replace the asset row after its archived path is reused.
            connection.execute("DELETE FROM assets WHERE sha256 = ?", (archived,))
        gallery = self.get("/api/gallery?classification=all")
        cards = {item["sha256"]: item for item in gallery["items"]}
        with patch.object(self.application, "_semantic_venv_available", return_value=True):
            self.assertEqual(self.get("/api/semantic-status"), {
                "ready": True, "indexedCount": 4, "totalAssets": 3, "modelId": MODEL, "venvAvailable": True,
            })
        with patch.object(self.application, "encode_semantic_query", return_value=[1, 0]) as encode:
            result = self.get("/api/semantic-search?q=trees&limit=500")
            encode.assert_called_once_with("trees", MODEL)
            self.assertTrue(result["ready"])
            top, archive, last = result["items"]
            self.assertEqual(top, dict(cards[second], semanticScore=1.0))
            self.assertEqual(set(archive), set(top))
            self.assertEqual(archive["sha256"], archived)
            self.assertEqual(archive["paths"], ["archived.HEIC"])
            self.assertEqual(archive["semanticScore"], 0.7999)
            self.assertEqual(last, dict(cards[first], semanticScore=0.6002))
            self.assertEqual(self.get("/api/semantic-search?q=trees&limit=0")["items"], [top])
            self.assertEqual(self.get("/api/semantic-search?q=trees&minScore=0.9")["items"], [top])
        with patch.object(self.application, "encode_semantic_query", side_effect=RuntimeError("encoder offline")):
            result = self.get("/api/semantic-search?q=trees")
            self.assertEqual((result["ready"], result["indexedCount"], result["error"], result["items"]),
                             (False, 4, "encoder offline", []))


if __name__ == "__main__":
    unittest.main()
