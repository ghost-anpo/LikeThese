from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest import mock


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "wsl"))
SPEC = importlib.util.spec_from_file_location("image_library_catalog", ROOT / "wsl" / "catalog.py")
assert SPEC is not None and SPEC.loader is not None
catalog = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(catalog)
sys.modules["catalog"] = catalog
REVIEW_SPEC = importlib.util.spec_from_file_location(
    "image_library_review", ROOT / "wsl" / "review_server.py"
)
assert REVIEW_SPEC is not None and REVIEW_SPEC.loader is not None
review_server = importlib.util.module_from_spec(REVIEW_SPEC)
REVIEW_SPEC.loader.exec_module(review_server)
PERCEPTUAL_SPEC = importlib.util.spec_from_file_location(
    "image_library_perceptual", ROOT / "wsl" / "perceptual_hash.py"
)
assert PERCEPTUAL_SPEC is not None and PERCEPTUAL_SPEC.loader is not None
perceptual_hash = importlib.util.module_from_spec(PERCEPTUAL_SPEC)
PERCEPTUAL_SPEC.loader.exec_module(perceptual_hash)
def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class CatalogContentReuseTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.source = self.root / "source"
        self.source.mkdir()
        self.database = self.root / "catalog.sqlite3"
        self.identity = "synthetic-test-source"

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def scan(self) -> dict:
        return catalog.command_scan(
            SimpleNamespace(
                database=str(self.database),
                source=str(self.source),
                source_identity=self.identity,
            )
        )

    def test_empty_mount_keeps_previous_scan(self):
        (self.source / "photo.jpg").write_bytes(b"photo")
        self.scan()
        self.source.rename(self.root / "offline")
        self.source.mkdir()
        with self.assertRaises(ValueError):
            self.scan()
        with closing(sqlite3.connect(self.database)) as db:
            self.assertEqual(db.execute("SELECT state, sha256 FROM assets").fetchall(),
                             [("active", digest(b"photo"))])

    def test_interrupted_first_scan_preserves_published_paths_on_retry(self):
        paths = [self.source / f"{index}.jpg" for index in range(40)]
        for path in paths:
            path.write_bytes(path.name.encode())
        with closing(catalog.connect_database(str(self.database))[0]) as db:
            catalog.ensure_source(db, self.identity, self.source)
            db.commit()

        def interrupted(directory):
            yield from paths[:30]
            with closing(sqlite3.connect(self.database)) as reader:
                published.update(reader.execute("SELECT relative_path, id FROM assets"))
                self.assertTrue(published)
                self.assertIsNone(reader.execute("SELECT last_scan_at FROM sources").fetchone()[0])
            raise OSError("interrupted")

        published = {}
        with mock.patch.dict(os.environ, IMAGE_LIBRARY_REVIEW_TARGET=str(self.source.resolve())):
            with mock.patch.object(catalog, "iter_source_files", interrupted), self.assertRaises(OSError):
                self.scan()
            result = self.scan()
        self.assertEqual(result["newCount"], len(paths) - len(published))
        self.assertEqual(result["missingCount"], 0)
        with closing(sqlite3.connect(self.database)) as db:
            active = dict(db.execute("SELECT relative_path, id FROM assets WHERE state='active'"))
            self.assertEqual(set(active), {path.name for path in paths})
            self.assertLessEqual(published.items(), active.items())
            self.assertEqual(db.execute("SELECT status FROM scan_runs ORDER BY id").fetchall(),
                             [("error",), ("complete",)])

    def pending(self, extension: list[str] | None = None) -> dict:
        return catalog.command_pending(
            SimpleNamespace(
                database=str(self.database),
                source_identity=self.identity,
                input_path=None,
                limit=0,
                force=False,
                retry_errors=False,
                random=False,
                extension=extension,
            )
        )

    def import_classification(self, relative_path: str, sha256: str) -> dict:
        manifest = self.root / "manifest.json"
        manifest.write_text(
            json.dumps(
                {
                    "schemaVersion": catalog.CLASSIFICATION_SCHEMA_VERSION,
                    "model": "synthetic-model",
                    "ollamaVersion": "test",
                    "files": [
                        {
                            "path": relative_path,
                            "sha256": sha256,
                            "status": "classified",
                            "preprocessingVersion": catalog.required_preprocessing_version(
                                Path(relative_path).suffix
                            ),
                            "contentType": "photo",
                            "captureType": "camera",
                            "visualMedium": "photograph",
                            "purposeTags": ["ordinary"],
                            "subjectTags": ["object"],
                            "sceneTags": ["outdoor"],
                            "documentTags": ["none"],
                            "uiTags": ["none"],
                            "privacySignals": ["none"],
                            "qualityTags": ["clear"],
                            "artworkTags": ["none"],
                            "sensitivity": "normal",
                            "metadataStatus": "weak",
                            "contentConfidence": 0.9,
                            "sensitivityConfidence": 0.9,
                            "realPerson": "none",
                            "memeConfidence": 0.9,
                            "faceAnalysisCandidate": False,
                            "reviewRequired": False,
                            "summary": "synthetic",
                            "signals": [],
                        }
                    ],
                }
            ),
            encoding="utf-8",
        )
        return catalog.command_import(
            SimpleNamespace(
                database=str(self.database),
                source_identity=self.identity,
                manifest=str(manifest),
                last_only=False,
            )
        )

    def test_v1_keeps_albums_and_distinct_analysis_kinds_across_batch_merge(self):
        from worker_handoff import ResultBatches, merge_batch

        self.scan()
        with closing(sqlite3.connect(self.database)) as db, db:
            source = catalog.get_source_id(db, self.identity)
            db.execute("""INSERT INTO smart_collections(id,source_id,name,query_text,min_score,created_at,updated_at)
                          VALUES(7, ?, 'games', 'score', .4, 'a', 'b')""", (source,))
            db.execute("UPDATE sqlite_sequence SET seq=10 WHERE name='smart_collections'")
            insert = """INSERT INTO specialized_analysis
                (source_id, sha256, model_id, model_revision, preprocessing_version, provider, status,
                 analyzed_at, analysis_kind, result_json)
                VALUES (?, 'pic', 'shared', 'v1', 1, 'cpu', 'succeeded', 'now', ?, ?)"""
            db.execute(insert, (source, "wd_tagger", "1"))

        db, _ = catalog.connect_database(str(self.database))
        with closing(db):
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], catalog.SCHEMA_VERSION)
            self.assertEqual(db.execute("SELECT id, sub_scope, name, query_text, min_score FROM smart_collections")
                             .fetchone()[:], (7, "", "games", "score", .4))
            with db:
                copy = db.execute("""INSERT INTO smart_collections
                    (source_id,sub_scope,name,query_text,created_at,updated_at)
                    VALUES(?, 'phone', 'games', 'score', 'a', 'b')""", (source,))
                self.assertEqual(copy.lastrowid, 11)
            self.assertEqual(db.execute("SELECT result_json FROM specialized_analysis").fetchone()[0], "1")
            before = db.execute("SELECT privacy FROM pattern_source_versions WHERE source_id=?", (source,)).fetchone()[0]
            with ResultBatches(db, self.root, ("specialized_analysis",)) as batch:
                batch.db.executemany(insert, [(source, "wd_tagger", "2"), (source, "other", "3")])
            merge_batch(self.database, next(self.root.glob("*.done")))
            self.assertEqual([tuple(row) for row in db.execute(
                "SELECT analysis_kind, result_json FROM specialized_analysis ORDER BY analysis_kind"
            )], [("other", "3"), ("wd_tagger", "2")])
            self.assertGreater(db.execute("SELECT privacy FROM pattern_source_versions WHERE source_id=?",
                                          (source,)).fetchone()[0], before)

    def test_unsupported_catalog_stays_untouched(self):
        for app, version in ((0, 0), (0, 1), (0, 31), (catalog.APPLICATION_ID, 2)):
            path = self.root / f"other-{version}.sqlite3"
            with closing(sqlite3.connect(path)) as db, db:
                db.execute("CREATE TABLE original(data TEXT)")
                db.execute("INSERT INTO original VALUES ('keep')")
                db.execute(f"PRAGMA application_id={app}")
                db.execute(f"PRAGMA user_version={version}")
            original = path.read_bytes()
            with self.assertRaises(ValueError):
                catalog.connect_database(str(path))
            self.assertEqual(path.read_bytes(), original)

    def privacy_fixture(self):
        payload = b"privacy-boundary-photo"
        (self.source / "private.jpg").write_bytes(payload)
        self.scan()
        self.import_classification("private.jpg", digest(payload))
        return review_server.ReviewStore(
            str(self.database), self.identity, str(ROOT / "config" / "taxonomy.json")
        ), digest(payload)

    def test_privacy_clear_undo_and_stale_cursor(self) -> None:
        store, sha256 = self.privacy_fixture()
        marked = store.save_privacy_decisions([sha256], "private_self")
        cleared = store.save_privacy_decisions([sha256], "clear")
        self.assertEqual(store.get_gallery_item(sha256)["manualPrivacy"], "")
        def undo(result):
            return store.undo_last([
                {"sha256": sha256, "historyId": result["historyIds"][sha256]}
            ], "privacy")["reverted"]
        self.assertEqual(undo(marked), 0)
        self.assertEqual(undo(cleared), 1)
        self.assertEqual(store.get_gallery_item(sha256)["manualPrivacy"], "private_self")
        self.assertEqual(undo(cleared), 0)

    def test_privacy_history_reads_state_after_writer_lock(self) -> None:
        store, sha256 = self.privacy_fixture()
        other_store = review_server.ReviewStore(
            str(self.database), self.identity, str(ROOT / "config" / "taxonomy.json")
        )
        connection = store.connect()
        class CompetingWriter:
            def execute(self, sql, *args):
                if sql == "BEGIN IMMEDIATE":
                    # Another request commits just before this request acquires its lock.
                    other_store.save_privacy_decisions([sha256], "private_self")
                return connection.execute(sql, *args)
            def __getattr__(self, name):
                return getattr(connection, name)
        with mock.patch.object(store, "connect", return_value=CompetingWriter()):
            cleared = store.save_privacy_decisions([sha256], "clear")
        store.undo_last([
            {"sha256": sha256, "historyId": cleared["historyIds"][sha256]}
        ], "privacy")
        self.assertEqual(store.get_gallery_item(sha256)["manualPrivacy"], "private_self")

    def test_manual_privacy_tag_filters_and_projection(self) -> None:
        payload = b"privacy-photo"
        (self.source / "private.jpg").write_bytes(payload)
        self.scan()
        self.import_classification("private.jpg", digest(payload))
        store = review_server.ReviewStore(
            str(self.database), self.identity, str(ROOT / "config" / "taxonomy.json")
        )
        sha256 = digest(payload)

        result = store.save_privacy_decisions([sha256], "private_self")
        self.assertEqual(result["updated"], 1)
        item = store.get_gallery_item(sha256)
        self.assertEqual(item["manualPrivacy"], "private_self")
        self.assertEqual(item["projection"]["projectedSensitivity"], "personal_private")
        self.assertEqual(item["projection"]["sources"]["manualPrivacy"], "private_self")
        self.assertEqual(
            store.list_gallery(
                "classified", "", "", "", "path-asc", 20, 0, manual_privacy="private_self"
            )["total"],
            1,
        )
        self.assertEqual(
            store.list_gallery(
                "classified", "", "", "", "path-asc", 20, 0, manual_privacy="unset"
            )["total"],
            0,
        )

        undone = store.undo_last(
            [{"sha256": sha256, "historyId": result["historyIds"][sha256]}], "privacy"
        )
        self.assertEqual(undone["reverted"], 1)
        self.assertEqual(store.get_gallery_item(sha256)["manualPrivacy"], "")
        self.assertEqual(
            store.list_gallery(
                "classified", "", "", "", "path-asc", 20, 0, manual_privacy="unset"
            )["total"],
            1,
        )
        with self.assertRaises(ValueError):
            store.save_privacy_decisions([sha256], "unknown-action")
        with self.assertRaises(ValueError):
            store.list_gallery(
                "classified", "", "", "", "path-asc", 20, 0, manual_privacy="not-a-tag"
            )

    def test_hide_unanalyzed_filter_matches_total_and_intersects_with_filters(self) -> None:
        (self.source / "classified.jpg").write_bytes(b"hide-classified")
        (self.source / "bare.jpg").write_bytes(b"hide-bare")
        (self.source / "ocr.jpg").write_bytes(b"hide-ocr-empty")
        (self.source / "failed.jpg").write_bytes(b"hide-failed")
        (self.source / "clip.MOV").write_bytes(b"hide-video")
        self.scan()
        self.import_classification("classified.jpg", digest(b"hide-classified"))
        connection = sqlite3.connect(self.database)
        try:
            source_id = connection.execute(
                "SELECT id FROM sources WHERE identity = ?", (self.identity,)
            ).fetchone()[0]
            connection.execute(
                """INSERT INTO specialized_analysis(
                    source_id, sha256, model_id, model_revision, preprocessing_version,
                    provider, status, analyzed_at, analysis_kind, result_schema_version,
                    result_json, artifact_versions_json
                ) VALUES (?, ?, 'image-library/pp-ocrv6-medium-text-safety', 'pipeline-hide', 1,
                    'CUDAExecutionProvider', 'succeeded', '2026-08-06T00:00:00Z',
                    'text_safety_ocr', 1, ?, '{}')""",
                (source_id, digest(b"hide-ocr-empty"), json.dumps({
                    "privacyTags": [], "adultTags": [], "contentTags": [],
                    "recognizedTextPersisted": False,
                })),
            )
            connection.execute(
                """INSERT INTO specialized_analysis(
                    source_id, sha256, model_id, model_revision, preprocessing_version,
                    provider, status, analyzed_at, analysis_kind, result_schema_version,
                    result_json, artifact_versions_json
                ) VALUES (?, ?, 'image-library/pp-ocrv6-medium-text-safety', 'pipeline-hide', 1,
                    'CUDAExecutionProvider', 'error', '2026-08-06T00:00:01Z',
                    'text_safety_ocr', 1, NULL, '{}')""",
                (source_id, digest(b"hide-failed")),
            )
            connection.commit()
        finally:
            connection.close()
        store = review_server.ReviewStore(
            str(self.database), self.identity, str(ROOT / "config" / "taxonomy.json")
        )
        self.assertEqual(store.list_gallery("all", "", "", "", "recent", 20, 0)["total"], 5)
        kept = {
            item["paths"][0] for item in store.list_gallery(
                "all", "", "", "", "recent", 20, 0, hide_unanalyzed=True
            )["items"]
        }
        # Base classification, a successful empty OCR pass and unsupported video stay;
        # a bare pending file and a failed-only file are hidden.
        self.assertEqual(kept, {"classified.jpg", "ocr.jpg", "clip.MOV"})
        first = store.list_gallery("all", "", "", "", "path-asc", 2, 0, hide_unanalyzed=True)
        second = store.list_gallery("all", "", "", "", "path-asc", 2, 2, hide_unanalyzed=True)
        self.assertEqual(first["total"], 3)
        self.assertEqual(second["total"], 3)
        self.assertEqual(len(first["items"]) + len(second["items"]), 3)
        pending = store.list_gallery("pending", "", "", "", "recent", 20, 0, hide_unanalyzed=True)
        self.assertEqual({item["paths"][0] for item in pending["items"]}, {"ocr.jpg"})
        self.assertEqual(pending["total"], 1)
        selection = store.list_gallery(
            "all", "", "", "", "path-asc", 20, 0, sha_only=True, hide_unanalyzed=True
        )
        self.assertEqual(len(selection["sha256s"]), 3)


class CatalogOrganizationProjectionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.source = self.root / "source"
        self.source.mkdir()
        self.database = self.root / "catalog.sqlite3"
        self.identity = "synthetic-organization-source"
        self.taxonomy = str(ROOT / "config" / "taxonomy.json")

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def scan(self) -> dict:
        return catalog.command_scan(SimpleNamespace(
            database=str(self.database), source=str(self.source), source_identity=self.identity,
        ))

    def classify(self, relative_path: str, content_type: str, visual_medium: str = "photograph") -> str:
        payload = (self.source / relative_path).read_bytes()
        sha256 = digest(payload)
        manifest = self.root / "classification.json"
        manifest.write_text(json.dumps({
            "schemaVersion": catalog.CLASSIFICATION_SCHEMA_VERSION,
            "model": "synthetic-model",
            "ollamaVersion": "test",
            "files": [{
                "path": relative_path,
                "sha256": sha256,
                "status": "classified",
                "preprocessingVersion": catalog.required_preprocessing_version(
                    Path(relative_path).suffix
                ),
                "contentType": content_type,
                "captureType": "camera",
                "visualMedium": visual_medium,
                "purposeTags": ["ordinary"],
                "subjectTags": ["object"],
                "sceneTags": ["outdoor"],
                "documentTags": ["none"],
                "uiTags": ["none"],
                "privacySignals": ["none"],
                "qualityTags": ["clear"],
                "artworkTags": ["none"],
                "sensitivity": "normal",
                "metadataStatus": "weak",
                "contentConfidence": 0.9,
                "sensitivityConfidence": 0.9,
                "realPerson": "none",
                "memeConfidence": 0.9,
                "faceAnalysisCandidate": False,
                "reviewRequired": False,
                "summary": "synthetic",
                "signals": [],
            }],
        }), encoding="utf-8")
        catalog.command_import(SimpleNamespace(
            database=str(self.database), source_identity=self.identity,
            manifest=str(manifest), last_only=False,
        ))
        return sha256

    def source_id(self) -> int:
        connection, _ = catalog.connect_database(str(self.database))
        try:
            return catalog.get_source_id(connection, self.identity)
        finally:
            connection.close()

    def set_organization(
        self, sha256: str, category: str, status: str, basis: str = "manual",
    ) -> None:
        connection, _ = catalog.connect_database(str(self.database))
        try:
            connection.execute(
                """INSERT INTO organization_state(
                       source_id, sha256, category, status, basis, note, updated_at
                   ) SELECT id, ?, ?, ?, ?, NULL, ? FROM sources WHERE identity = ?
                   ON CONFLICT(source_id, sha256) DO UPDATE SET
                       category = excluded.category, status = excluded.status,
                       basis = excluded.basis, updated_at = excluded.updated_at""",
                (sha256, category, status, basis, catalog.utc_now(), self.identity),
            )
            connection.commit()
        finally:
            connection.close()

    def lookup(self, sha256: str) -> dict:
        connection, _ = catalog.connect_database(str(self.database))
        try:
            source_id = catalog.get_source_id(connection, self.identity)
            result = catalog.query_organization(
                connection, source_id, scope="all", sha256s=[sha256]
            )
        finally:
            connection.close()
        self.assertEqual(len(result["items"]), 1)
        return result["items"][0]

    def test_hide_unanalyzed_narrows_organization_listing_and_total(self) -> None:
        (self.source / "done.jpg").write_bytes(b"org-hide-done")
        (self.source / "bare.jpg").write_bytes(b"org-hide-bare")
        (self.source / "ocr.jpg").write_bytes(b"org-hide-ocr")
        (self.source / "clip.MOV").write_bytes(b"org-hide-video")
        self.scan()
        self.classify("done.jpg", "photo")
        connection = sqlite3.connect(self.database)
        try:
            source_id = connection.execute(
                "SELECT id FROM sources WHERE identity = ?", (self.identity,)
            ).fetchone()[0]
            connection.execute(
                """INSERT INTO specialized_analysis(
                    source_id, sha256, model_id, model_revision, preprocessing_version,
                    provider, status, analyzed_at, analysis_kind, result_schema_version,
                    result_json, artifact_versions_json
                ) VALUES (?, ?, 'image-library/pp-ocrv6-medium-text-safety', 'pipeline-hide', 1,
                    'CUDAExecutionProvider', 'succeeded', '2026-08-06T00:00:00Z',
                    'text_safety_ocr', 1, ?, '{}')""",
                (source_id, digest(b"org-hide-ocr"), json.dumps({
                    "privacyTags": [], "adultTags": [], "contentTags": [],
                    "recognizedTextPersisted": False,
                })),
            )
            connection.commit()
        finally:
            connection.close()
        connection, _ = catalog.connect_database(str(self.database))
        try:
            source_id = catalog.get_source_id(connection, self.identity)
            unfiltered = catalog.query_organization(connection, source_id, scope="all")
            self.assertEqual(unfiltered["total"], 4)
            filtered = catalog.query_organization(
                connection, source_id, scope="all", hide_unanalyzed=True
            )
            self.assertEqual(filtered["total"], 3)
            self.assertEqual(
                {item["paths"][0] for item in filtered["items"]},
                {"done.jpg", "ocr.jpg", "clip.MOV"},
            )
            page = catalog.query_organization(
                connection, source_id, scope="all", limit=2, offset=0, hide_unanalyzed=True
            )
            self.assertEqual(page["total"], 3)
            self.assertEqual(len(page["items"]), 2)
        finally:
            connection.close()

    def store(self) -> "review_server.ReviewStore":
        return review_server.ReviewStore(str(self.database), self.identity, self.taxonomy)


if __name__ == "__main__":
    unittest.main()
