from __future__ import annotations

import hashlib
import importlib.util
import json
import sqlite3
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "wsl"))

CATALOG_SPEC = importlib.util.spec_from_file_location(
    "image_library_catalog_memory", ROOT / "wsl" / "catalog.py"
)
assert CATALOG_SPEC is not None and CATALOG_SPEC.loader is not None
catalog = importlib.util.module_from_spec(CATALOG_SPEC)
CATALOG_SPEC.loader.exec_module(catalog)
sys.modules["catalog"] = catalog

REVIEW_SPEC = importlib.util.spec_from_file_location(
    "image_library_review_memory", ROOT / "wsl" / "review_server.py"
)
assert REVIEW_SPEC is not None and REVIEW_SPEC.loader is not None
review_server = importlib.util.module_from_spec(REVIEW_SPEC)
REVIEW_SPEC.loader.exec_module(review_server)


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class MemoryNoteTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.source = self.root / "source"
        self.source.mkdir()
        self.database = self.root / "catalog.sqlite3"
        self.identity = "synthetic-memory-source"
        self.first_bytes = b"memory-first"
        self.second_bytes = b"memory-second"
        (self.source / "first.jpg").write_bytes(self.first_bytes)
        (self.source / "second.jpg").write_bytes(self.second_bytes)
        catalog.command_scan(SimpleNamespace(
            database=str(self.database), source=str(self.source), source_identity=self.identity,
        ))
        for name in ("first.jpg", "second.jpg"):
            self._classify(name)
        self.first_sha = digest(self.first_bytes)
        self.second_sha = digest(self.second_bytes)
        self.store = review_server.ReviewStore(
            str(self.database), self.identity, str(ROOT / "config" / "taxonomy.json"),
        )

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def _classify(self, relative_path: str) -> None:
        payload = (self.source / relative_path).read_bytes()
        manifest = self.root / "classification.json"
        manifest.write_text(json.dumps({
            "schemaVersion": catalog.CLASSIFICATION_SCHEMA_VERSION,
            "model": "synthetic-model", "ollamaVersion": "test",
            "files": [{
                "path": relative_path, "sha256": digest(payload), "status": "classified",
                "preprocessingVersion": catalog.required_preprocessing_version(
                    Path(relative_path).suffix
                ),
                "contentType": "photo", "captureType": "camera", "visualMedium": "photograph",
                "purposeTags": ["ordinary"], "subjectTags": ["object"], "sceneTags": ["outdoor"],
                "documentTags": ["none"], "uiTags": ["none"], "privacySignals": ["none"],
                "qualityTags": ["clear"], "artworkTags": ["none"], "sensitivity": "normal",
                "metadataStatus": "weak", "contentConfidence": 0.9, "sensitivityConfidence": 0.9,
                "realPerson": "none", "memeConfidence": 0.9, "faceAnalysisCandidate": False,
                "reviewRequired": False, "summary": "synthetic", "signals": [],
            }],
        }), encoding="utf-8")
        catalog.command_import(SimpleNamespace(
            database=str(self.database), source_identity=self.identity,
            manifest=str(manifest), last_only=False,
        ))

    def test_fresh_catalog_has_memory_table_at_current_version(self) -> None:
        connection = sqlite3.connect(self.database)
        try:
            version = int(connection.execute("PRAGMA user_version").fetchone()[0])
            tables = {
                row[0] for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'"
                )
            }
        finally:
            connection.close()
        self.assertEqual(version, catalog.SCHEMA_VERSION)
        self.assertIn("memory_notes", tables)

    def test_migration_from_v18_adds_memory_table(self) -> None:
        legacy = self.root / "legacy.sqlite3"
        connection = sqlite3.connect(legacy)
        connection.execute("PRAGMA user_version = 18")
        connection.execute(
            "CREATE TABLE sources (id INTEGER PRIMARY KEY, identity TEXT UNIQUE, linux_root TEXT)"
        )
        connection.commit()
        catalog.migrate_schema_v18_to_v19(connection)
        self.assertEqual(
            int(connection.execute("PRAGMA user_version").fetchone()[0]), 19,
        )
        tables = {
            row[0] for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        connection.close()
        self.assertIn("memory_notes", tables)

    def test_save_edit_clear_roundtrip(self) -> None:
        self.assertIsNone(self.store.get_memory_note(self.first_sha))
        saved = self.store.save_memory_note(self.first_sha, "  外婆家的夏天  ", 0)
        self.assertEqual(saved["note"], "外婆家的夏天")
        self.assertEqual(saved["revision"], 1)
        fetched = self.store.get_memory_note(self.first_sha)
        self.assertEqual(fetched["note"], "外婆家的夏天")
        edited = self.store.save_memory_note(self.first_sha, "外婆家的秋天", saved["revision"])
        self.assertEqual(edited["revision"], 2)
        cleared = self.store.clear_memory_note(self.first_sha, edited["revision"])
        self.assertTrue(cleared["cleared"])
        tombstone = self.store.get_memory_note(self.first_sha)
        self.assertEqual(tombstone["note"], "")
        self.assertEqual(tombstone["revision"], 3)
        # Re-saving from the tombstone revision keeps advancing monotonically.
        rebuilt = self.store.save_memory_note(self.first_sha, "重建", cleared["revision"])
        self.assertEqual(rebuilt["revision"], 4)

    def test_note_does_not_change_classification_or_review(self) -> None:
        connection = sqlite3.connect(self.database)
        try:
            before = connection.execute(
                "SELECT classification_status, sensitivity FROM assets WHERE sha256 = ?",
                (self.first_sha,),
            ).fetchone()
        finally:
            connection.close()
        self.store.save_memory_note(self.first_sha, "只是一句记忆", 0)
        connection = sqlite3.connect(self.database)
        try:
            after = connection.execute(
                "SELECT classification_status, sensitivity FROM assets WHERE sha256 = ?",
                (self.first_sha,),
            ).fetchone()
            review_count = connection.execute(
                "SELECT COUNT(*) FROM review_state WHERE sha256 = ?", (self.first_sha,),
            ).fetchone()[0]
        finally:
            connection.close()
        self.assertEqual(before, after)
        self.assertEqual(review_count, 0)

    def test_optimistic_conflict_and_length_limits(self) -> None:
        self.store.save_memory_note(self.first_sha, "第一次", 0)
        with self.assertRaises(ValueError):
            self.store.save_memory_note(self.first_sha, "并发写入", 0)
        with self.assertRaises(ValueError):
            self.store.save_memory_note(self.second_sha, "x" * 1001, 0)
        with self.assertRaises(ValueError):
            self.store.save_memory_note(self.second_sha, "   ", 0)

    def test_keyboard_text_and_long_note_stored_as_plain_text(self) -> None:
        note = "包含 <script>alert(1)</script> 与 & 的备注"
        self.store.save_memory_note(self.first_sha, note, 0)
        self.assertEqual(self.store.get_memory_note(self.first_sha)["note"], note)

    def test_gallery_has_note_filter_and_search(self) -> None:
        empty = self.store.list_gallery(
            "all", "", "", "", "recent", 60, 0, classification="all",
        )
        self.assertEqual(len(empty["items"]), 2)
        self.store.save_memory_note(self.first_sha, "夜市和糖葫芦", 0)
        filtered = self.store.list_gallery(
            "all", "", "", "", "recent", 60, 0, classification="all", has_note=True,
        )
        self.assertEqual([item["sha256"] for item in filtered["items"]], [self.first_sha])
        searched = self.store.list_gallery(
            "all", "", "", "糖葫芦", "recent", 60, 0, classification="all",
        )
        self.assertEqual([item["sha256"] for item in searched["items"]], [self.first_sha])

    def test_cross_library_isolation(self) -> None:
        self.store.save_memory_note(self.first_sha, "本库备注", 0)
        other = self.root / "other-source"
        other.mkdir()
        other_db = self.root / "other.sqlite3"
        (other / "first.jpg").write_bytes(self.first_bytes)
        catalog.command_scan(SimpleNamespace(
            database=str(other_db), source=str(other), source_identity="other-source",
        ))
        other_store = review_server.ReviewStore(
            str(other_db), "other-source", str(ROOT / "config" / "taxonomy.json"),
        )
        self.assertIsNone(other_store.get_memory_note(self.first_sha))

    def test_save_rejects_sha_not_in_current_source(self) -> None:
        unknown = "9" * 64
        with self.assertRaises(ValueError):
            self.store.save_memory_note(unknown, "孤立备注", 0)
        self.assertIsNone(self.store.get_memory_note(unknown))

    def test_same_revision_concurrent_save_only_one_wins(self) -> None:
        barrier = threading.Barrier(2)
        results: list[object] = []

        def attempt(text: str) -> None:
            try:
                barrier.wait(timeout=5)
                results.append(self.store.save_memory_note(self.first_sha, text, 0))
            except Exception as error:  # noqa: BLE001 - record conflict for assertion
                results.append(error)

        threads = [
            threading.Thread(target=attempt, args=(text,))
            for text in ("并发甲", "并发乙")
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=10)
        successes = [item for item in results if isinstance(item, dict)]
        failures = [item for item in results if isinstance(item, ValueError)]
        self.assertEqual(len(successes), 1)
        self.assertEqual(len(failures), 1)
        final = self.store.get_memory_note(self.first_sha)
        self.assertEqual(final["revision"], 1)
        self.assertIn(final["note"], {"并发甲", "并发乙"})

    def test_clear_with_stale_revision_keeps_newer_note(self) -> None:
        saved = self.store.save_memory_note(self.first_sha, "第一版", 0)
        edited = self.store.save_memory_note(self.first_sha, "第二版", saved["revision"])
        self.assertEqual(edited["revision"], 2)
        # A clear holding the old revision must not delete the newer content.
        with self.assertRaises(ValueError):
            self.store.clear_memory_note(self.first_sha, saved["revision"])
        self.assertEqual(self.store.get_memory_note(self.first_sha)["note"], "第二版")
        # Clearing with the current revision writes a tombstone that keeps the
        # revision monotonic.
        cleared = self.store.clear_memory_note(self.first_sha, edited["revision"])
        self.assertTrue(cleared["cleared"])
        self.assertEqual(cleared["revision"], 3)
        tombstone = self.store.get_memory_note(self.first_sha)
        self.assertEqual(tombstone["note"], "")
        self.assertEqual(tombstone["revision"], 3)
        # Re-clearing needs the current (tombstone) revision, not a missing one.
        with self.assertRaises(ValueError):
            self.store.clear_memory_note(self.first_sha)
        again = self.store.clear_memory_note(self.first_sha, cleared["revision"])
        self.assertTrue(again["cleared"])

    def test_clear_rebuild_does_not_reuse_revision(self) -> None:
        """version1 -> clear -> rebuild -> a stale version-1 save must fail."""
        self.store.save_memory_note(self.first_sha, "原始", 0)
        self.store.clear_memory_note(self.first_sha, 1)
        rebuilt = self.store.save_memory_note(self.first_sha, "重建", 2)
        self.assertEqual(rebuilt["revision"], 3)
        with self.assertRaises(ValueError):
            self.store.save_memory_note(self.first_sha, "过期编辑", 1)
        self.assertEqual(self.store.get_memory_note(self.first_sha)["note"], "重建")


if __name__ == "__main__":
    unittest.main()
