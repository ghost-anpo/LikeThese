from __future__ import annotations

import hashlib
import importlib.util
import json
import sqlite3
import sys
import tempfile
import unittest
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
ARCHIVE_SPEC = importlib.util.spec_from_file_location(
    "image_library_archiver", ROOT / "wsl" / "archiver.py"
)
assert ARCHIVE_SPEC is not None and ARCHIVE_SPEC.loader is not None
archive_store = importlib.util.module_from_spec(ARCHIVE_SPEC)
ARCHIVE_SPEC.loader.exec_module(archive_store)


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

    def test_album_registry_is_reloaded_from_disk(self) -> None:
        registry = self.root / "albums.json"
        registry.write_text(json.dumps({
            "schemaVersion": 1,
            "sourceRoot": self.identity,
            "albums": [{"name": "测试集", "path": "test-dataset"}],
        }), encoding="utf-8")
        self.assertEqual(
            review_server.load_album_registry(registry, self.identity),
            [{"name": "测试集", "path": "test-dataset"}],
        )
        registry.write_text(json.dumps({
            "schemaVersion": 1,
            "sourceRoot": self.identity,
            "albums": [
                {"name": "测试集", "path": "test-dataset"},
                {"name": "测试集二", "path": "test-dataset-2"},
            ],
        }), encoding="utf-8")
        self.assertEqual(
            [item["name"] for item in review_server.load_album_registry(registry, self.identity)],
            ["测试集", "测试集二"],
        )
        windows_registry = self.root / "windows-albums.json"
        windows_registry.write_text(json.dumps({
            "schemaVersion": 1,
            "sourceRoot": r"E:\Documents\image-library-test-library",
            "albums": [{"name": "测试集二", "path": "test-dataset-2"}],
        }), encoding="utf-8")
        self.assertEqual(
            review_server.load_album_registry(
                windows_registry, "E:Documentsimage-library-test-library"
            )[0]["name"],
            "测试集二",
        )

    def scan(self) -> dict:
        return catalog.command_scan(
            SimpleNamespace(
                database=str(self.database),
                source=str(self.source),
                source_identity=self.identity,
            )
        )

    def test_bounded_scan_advances_without_marking_unvisited_paths_missing(self) -> None:
        old = self.source / "old.jpg"
        old.write_bytes(b"old")
        self.scan()
        old.unlink()
        (self.source / "a.jpg").write_bytes(b"a")
        (self.source / "b.jpg").write_bytes(b"b")
        args = SimpleNamespace(
            database=str(self.database), source=str(self.source), source_identity=self.identity, limit=1,
        )
        for _ in range(2):
            report = catalog.command_scan(args)
            self.assertEqual(report["newCount"], 1)
            self.assertEqual(report["missingCount"], 0)
        self.assertEqual(self.scan()["missingCount"], 1)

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

    def test_rename_reuses_classification_and_changed_bytes_requeue(self) -> None:
        original_bytes = b"synthetic-image-content"
        original = self.source / "original.jpg"
        original.write_bytes(original_bytes)
        self.scan()
        self.import_classification("original.jpg", digest(original_bytes))

        moved_directory = self.source / "album"
        moved_directory.mkdir()
        moved = moved_directory / "renamed.jpg"
        original.rename(moved)
        move_scan = self.scan()

        self.assertEqual(move_scan["reusedClassificationCount"], 1)
        self.assertEqual(self.pending()["pendingTotal"], 0)
        status = catalog.command_status(
            SimpleNamespace(database=str(self.database), source_identity=self.identity)
        )
        self.assertEqual(status["activeCount"], 1)
        self.assertEqual(status["classificationStates"], {"classified": 1})

        moved.write_bytes(b"genuinely-different-image-content")
        changed_scan = self.scan()
        self.assertEqual(changed_scan["changedCount"], 1)
        self.assertEqual(self.pending()["pendingTotal"], 1)

    def test_duplicate_paths_are_queued_once_and_filled_together(self) -> None:
        shared_bytes = b"identical-synthetic-image"
        (self.source / "first.jpg").write_bytes(shared_bytes)
        (self.source / "second.jpg").write_bytes(shared_bytes)
        scan = self.scan()

        self.assertEqual(scan["uniqueContentCount"], 1)
        self.assertEqual(scan["duplicatePathCount"], 1)
        pending = self.pending()
        self.assertEqual(pending["pendingTotal"], 1)
        self.assertEqual(pending["pendingPathTotal"], 2)
        self.assertEqual(pending["selectedCount"], 1)

        selected = pending["files"][0]
        imported = self.import_classification(selected["relative_path"], selected["sha256"])
        self.assertEqual(imported["importedCount"], 1)
        self.assertEqual(imported["reusedPathCount"], 1)
        self.assertEqual(self.pending()["pendingTotal"], 0)
        status = catalog.command_status(
            SimpleNamespace(database=str(self.database), source_identity=self.identity)
        )
        self.assertEqual(status["classificationStates"], {"classified": 2})

    def test_pending_queue_can_filter_file_extensions(self) -> None:
        (self.source / "photo.jpg").write_bytes(b"synthetic-jpeg")
        (self.source / "phone.heic").write_bytes(b"synthetic-heic")
        self.scan()

        pending = self.pending([".heic"])
        self.assertEqual(pending["selectedCount"], 1)
        self.assertEqual(pending["files"][0]["relative_path"], "phone.heic")

    def test_v3_migration_requeues_old_taxonomy_and_persists_new_facets(self) -> None:
        jpeg_bytes = b"synthetic-jpeg"
        heic_bytes = b"synthetic-heic"
        (self.source / "photo.jpg").write_bytes(jpeg_bytes)
        (self.source / "phone.heic").write_bytes(heic_bytes)
        self.scan()
        self.import_classification("photo.jpg", digest(jpeg_bytes))
        self.import_classification("phone.heic", digest(heic_bytes))

        connection = sqlite3.connect(self.database)
        try:
            connection.execute("UPDATE assets SET classification_schema_version = 2")
            for column in (
                "scene_tags_json",
                "document_tags_json",
                "ui_tags_json",
                "privacy_signals_json",
                "quality_tags_json",
                "artwork_tags_json",
            ):
                connection.execute(f"ALTER TABLE assets DROP COLUMN {column}")
            connection.execute("PRAGMA user_version = 3")
            connection.commit()
        finally:
            connection.close()

        migrated, _ = catalog.connect_database(str(self.database))
        try:
            rows = {
                row[0]: row[1]
                for row in migrated.execute(
                    "SELECT relative_path, classification_status FROM assets"
                )
            }
            columns = {
                row[1] for row in migrated.execute("PRAGMA table_info(assets)")
            }
        finally:
            migrated.close()

        self.assertEqual(rows, {"photo.jpg": "pending", "phone.heic": "pending"})
        self.assertIn("scene_tags_json", columns)
        self.assertIn("artwork_tags_json", columns)
        self.assertTrue(list(self.root.glob("catalog.schema-v3-backup-*.sqlite3")))

        self.import_classification("photo.jpg", digest(jpeg_bytes))
        self.import_classification("phone.heic", digest(heic_bytes))
        self.assertEqual(self.pending()["pendingTotal"], 0)

        current, _ = catalog.connect_database(str(self.database))
        try:
            row = current.execute(
                "SELECT classification_status, scene_tags_json, quality_tags_json "
                "FROM assets WHERE relative_path = 'phone.heic'"
            ).fetchone()
            self.assertEqual(tuple(row), ("classified", '["outdoor"]', '["clear"]'))
        finally:
            current.close()

    def test_old_heif_preprocessing_requeues_only_heif(self) -> None:
        jpeg_bytes = b"synthetic-jpeg"
        heic_bytes = b"synthetic-heic"
        (self.source / "photo.jpg").write_bytes(jpeg_bytes)
        (self.source / "phone.heic").write_bytes(heic_bytes)
        self.scan()
        self.import_classification("photo.jpg", digest(jpeg_bytes))
        self.import_classification("phone.heic", digest(heic_bytes))

        connection = sqlite3.connect(self.database)
        try:
            connection.execute(
                "UPDATE assets SET preprocessing_version = 1 WHERE relative_path = 'phone.heic'"
            )
            connection.commit()
        finally:
            connection.close()

        migrated, _ = catalog.connect_database(str(self.database))
        try:
            rows = {
                row[0]: (row[1], row[2])
                for row in migrated.execute(
                    "SELECT relative_path, classification_status, preprocessing_version FROM assets"
                )
            }
        finally:
            migrated.close()

        self.assertEqual(rows["photo.jpg"], ("classified", 1))
        self.assertEqual(rows["phone.heic"], ("pending", 1))

    def test_human_review_approval_correction_reopen_and_effective_export(self) -> None:
        image_bytes = b"synthetic-review-image"
        (self.source / "review.jpg").write_bytes(image_bytes)
        self.scan()
        self.import_classification("review.jpg", digest(image_bytes))
        connection = sqlite3.connect(self.database)
        try:
            connection.execute("UPDATE assets SET review_required = 1")
            connection.commit()
        finally:
            connection.close()

        store = review_server.ReviewStore(
            str(self.database), self.identity, str(ROOT / "config" / "taxonomy.json")
        )
        sha256 = digest(image_bytes)
        approved = store.save_decision(sha256, "approved", None, "looks right")
        self.assertEqual(approved["status"], "approved")
        self.assertEqual(store.stats(), {"open": 0, "deferred": 0, "approved": 1, "corrected": 0})

        store.reopen(sha256)
        self.assertEqual(store.stats()["open"], 1)
        standard = {
            "contentType": "screenshot",
            "captureType": "screenshot",
            "visualMedium": "text_graphic",
            "purposeTags": ["app_ui", "ordinary"],
            "subjectTags": ["text_heavy"],
            "sceneTags": ["unknown"],
            "documentTags": ["none"],
            "uiTags": ["settings"],
            "privacySignals": ["none"],
            "qualityTags": ["clear"],
            "artworkTags": ["none"],
            "sensitivity": "normal",
            "realPerson": "none",
            "customTags": ["manual-standard"],
            "summary": "corrected by human",
        }
        corrected = store.save_decision(sha256, "corrected", standard, "wrong main type")
        self.assertEqual(corrected["status"], "corrected")

        output = self.root / "manifests"
        catalog.command_export(SimpleNamespace(
            database=str(self.database), source_identity=self.identity,
            output_directory=str(output),
        ))
        screenshot_manifest = json.loads((output / "screenshots.json").read_text(encoding="utf-8"))
        exported = screenshot_manifest["files"][0]
        self.assertEqual(exported["content_type"], "screenshot")
        self.assertEqual(exported["model_output"]["contentType"], "photo")
        self.assertEqual(exported["custom_tags"], ["manual-standard"])
        self.assertFalse(exported["review_required"])
        self.assertEqual(json.loads((output / "review.json").read_text(encoding="utf-8"))["fileCount"], 0)
        self.assertEqual(json.loads((output / "human-standards.json").read_text(encoding="utf-8"))["fileCount"], 1)

        store.reopen(sha256)
        connection = sqlite3.connect(self.database)
        try:
            actions = [row[0] for row in connection.execute("SELECT action FROM review_history ORDER BY id")]
        finally:
            connection.close()
        self.assertEqual(actions, ["approved", "reopened", "corrected", "reopened"])

    def test_export_tolerates_legacy_human_standard_without_artwork_presence(self) -> None:
        image_bytes = b"synthetic-legacy-standard-image"
        (self.source / "legacy.jpg").write_bytes(image_bytes)
        self.scan()
        self.import_classification("legacy.jpg", digest(image_bytes))
        sha256 = digest(image_bytes)
        connection = sqlite3.connect(self.database)
        try:
            source_id = catalog.get_source_id(connection, self.identity)
            before = connection.execute(
                "SELECT artwork_presence, content_type FROM assets WHERE source_id = ? AND sha256 = ?",
                (source_id, sha256),
            ).fetchone()
            # A human decision recorded before artworkPresence existed has no such key.
            legacy_standard = {
                "contentType": "screenshot",
                "captureType": "screenshot",
                "visualMedium": "text_graphic",
                "purposeTags": ["app_ui"],
                "subjectTags": ["text_heavy"],
                "sceneTags": ["unknown"],
                "documentTags": ["none"],
                "uiTags": ["settings"],
                "privacySignals": ["none"],
                "qualityTags": ["clear"],
                "artworkTags": ["none"],
                "sensitivity": "normal",
                "realPerson": "none",
                "customTags": ["legacy-standard"],
                "summary": "legacy human standard",
            }
            connection.execute(
                """INSERT INTO review_state(source_id, sha256, status, standard_json, note, updated_at)
                   VALUES (?, ?, 'corrected', ?, NULL, '2026-01-01T00:00:00Z')""",
                (source_id, sha256, json.dumps(legacy_standard, ensure_ascii=False)),
            )
            connection.commit()
        finally:
            connection.close()

        output = self.root / "legacy-manifests"
        catalog.command_export(SimpleNamespace(
            database=str(self.database), source_identity=self.identity,
            output_directory=str(output),
        ))
        screenshot_manifest = json.loads((output / "screenshots.json").read_text(encoding="utf-8"))
        exported = screenshot_manifest["files"][0]
        self.assertEqual(exported["content_type"], "screenshot")
        self.assertEqual(exported["custom_tags"], ["legacy-standard"])
        # The missing dimension falls back to the stored model evidence instead of crashing,
        # and the model row itself is left untouched by the read-only export.
        self.assertIn("artworkPresence", exported["model_output"])
        connection = sqlite3.connect(self.database)
        try:
            after = connection.execute(
                "SELECT artwork_presence, content_type FROM assets WHERE source_id = ? AND sha256 = ?",
                (source_id, sha256),
            ).fetchone()
        finally:
            connection.close()
        self.assertEqual(tuple(after), tuple(before))

    def test_manual_artwork_route_overrides_model_without_rewriting_evidence(self) -> None:
        photo_bytes = b"manual-artwork-photo"
        artwork_bytes = b"manual-artwork-illustration"
        (self.source / "photo.jpg").write_bytes(photo_bytes)
        (self.source / "illustration.png").write_bytes(artwork_bytes)
        self.scan()
        self.import_classification("photo.jpg", digest(photo_bytes))
        self.import_classification("illustration.png", digest(artwork_bytes))
        connection = sqlite3.connect(self.database)
        try:
            connection.execute(
                """UPDATE assets SET content_type = 'artwork', capture_type = 'standalone',
                   visual_medium = 'illustration', artwork_presence = 'dominant',
                   artwork_candidate = 1 WHERE relative_path = 'illustration.png'"""
            )
            connection.commit()
        finally:
            connection.close()

        store = review_server.ReviewStore(
            str(self.database), self.identity, str(ROOT / "config" / "taxonomy.json")
        )
        photo_sha = digest(photo_bytes)
        artwork_sha = digest(artwork_bytes)
        result = store.save_artwork_decisions([photo_sha, artwork_sha], "accept_model")
        self.assertEqual(result["updated"], 2)
        self.assertFalse(store.get_gallery_item(photo_sha)["effectiveArtwork"])
        self.assertTrue(store.get_gallery_item(artwork_sha)["effectiveArtwork"])
        self.assertEqual(
            store.get_gallery_item(artwork_sha)["manualArtwork"]["basis"],
            "accepted_general_model",
        )
        self.assertEqual(
            store.list_gallery(
                "classified", "", "", "", "path-asc", 20, 0,
                manual_artwork="artwork",
            )["total"],
            1,
        )

        store.save_artwork_decisions([photo_sha], "artwork")
        store.save_artwork_decisions([artwork_sha], "not_artwork")
        photo_detail = store.get_gallery_item(photo_sha)
        self.assertTrue(photo_detail["effectiveArtwork"])
        self.assertEqual(photo_detail["artworkDecisionSource"], "manual")
        self.assertEqual(photo_detail["model"]["contentType"], "photo")

        output = self.root / "artwork-manifests"
        catalog.command_export(SimpleNamespace(
            database=str(self.database), source_identity=self.identity,
            output_directory=str(output),
        ))
        artwork_manifest = json.loads((output / "artworks.json").read_text(encoding="utf-8"))
        self.assertEqual([item["relative_path"] for item in artwork_manifest["files"]], ["photo.jpg"])
        self.assertEqual(artwork_manifest["files"][0]["artwork_decision_source"], "manual")

        connection = sqlite3.connect(self.database)
        try:
            actions = [row[0] for row in connection.execute(
                "SELECT action FROM manual_artwork_history ORDER BY id"
            )]
            schema_version = connection.execute("PRAGMA user_version").fetchone()[0]
        finally:
            connection.close()
        self.assertEqual(actions, ["accept_model", "accept_model", "set_artwork", "set_not_artwork"])
        self.assertEqual(schema_version, catalog.SCHEMA_VERSION)

    def test_gallery_type_filter_follows_manual_artwork_route(self) -> None:
        photo_bytes = b"route-filter-photo"
        artwork_bytes = b"route-filter-artwork"
        (self.source / "photo.jpg").write_bytes(photo_bytes)
        (self.source / "art.png").write_bytes(artwork_bytes)
        self.scan()
        self.import_classification("photo.jpg", digest(photo_bytes))
        self.import_classification("art.png", digest(artwork_bytes))
        connection = sqlite3.connect(self.database)
        try:
            connection.execute(
                """UPDATE assets SET content_type = 'artwork', artwork_candidate = 1
                   WHERE relative_path = 'art.png'"""
            )
            connection.commit()
        finally:
            connection.close()

        store = review_server.ReviewStore(
            str(self.database), self.identity, str(ROOT / "config" / "taxonomy.json")
        )
        photo_sha = digest(photo_bytes)
        artwork_sha = digest(artwork_bytes)

        def names(result: dict) -> list[str]:
            return sorted(item["paths"][0] for item in result["items"])

        self.assertEqual(
            names(store.list_gallery("classified", "artwork", "", "", "path-asc", 20, 0)),
            ["art.png"],
        )
        self.assertEqual(
            names(store.list_gallery("classified", "photo", "", "", "path-asc", 20, 0)),
            ["photo.jpg"],
        )

        store.save_artwork_decisions([photo_sha], "artwork")
        store.save_artwork_decisions([artwork_sha], "not_artwork")
        self.assertEqual(
            names(store.list_gallery("classified", "artwork", "", "", "path-asc", 20, 0)),
            ["photo.jpg"],
        )
        self.assertEqual(
            names(store.list_gallery("classified", "photo", "", "", "path-asc", 20, 0)),
            [],
        )
        self.assertEqual(
            store.list_gallery(
                "classified", "", "", "", "path-asc", 20, 0, manual_artwork="artwork"
            )["total"],
            1,
        )
        self.assertEqual(
            store.list_gallery(
                "classified", "", "", "", "path-asc", 20, 0, manual_artwork="not_artwork"
            )["total"],
            1,
        )

    def test_gallery_conflict_filter_matches_fusion_projection(self) -> None:
        conflict_bytes = b"conflict-photo"
        clean_bytes = b"conflict-clean"
        (self.source / "conflict.jpg").write_bytes(conflict_bytes)
        (self.source / "clean.jpg").write_bytes(clean_bytes)
        self.scan()
        self.import_classification("conflict.jpg", digest(conflict_bytes))
        self.import_classification("clean.jpg", digest(clean_bytes))
        connection, _ = catalog.connect_database(str(self.database))
        try:
            source_id = connection.execute(
                "SELECT id FROM sources WHERE identity = ?", (self.identity,)
            ).fetchone()[0]
            connection.execute(
                """INSERT INTO specialized_analysis(
                     source_id, sha256, model_id, model_revision, preprocessing_version,
                     provider, status, analyzed_at, analysis_kind, result_schema_version,
                     result_json
                   ) VALUES (?, ?, 'Marqo/nsfw-image-detection-384', 'test', 1, 'test',
                     'succeeded', '2026-09-27T00:00:00Z', 'nsfw_image_classifier', 1, ?)""",
                (
                    source_id, digest(conflict_bytes),
                    '{"label": "NSFW", "nsfwScore": 0.97, "sfwScore": 0.03}',
                ),
            )
            connection.commit()
        finally:
            connection.close()

        store = review_server.ReviewStore(
            str(self.database), self.identity, str(ROOT / "config" / "taxonomy.json")
        )
        filtered = store.list_gallery("classified", "", "", "", "path-asc", 20, 0, conflict=True)
        self.assertEqual(filtered["total"], 1)
        item = filtered["items"][0]
        self.assertEqual(item["paths"], ["conflict.jpg"])
        self.assertEqual(item["projection"]["projectedSensitivity"], "adult")
        self.assertIn("visual_adult_not_general", item["projection"]["conflicts"])
        unfiltered = store.list_gallery("classified", "", "", "", "path-asc", 20, 0)
        self.assertEqual(unfiltered["total"], 2)

    def test_undo_reverts_recorded_action_once_and_select_all_caps_at_200(self) -> None:
        photo_bytes = b"undo-artwork-photo"
        artwork_bytes = b"undo-artwork-illustration"
        (self.source / "photo.jpg").write_bytes(photo_bytes)
        (self.source / "illustration.png").write_bytes(artwork_bytes)
        self.scan()
        self.import_classification("photo.jpg", digest(photo_bytes))
        self.import_classification("illustration.png", digest(artwork_bytes))
        connection = sqlite3.connect(self.database)
        try:
            connection.execute(
                "UPDATE assets SET review_required = 1 WHERE relative_path = 'photo.jpg'"
            )
            connection.execute(
                """UPDATE assets SET content_type = 'artwork', artwork_candidate = 1
                   WHERE relative_path = 'illustration.png'"""
            )
            connection.commit()
        finally:
            connection.close()

        store = review_server.ReviewStore(
            str(self.database), self.identity, str(ROOT / "config" / "taxonomy.json")
        )
        photo_sha = digest(photo_bytes)
        artwork_sha = digest(artwork_bytes)

        store.save_decision(photo_sha, "approved", None, "")
        deferred = store.save_decision(photo_sha, "deferred", None, "")
        undone = store.undo_last(
            [{"sha256": photo_sha, "historyId": deferred["historyId"]}], "review"
        )
        self.assertEqual(undone["reverted"], 1)
        self.assertEqual(store.stats(), {"open": 0, "deferred": 0, "approved": 1, "corrected": 0})
        stale = store.undo_last(
            [{"sha256": photo_sha, "historyId": deferred["historyId"]}], "review"
        )
        self.assertEqual(stale["reverted"], 0)

        accepted = store.save_artwork_decisions([artwork_sha], "accept_model")
        rejected = store.save_artwork_decisions([artwork_sha], "not_artwork")
        self.assertFalse(store.get_gallery_item(artwork_sha)["effectiveArtwork"])
        undone = store.undo_last(
            [{"sha256": artwork_sha, "historyId": rejected["historyIds"][artwork_sha]}], "artwork"
        )
        self.assertEqual(undone["reverted"], 1)
        detail = store.get_gallery_item(artwork_sha)
        self.assertTrue(detail["effectiveArtwork"])
        self.assertEqual(detail["manualArtwork"]["basis"], "accepted_general_model")
        stale = store.undo_last(
            [{"sha256": artwork_sha, "historyId": accepted["historyIds"][artwork_sha]}], "artwork"
        )
        self.assertEqual(stale["reverted"], 0)

        selection = store.list_gallery("all", "", "", "", "path-asc", 20, 0, sha_only=True)
        self.assertEqual(sorted(selection["sha256s"]), sorted([photo_sha, artwork_sha]))
        self.assertEqual(selection["cappedAt"], 200)

        connection = sqlite3.connect(self.database)
        try:
            review_actions = [row[0] for row in connection.execute(
                "SELECT action FROM review_history ORDER BY id"
            )]
            artwork_actions = [row[0] for row in connection.execute(
                "SELECT action FROM manual_artwork_history ORDER BY id"
            )]
        finally:
            connection.close()
        self.assertEqual(review_actions, ["approved", "deferred", "reopened"])
        self.assertEqual(artwork_actions, ["accept_model", "set_not_artwork", "accept_model"])

    def test_queue_overview_reports_per_model_states(self) -> None:
        image_bytes = b"queue-overview-image"
        (self.source / "queue.jpg").write_bytes(image_bytes)
        self.scan()
        self.import_classification("queue.jpg", digest(image_bytes))
        connection, _ = catalog.connect_database(str(self.database))
        try:
            catalog.register_model_profile(
                connection, "queue:model-a@v1", "text_safety_ocr",
                "model-a", "v1", 1, 1, {"role": "ocr"},
            )
        finally:
            connection.close()

        store = review_server.ReviewStore(
            str(self.database), self.identity, str(ROOT / "config" / "taxonomy.json")
        )
        overview = store.queue_overview()
        self.assertEqual(overview["classification"]["classified"], 1)
        ocr = next(
            item for item in overview["models"] if item["analysisKind"] == "text_safety_ocr"
        )
        self.assertEqual(ocr["label"], "PP-OCR 文字区域")
        self.assertEqual(ocr["counts"]["not_run"], 1)
        self.assertEqual(ocr["counts"]["needs_rerun"], 0)
        self.assertEqual(ocr["counts"]["failed"], 0)
        kinds = {item["analysisKind"] for item in overview["models"]}
        self.assertNotIn("general_vision_classifier", kinds)
        self.assertIn("explicit_region_detector", kinds)
        wd = next(item for item in overview["models"] if item["analysisKind"] == "wd_tagger")
        self.assertEqual(wd["counts"]["not_run"], 1)

    def test_gallery_item_exposes_conservative_metadata(self) -> None:
        image_bytes = b"metadata-image"
        (self.source / "meta.jpg").write_bytes(image_bytes)
        self.scan()
        self.import_classification("meta.jpg", digest(image_bytes))
        sha256 = digest(image_bytes)
        connection = sqlite3.connect(self.database)
        try:
            connection.execute(
                """INSERT INTO asset_metadata(
                     source_id, sha256, status, extractor_version, taken_at, camera_make,
                     camera_model, width, height, iso, extracted_at
                   ) VALUES ((SELECT id FROM sources WHERE identity = ?), ?, 'ok', 1,
                     '2026-07-11T10:03:57', 'Apple', 'iPhone 16 Pro', 5712, 4284, 320,
                     '2026-09-26T00:00:00Z')""",
                (self.identity, sha256),
            )
            connection.commit()
        finally:
            connection.close()

        store = review_server.ReviewStore(
            str(self.database), self.identity, str(ROOT / "config" / "taxonomy.json")
        )
        detail = store.get_gallery_item(sha256)
        self.assertEqual(detail["metadata"]["camera_model"], "iPhone 16 Pro")
        self.assertEqual(detail["metadata"]["taken_at"], "2026-07-11T10:03:57")
        self.assertEqual(detail["metadata"]["width"], 5712)

    def test_perceptual_grouping_finds_near_duplicates_without_merging(self) -> None:
        spread = sum(1 << bit for bit in (0, 9, 18, 27, 36, 45))
        entries = {
            "aa" * 32: 0x0000000000000000,
            "bb" * 32: 0x0000000000000001,
            "cc" * 32: 0xFFFFFFFFFFFFFFFF,
            "dd" * 32: spread,
            "ee" * 32: 0x0101010101010101,
        }
        groups = perceptual_hash.group_hashes(entries, 6)
        self.assertEqual(len(groups), 1)
        self.assertEqual(
            sorted(groups[0]), sorted(["aa" * 32, "bb" * 32, "dd" * 32])
        )

    def test_archive_batch_moves_verified_files_and_restores_items(self) -> None:
        keep_bytes = b"archive-keep"
        first_bytes = b"archive-first"
        second_bytes = b"archive-second"
        (self.source / "keep.jpg").write_bytes(keep_bytes)
        (self.source / "first.jpg").write_bytes(first_bytes)
        (self.source / "second.png").write_bytes(second_bytes)
        self.scan()
        self.import_classification("keep.jpg", digest(keep_bytes))
        self.import_classification("first.jpg", digest(first_bytes))
        self.import_classification("second.png", digest(second_bytes))
        archive_root = self.root / "archive-root"
        connection, _ = catalog.connect_database(str(self.database))
        try:
            created = archive_store.create_batch(
                connection, self.identity, "batch-test",
                [digest(first_bytes), digest(second_bytes)], str(archive_root),
            )
            self.assertEqual(created["itemCount"], 2)
            self.assertEqual(created["status"], "draft")

            detail = archive_store.batch_detail(connection, self.identity, created["batchId"])
            second_item = next(
                item for item in detail["items"] if item["relativePath"] == "second.png"
            )
            removed = archive_store.remove_items(
                connection, self.identity, created["batchId"], [second_item["itemId"]]
            )
            self.assertEqual(removed["removed"], 1)

            result = archive_store.execute_batch(connection, self.identity, created["batchId"])
            self.assertEqual(result["archived"], 1)
            self.assertEqual(result["failed"], 0)
            self.assertFalse((self.source / "first.jpg").exists())
            self.assertTrue((archive_root / "batch-test" / "first.jpg").is_file())
            self.assertTrue((self.source / "second.png").is_file())
            self.assertFalse((archive_root / "batch-test" / "second.png").exists())
            self.assertTrue((archive_root / "batch-test" / "manifest.json").is_file())
            state = connection.execute(
                "SELECT state FROM assets WHERE sha256 = ?", (digest(first_bytes),)
            ).fetchone()[0]
            self.assertEqual(state, "missing")
            state = connection.execute(
                "SELECT state FROM assets WHERE sha256 = ?", (digest(second_bytes),)
            ).fetchone()[0]
            self.assertEqual(state, "active")
            with self.assertRaises(ValueError):
                archive_store.remove_items(
                    connection, self.identity, created["batchId"], [1]
                )
            with self.assertRaises(ValueError):
                archive_store.delete_batch(connection, self.identity, created["batchId"])

            restore = archive_store.restore_items(connection, self.identity, created["batchId"])
            self.assertEqual(restore["restored"], 1)
            self.assertEqual(restore["remaining"], 0)
            self.assertTrue((self.source / "first.jpg").is_file())
            self.assertFalse((archive_root / "batch-test" / "first.jpg").exists())
            state = connection.execute(
                "SELECT state FROM assets WHERE sha256 = ?", (digest(first_bytes),)
            ).fetchone()[0]
            self.assertEqual(state, "active")
            detail = archive_store.batch_detail(connection, self.identity, created["batchId"])
            self.assertEqual(detail["status"], "restored")

            draft = archive_store.create_batch(
                connection, self.identity, "batch-draft",
                [digest(keep_bytes)], str(archive_root),
            )
            deleted = archive_store.delete_batch(connection, self.identity, draft["batchId"])
            self.assertTrue(deleted["deleted"])
        finally:
            connection.close()

    def test_archived_content_is_ignored_when_it_reappears(self) -> None:
        payload = b"archive-reappear"
        (self.source / "reappear.jpg").write_bytes(payload)
        self.scan()
        self.import_classification("reappear.jpg", digest(payload))
        archive_root = self.root / "archive-root"
        connection, _ = catalog.connect_database(str(self.database))
        try:
            created = archive_store.create_batch(
                connection, self.identity, "batch-ignore", [digest(payload)], str(archive_root),
            )
            archive_store.execute_batch(connection, self.identity, created["batchId"])
            ignored = connection.execute(
                "SELECT COUNT(*) FROM ignored_contents WHERE sha256 = ?", (digest(payload),)
            ).fetchone()[0]
            self.assertEqual(ignored, 1)

            (self.source / "reappear.jpg").write_bytes(payload)
            (self.source / "reappear-copy.jpg").write_bytes(payload)
            scan = catalog.command_scan(SimpleNamespace(
                database=str(self.database), source=str(self.source), source_identity=self.identity,
            ))
            self.assertEqual(scan["ignoredCount"], 2)
            row = connection.execute(
                "SELECT state FROM assets WHERE relative_path = 'reappear.jpg'"
            ).fetchone()
            self.assertEqual(row[0], "missing")
            new_path_count = connection.execute(
                "SELECT COUNT(*) FROM assets WHERE relative_path = 'reappear-copy.jpg'"
            ).fetchone()[0]
            self.assertEqual(new_path_count, 0)

            (self.source / "reappear.jpg").unlink()
            (self.source / "reappear-copy.jpg").unlink()
            restore = archive_store.restore_items(connection, self.identity, created["batchId"])
            self.assertEqual(restore["restored"], 1)
            ignored = connection.execute("SELECT COUNT(*) FROM ignored_contents").fetchone()[0]
            self.assertEqual(ignored, 0)
            scan = catalog.command_scan(SimpleNamespace(
                database=str(self.database), source=str(self.source), source_identity=self.identity,
            ))
            self.assertEqual(scan["ignoredCount"], 0)
            row = connection.execute(
                "SELECT state FROM assets WHERE relative_path = 'reappear.jpg'"
            ).fetchone()
            self.assertEqual(row[0], "active")
        finally:
            connection.close()

    def test_archive_categories_use_separate_default_roots(self) -> None:
        payload = b"archive-category"
        (self.source / "shot.png").write_bytes(payload)
        self.scan()
        self.import_classification("shot.png", digest(payload))
        connection, _ = catalog.connect_database(str(self.database))
        try:
            created = archive_store.create_batch(
                connection, self.identity, "shots", [digest(payload)], category="screenshot",
            )
            self.assertEqual(created["category"], "screenshot")
            self.assertEqual(created["categoryLabel"], "截图")
            self.assertTrue(created["archiveRoot"].endswith("-Screenshot-Archive"))
            listing = archive_store.list_batches(connection, self.identity)
            self.assertEqual(
                [item["value"] for item in listing["categories"]],
                ["artwork", "figure", "screenshot", "meme", "document", "other"],
            )
            screenshot_entry = next(
                item for item in listing["categories"] if item["value"] == "screenshot"
            )
            self.assertTrue(
                screenshot_entry["defaultArchiveRootDisplay"].endswith("-Screenshot-Archive")
                or screenshot_entry["defaultArchiveRoot"].endswith("-Screenshot-Archive")
            )
            detail = archive_store.batch_detail(connection, self.identity, created["batchId"])
            self.assertEqual(detail["categoryLabel"], "截图")
            with self.assertRaises(ValueError):
                archive_store.create_batch(
                    connection, self.identity, "bad", [digest(payload)], category="unknown-kind",
                )
            result = archive_store.execute_batch(connection, self.identity, created["batchId"])
            self.assertEqual(result["archived"], 1)
            listing = archive_store.list_batches(connection, self.identity)
            self.assertEqual(listing["categoryCounts"]["screenshot"], 1)

            store = review_server.ReviewStore(
                str(self.database), self.identity, str(ROOT / "config" / "taxonomy.json")
            )
            resolved = store.source_path(digest(payload))
            self.assertTrue(resolved.is_file())
            self.assertEqual(resolved.parent.name, "shots")
            self.assertIn("Screenshot-Archive", str(resolved))
            source_id_row = connection.execute(
                "SELECT id FROM sources WHERE identity = ?", (self.identity,)
            ).fetchone()[0]
            archived_path = catalog.resolve_content_file(
                self.source, "shot.png", digest(payload), connection, source_id_row
            )
            self.assertIn("Screenshot-Archive", str(archived_path))
            self.assertTrue(archived_path.is_file())
            fallback_path = catalog.resolve_content_file(
                self.source, "other/name.png", digest(payload), connection, source_id_row
            )
            self.assertIn("Screenshot-Archive", str(fallback_path))
            self.assertIn("state = 'active'", catalog.scope_condition("active"))
            self.assertIn("state = 'missing'", catalog.scope_condition("archived"))
            self.assertIn("state = 'active'", catalog.scope_condition("all"))
            with self.assertRaises(ValueError):
                catalog.scope_condition("bogus")
            albums = store.list_archive_items(category="screenshot")
            self.assertEqual(albums["total"], 1)
            self.assertEqual(albums["items"][0]["relativePath"], "shot.png")
            self.assertEqual(albums["items"][0]["categoryLabel"], "截图")
            self.assertEqual(store.list_archive_items(search="shot")["total"], 1)
            self.assertEqual(store.list_archive_items(sensitivity="normal")["total"], 1)
            self.assertEqual(store.list_archive_items(category="artwork")["total"], 0)
            archived_detail = store.get_gallery_item(digest(payload))
            self.assertEqual(archived_detail["archive"]["categoryLabel"], "截图")
        finally:
            connection.close()

    def privacy_fixture(self):
        payload = b"privacy-boundary-photo"
        (self.source / "private.jpg").write_bytes(payload)
        self.scan()
        self.import_classification("private.jpg", digest(payload))
        return review_server.ReviewStore(
            str(self.database), self.identity, str(ROOT / "config" / "taxonomy.json")
        ), digest(payload)

    def test_archived_figure_privacy_filter_clear_and_restore(self) -> None:
        store, sha256 = self.privacy_fixture()
        connection, _ = catalog.connect_database(str(self.database))
        try:
            batch = archive_store.create_batch(
                connection, self.identity, "figure-test", [sha256], category="figure"
            )
            self.assertTrue(batch["archiveRoot"].endswith("-Figure-Archive"))
            self.assertEqual(archive_store.execute_batch(
                connection, self.identity, batch["batchId"]
            )["archived"], 1)
        finally:
            connection.close()
        store.save_privacy_decisions([sha256], "private_self")
        self.assertEqual(store.list_archive_items(
            category="figure", manual_privacy="private_self"
        )["total"], 1)
        self.assertEqual(store.list_archive_items(manual_privacy="unset")["total"], 0)
        cleared = store.save_privacy_decisions([sha256], "clear")
        self.assertEqual(store.list_archive_items(manual_privacy="unset")["total"], 1)
        store.undo_last([
            {"sha256": sha256, "historyId": cleared["historyIds"][sha256]}
        ], "privacy")
        self.assertEqual(store.get_gallery_item(sha256)["manualPrivacy"], "private_self")
        connection, _ = catalog.connect_database(str(self.database))
        try:
            self.assertEqual(archive_store.restore_items(
                connection, self.identity, batch["batchId"]
            )["restored"], 1)
        finally:
            connection.close()
        self.assertEqual(store.get_gallery_item(sha256)["manualPrivacy"], "private_self")
        self.assertEqual((self.source / "private.jpg").read_bytes(), b"privacy-boundary-photo")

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

    def test_privacy_invalid_batch_does_not_partially_write(self) -> None:
        store, sha256 = self.privacy_fixture()
        with self.assertRaises(ValueError):
            store.save_privacy_decisions([sha256, "0" * 64], "private_self")
        self.assertEqual(store.get_gallery_item(sha256)["manualPrivacy"], "")
        connection = store.connect()
        try:
            self.assertEqual(connection.execute(
                "SELECT COUNT(*) FROM manual_privacy_history"
            ).fetchone()[0], 0)
        finally:
            connection.close()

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

    def test_v16_privacy_migration_preserves_classification_and_backup(self) -> None:
        store, sha256 = self.privacy_fixture()
        connection = store.connect()
        try:
            connection.execute("DROP TABLE manual_privacy_history")
            connection.execute("DROP TABLE manual_privacy_state")
            connection.execute("PRAGMA user_version = 16")
            connection.commit()
        finally:
            connection.close()
        connection, _ = catalog.connect_database(str(self.database))
        try:
            self.assertEqual(connection.execute("PRAGMA user_version").fetchone()[0], catalog.SCHEMA_VERSION)
            self.assertEqual(connection.execute(
                "SELECT classification_status FROM assets WHERE sha256 = ?", (sha256,)
            ).fetchone()[0], "classified")
            self.assertEqual(connection.execute(
                "SELECT COUNT(*) FROM manual_privacy_state"
            ).fetchone()[0], 0)
            self.assertEqual(connection.execute(
                "SELECT COUNT(*) FROM organization_state"
            ).fetchone()[0], 0)
        finally:
            connection.close()
        backups = list(self.root.glob("catalog.schema-v16-backup-*.sqlite3"))
        self.assertEqual(len(backups), 1)
        backup = sqlite3.connect(backups[0])
        try:
            self.assertEqual(backup.execute("PRAGMA user_version").fetchone()[0], 16)
        finally:
            backup.close()
        store.save_privacy_decisions([sha256], "private_self")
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

    def test_dynamic_gallery_includes_pending_and_classified_content(self) -> None:
        classified_bytes = b"classified-gallery-image"
        pending_bytes = b"pending-gallery-image"
        (self.source / "classified.jpg").write_bytes(classified_bytes)
        (self.source / "pending.png").write_bytes(pending_bytes)
        self.scan()
        self.import_classification("classified.jpg", digest(classified_bytes))
        store = review_server.ReviewStore(
            str(self.database), self.identity, str(ROOT / "config" / "taxonomy.json")
        )

        overview = store.overview()
        self.assertEqual(overview["uniqueContent"], 2)
        self.assertEqual(overview["classification"]["classified"], 1)
        self.assertEqual(overview["classification"]["pending"], 1)

        pending = store.list_gallery("pending", "", "", "", "path-asc", 20, 0)
        self.assertEqual(pending["total"], 1)
        self.assertEqual(pending["items"][0]["status"], "pending")
        self.assertIsNone(pending["items"][0]["model"])

        classified = store.list_gallery("classified", "photo", "", "", "recent", 20, 0)
        self.assertEqual(classified["total"], 1)
        self.assertEqual(classified["items"][0]["model"]["contentType"], "photo")
        detail = store.get_gallery_item(digest(classified_bytes))
        self.assertEqual(detail["status"], "classified")
        self.assertEqual(detail["paths"], ["classified.jpg"])
        self.assertEqual(detail["fileSize"], len(classified_bytes))
        self.assertEqual(store.get_gallery_item(digest(pending_bytes))["status"], "pending")
        self.assertEqual(store.list_items("catalog", 20, 0, "")["total"], 1)

    def test_model_profile_switch_is_role_local_and_preserves_history(self) -> None:
        (self.source / "profile.jpg").write_bytes(b"profile-model-evidence")
        self.scan()
        connection, _ = catalog.connect_database(str(self.database))
        try:
            catalog.register_model_profile(
                connection, "dense:model-a@v1", "general_dense_tagger",
                "model-a", "v1", 1, 1, {"role": "dense"},
            )
            catalog.register_model_profile(
                connection, "ocr:model-b@v1", "text_safety_ocr",
                "model-b", "v1", 1, 1, {"role": "ocr"},
            )
            catalog.register_model_profile(
                connection, "dense:model-a@v2", "general_dense_tagger",
                "model-a", "v2", 2, 1, {"role": "dense"},
            )
            enabled = {
                row[0]: row[1]
                for row in connection.execute(
                    "SELECT analysis_kind, profile_key FROM model_profiles WHERE enabled = 1"
                )
            }
            self.assertEqual(enabled, {
                "general_dense_tagger": "dense:model-a@v2",
                "text_safety_ocr": "ocr:model-b@v1",
            })
            source_id = connection.execute(
                "SELECT id FROM sources WHERE identity = ?", (self.identity,)
            ).fetchone()[0]
            sha256 = digest(b"profile-model-evidence")
            catalog.append_analysis_run(
                connection, source_id, sha256, "dense:model-a@v1",
                "succeeded", "unit-test", {"tags": ["cat"]}, None,
                "2026-08-07T00:00:00Z",
            )
            connection.commit()
            self.assertEqual(
                connection.execute("SELECT COUNT(*) FROM analysis_run_history").fetchone()[0], 1
            )
        finally:
            connection.close()

        states = review_server.ReviewStore.analysis_states(
            [{
                "analysisKind": "general_dense_tagger", "modelId": "model-a",
                "modelRevision": "v1", "preprocessingVersion": 1,
                "resultSchemaVersion": 1, "status": "succeeded",
            }],
            {"general_dense_tagger": {
                "modelId": "model-a", "modelRevision": "v2",
                "preprocessingVersion": 2, "resultSchemaVersion": 1,
            }},
        )
        self.assertEqual(states["general_dense_tagger"], "needs_rerun")

    def test_web_task_whitelist_rejects_arbitrary_commands_and_unsafe_paths(self) -> None:
        self.scan()
        manager = review_server.TaskManager({
            "windowsEntry": r"\\wsl.localhost\Ubuntu\project\image-library.ps1",
            "windowsPowerShell": "/mnt/c/Program Files/PowerShell/7/pwsh.exe",
            "runtimeRoot": str(self.root / "runtime"),
            "distribution": "Ubuntu",
            "albums": [{"name": "测试集", "path": "test-dataset"}],
            "database": str(self.database),
            "sourceIdentity": self.identity,
        })
        command = manager._command("classify-random", {
            "album": "测试集", "limit": 12, "depth": 2, "extension": "jpg,png",
        })
        self.assertIn("-Random", command)
        self.assertEqual(command[0], "/mnt/c/Program Files/PowerShell/7/pwsh.exe")
        self.assertIn("测试集", command)
        classify_one = manager._command("classify-one", {"path": "album/photo.jpg", "force": True})
        self.assertIn("-InputPath", classify_one)
        self.assertIn("-Force", classify_one)
        self.assertIn("-SkipPreview", classify_one)
        text_one = manager._command("text-scan-one", {"path": "album/photo.jpg"})
        self.assertIn("--input-path", text_one)
        self.assertIn("--force", text_one)
        nude_one = manager._command("nudenet-one", {"path": "album/photo.jpg"})
        self.assertIn("-IncludeArtwork", nude_one)
        self.assertNotIn("-Random", nude_one)
        marqo_one = manager._command("marqo-one", {"sha256": "a" * 64})
        self.assertEqual(marqo_one[marqo_one.index("--limit") + 1], "1")
        with self.assertRaises(ValueError):
            manager._command("shell", {})
        with self.assertRaises(ValueError):
            manager._command("classify-one", {"path": "../outside.jpg"})

    def test_finished_web_task_drains_stdout_before_terminal_snapshot(self) -> None:
        manager = review_server.TaskManager({
            "windowsEntry": r"\\wsl.localhost\Ubuntu\project\image-library.ps1",
            "runtimeRoot": str(self.root / "runtime"),
            "distribution": "Ubuntu",
            "albums": [],
            "database": str(self.database),
            "sourceIdentity": self.identity,
        })

        class FinishedProcess:
            stdout = iter(["最后一行\n"])

            def poll(self) -> int:
                return 0

            def wait(self) -> int:
                return 0

        manager.process = FinishedProcess()  # type: ignore[assignment]
        manager.job = {
            "id": "finished", "name": "classify-one", "label": "分析单张图片",
            "status": "running", "startedAt": "2026-08-07T00:00:00Z",
            "finishedAt": None, "exitCode": None, "stopRequested": False, "log": [],
        }
        self.assertEqual(manager.snapshot()["status"], "running")
        manager._collect(manager.process, "finished", "classify-one")
        snapshot = manager.snapshot()
        self.assertEqual(snapshot["status"], "succeeded")
        self.assertEqual(snapshot["exitCode"], 0)
        self.assertIsNotNone(snapshot["finishedAt"])
        self.assertEqual(snapshot["log"], ["最后一行"])

    def test_task_launch_failure_does_not_leave_false_running_state(self) -> None:
        manager = review_server.TaskManager({
            "windowsEntry": r"\\wsl.localhost\Ubuntu\project\image-library.ps1",
            "windowsPowerShell": "/missing/pwsh.exe",
            "runtimeRoot": str(self.root / "runtime"),
            "distribution": "Ubuntu", "albums": [], "database": str(self.database),
            "sourceIdentity": self.identity,
        })
        with mock.patch.object(review_server.subprocess, "Popen", side_effect=FileNotFoundError()):
            with self.assertRaisesRegex(ValueError, "无法启动本地任务进程"):
                manager.start("classify-one", {"path": "album/photo.jpg", "force": True})
        snapshot = manager.snapshot()
        self.assertEqual(snapshot["status"], "failed")
        self.assertIsNotNone(snapshot["finishedAt"])

    def test_specialized_task_clears_ollama_cache_before_launch(self) -> None:
        self.scan()
        manager = review_server.TaskManager({
            "windowsEntry": r"\\wsl.localhost\Ubuntu\project\image-library.ps1",
            "windowsPowerShell": "/mnt/c/Users/test/AppData/Local/Microsoft/WindowsApps/pwsh.exe",
            "runtimeRoot": str(self.root / "runtime"),
            "distribution": "Ubuntu", "albums": [], "database": str(self.database),
            "sourceIdentity": self.identity, "ollamaModel": "gemma3:12b",
        })

        class Response:
            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def read(self) -> bytes:
                return b"{}"

        process = mock.Mock()
        process.stdout = iter(())
        process.poll.return_value = None
        process.wait.return_value = 0
        with mock.patch.object(review_server, "urlopen", return_value=Response()) as unload:
            with mock.patch.object(review_server.subprocess, "Popen", return_value=process):
                job = manager.start("text-scan-one", {"path": "album/photo.jpg"})
        request = unload.call_args.args[0]
        self.assertEqual(json.loads(request.data), {
            "model": "gemma3:12b", "prompt": "", "stream": False, "keep_alive": 0,
        })
        self.assertTrue(job["cacheCleanup"]["cleared"])
        self.assertIn("已清理通用模型缓存", job["log"][0])

    def test_general_task_preserves_ollama_cache(self) -> None:
        manager = review_server.TaskManager({
            "windowsEntry": r"\\wsl.localhost\Ubuntu\project\image-library.ps1",
            "runtimeRoot": str(self.root / "runtime"),
            "distribution": "Ubuntu", "albums": [], "database": str(self.database),
            "sourceIdentity": self.identity,
        })
        process = mock.Mock()
        process.stdout = iter(())
        process.poll.return_value = None
        with mock.patch.object(review_server, "urlopen") as unload:
            with mock.patch.object(review_server.subprocess, "Popen", return_value=process):
                job = manager.start("classify-one", {"path": "album/photo.jpg"})
        unload.assert_not_called()
        self.assertIsNone(job["cacheCleanup"])

    def test_versioned_specialized_result_is_exposed_by_sha(self) -> None:
        image_bytes = b"specialized-result-image"
        (self.source / "art.jpg").write_bytes(image_bytes)
        self.scan()
        self.import_classification("art.jpg", digest(image_bytes))
        connection = sqlite3.connect(self.database)
        try:
            source_id = connection.execute(
                "SELECT id FROM sources WHERE identity = ?", (self.identity,)
            ).fetchone()[0]
            connection.execute(
                """INSERT INTO specialized_analysis(
                    source_id, sha256, model_id, model_revision, preprocessing_version,
                    provider, status, rating, rating_scores_json, general_tags_json,
                    character_tags_json, thresholds_json, label_data_sha256, analyzed_at
                ) VALUES (?, ?, ?, ?, 1, 'CUDAExecutionProvider', 'succeeded',
                    'questionable', '[]', ?, '[]', ?, ?, '2026-08-06T00:00:00Z')""",
                (
                    source_id, digest(image_bytes), "SmilingWolf/wd-eva02-large-tagger-v3",
                    "revision-a", json.dumps([{"name": "manga", "score": 0.9}]),
                    json.dumps({"general": 0.35, "character": 0.85}), "labels-sha",
                ),
            )
            connection.commit()
        finally:
            connection.close()
        store = review_server.ReviewStore(
            str(self.database), self.identity, str(ROOT / "config" / "taxonomy.json")
        )
        result = store.list_gallery("classified", "photo", "", "", "recent", 20, 0)
        specialized = result["items"][0]["specialized"]
        self.assertEqual(specialized["rating"], "questionable")
        self.assertEqual(specialized["provider"], "CUDAExecutionProvider")
        self.assertEqual(specialized["generalTags"][0]["name"], "manga")
        self.assertEqual(specialized["modelRevision"], "revision-a")
        kinds = {item["analysisKind"] for item in result["items"][0]["analyses"]}
        self.assertEqual(kinds, {"general_vision_classifier", "wd_tagger"})

    def test_general_classification_is_saved_as_versioned_model_evidence(self) -> None:
        image_bytes = b"general-model-evidence-image"
        (self.source / "general.jpg").write_bytes(image_bytes)
        self.scan()
        self.import_classification("general.jpg", digest(image_bytes))
        connection = sqlite3.connect(self.database)
        connection.row_factory = sqlite3.Row
        try:
            row = connection.execute(
                """SELECT * FROM specialized_analysis
                   WHERE sha256 = ? AND analysis_kind = 'general_vision_classifier'""",
                (digest(image_bytes),),
            ).fetchone()
            self.assertIsNotNone(row)
            self.assertEqual(row["model_id"], "synthetic-model")
            self.assertEqual(row["model_revision"], "legacy-ollama:test")
            self.assertEqual(row["provider"], "Ollama")
            result = json.loads(row["result_json"])
            self.assertEqual(result["contentType"], "photo")
            self.assertEqual(result["purposeTags"], ["ordinary"])
            self.assertEqual(json.loads(row["artifact_versions_json"])["ollamaVersion"], "test")
        finally:
            connection.close()
        store = review_server.ReviewStore(
            str(self.database), self.identity, str(ROOT / "config" / "taxonomy.json")
        )
        gallery = store.list_gallery(
            "all", "", "", "", "recent", 20, 0,
            "general_vision_classifier", "vision:content:photo",
        )
        self.assertEqual(gallery["total"], 1)
        self.assertEqual(
            store.list_gallery(
                "all", "", "", "", "recent", 20, 0,
                "general_vision_classifier", "", "current",
            )["total"],
            1,
        )
        self.assertEqual(
            store.list_gallery(
                "all", "", "", "", "recent", 20, 0,
                "wd_tagger", "", "not_run",
            )["total"],
            1,
        )
        with self.assertRaisesRegex(ValueError, "请先选择分析模型"):
            store.list_gallery("all", "", "", "", "recent", 20, 0, "", "", "current")
        facets = store.evidence_facets()
        self.assertIn(
            "通用视觉模型",
            {item["label"] for item in facets["models"]},
        )
        self.assertIn("vision:content:photo", {item["value"] for item in facets["tags"]})

    def test_multiple_model_evidence_rows_are_exposed_by_sha(self) -> None:
        image_bytes = b"multi-model-evidence-image"
        (self.source / "evidence.jpg").write_bytes(image_bytes)
        self.scan()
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
                ) VALUES (?, ?, 'image-library/pp-ocrv6-medium-text-safety', 'pipeline-a', 1,
                    'CUDAExecutionProvider', 'succeeded', '2026-08-06T00:00:00Z',
                    'text_safety_ocr', 1, ?, '{}')""",
                (source_id, digest(image_bytes), json.dumps({
                    "privacyTags": ["email_address"], "adultTags": [],
                    "contentTags": [], "recognizedTextPersisted": False,
                })),
            )
            connection.commit()
        finally:
            connection.close()
        store = review_server.ReviewStore(
            str(self.database), self.identity, str(ROOT / "config" / "taxonomy.json")
        )
        result = store.list_gallery("pending", "", "", "", "recent", 20, 0)
        analysis = result["items"][0]["analyses"][0]
        self.assertEqual(analysis["analysisKind"], "text_safety_ocr")
        self.assertEqual(analysis["result"]["privacyTags"], ["email_address"])
        self.assertIsNone(result["items"][0]["specialized"])

    def test_model_evidence_search_and_exact_tag_filters(self) -> None:
        image_bytes = b"searchable-model-evidence"
        (self.source / "search.jpg").write_bytes(image_bytes)
        self.scan()
        sha256 = digest(image_bytes)
        connection = sqlite3.connect(self.database)
        try:
            source_id = connection.execute(
                "SELECT id FROM sources WHERE identity = ?", (self.identity,)
            ).fetchone()[0]
            connection.execute(
                """INSERT INTO specialized_analysis(
                    source_id, sha256, model_id, model_revision, preprocessing_version,
                    provider, status, rating, general_tags_json, character_tags_json,
                    analyzed_at, analysis_kind, result_schema_version, result_json,
                    artifact_versions_json
                ) VALUES (?, ?, 'SmilingWolf/wd-eva02-large-tagger-v3', 'revision-search', 1,
                    'CUDAExecutionProvider', 'succeeded', 'explicit', ?, '[]',
                    '2026-08-06T00:00:00Z', 'wd_tagger', 1, ?, '{}')""",
                (
                    source_id, sha256,
                    json.dumps([{"name": "black_and_white_manga", "score": 0.91}]),
                    json.dumps({"rating": "explicit"}),
                ),
            )
            connection.execute(
                """INSERT INTO specialized_analysis(
                    source_id, sha256, model_id, model_revision, preprocessing_version,
                    provider, status, analyzed_at, analysis_kind, result_schema_version,
                    result_json, artifact_versions_json
                ) VALUES (?, ?, 'Marqo/nsfw-image-detection-384', 'revision-search', 1,
                    'PyTorch-CUDA', 'succeeded', '2026-08-06T00:00:01Z',
                    'nsfw_image_classifier', 1, ?, '{}')""",
                (source_id, sha256, json.dumps({"label": "nsfw", "nsfwScore": 0.88})),
            )
            connection.commit()
        finally:
            connection.close()
        store = review_server.ReviewStore(
            str(self.database), self.identity, str(ROOT / "config" / "taxonomy.json")
        )
        self.assertEqual(store.list_gallery("all", "", "", "wd", "recent", 20, 0)["total"], 1)
        self.assertEqual(
            store.list_gallery(
                "all", "", "", "", "recent", 20, 0,
                "wd_tagger", "wd:general:black_and_white_manga",
            )["total"], 1,
        )
        self.assertEqual(
            store.list_gallery(
                "all", "", "", "", "recent", 20, 0,
                "nsfw_image_classifier", "marqo:nsfw",
            )["total"], 1,
        )
        facets = store.evidence_facets()
        self.assertIn("wd:rating:explicit", {item["value"] for item in facets["tags"]})
        self.assertIn("marqo:nsfw", {item["value"] for item in facets["tags"]})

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

    def test_v17_to_v18_migration_adds_organization_tables_and_backup(self) -> None:
        payload = b"migration-photo"
        (self.source / "photo.jpg").write_bytes(payload)
        self.scan()
        self.classify("photo.jpg", "photo")
        connection = sqlite3.connect(self.database)
        try:
            connection.execute("DROP TABLE organization_history")
            connection.execute("DROP TABLE organization_state")
            connection.execute("PRAGMA user_version = 17")
            connection.commit()
        finally:
            connection.close()
        connection, _ = catalog.connect_database(str(self.database))
        try:
            self.assertEqual(connection.execute("PRAGMA user_version").fetchone()[0], catalog.SCHEMA_VERSION)
            self.assertEqual(connection.execute(
                "SELECT classification_status FROM assets WHERE sha256 = ?",
                (digest(payload),),
            ).fetchone()[0], "classified")
            self.assertEqual(connection.execute(
                "SELECT COUNT(*) FROM organization_state"
            ).fetchone()[0], 0)
        finally:
            connection.close()
        self.assertTrue(list(self.root.glob("catalog.schema-v17-backup-*.sqlite3")))

    def test_six_category_mapping_is_stable_and_unknown_falls_to_other(self) -> None:
        (self.source / "photo.jpg").write_bytes(b"org-photo")
        (self.source / "art.png").write_bytes(b"org-artwork")
        (self.source / "shot.png").write_bytes(b"org-screenshot")
        (self.source / "doc.png").write_bytes(b"org-document")
        (self.source / "notes.txt").write_bytes(b"org-non-image")
        self.scan()
        self.classify("photo.jpg", "photo")
        self.classify("art.png", "artwork", "painting")
        self.classify("shot.png", "screenshot")
        self.classify("doc.png", "document", "document")
        expected = {
            "photo.jpg": ("photo", "model", "pending"),
            "art.png": ("artwork", "model", "pending"),
            "shot.png": ("screenshot", "model", "pending"),
            "doc.png": ("document", "model", "pending"),
            "notes.txt": ("other", "fallback", "pending"),
        }
        connection, _ = catalog.connect_database(str(self.database))
        try:
            source_id = catalog.get_source_id(connection, self.identity)
            result = catalog.query_organization(connection, source_id, scope="all")
            by_path = {item["relativePath"]: item for item in result["items"]}
            for path, (category, source, status) in expected.items():
                self.assertEqual(by_path[path]["category"], category, path)
                self.assertEqual(by_path[path]["categorySource"], source, path)
                self.assertEqual(by_path[path]["status"], status, path)
            self.assertEqual(by_path["notes.txt"]["hasSuggestion"], False)
            counts = catalog.organization_counts(connection, source_id, "all")
            self.assertEqual(
                {item["key"]: item["count"] for item in counts["categories"]},
                {"photo": 1, "artwork": 1, "screenshot": 1, "document": 1, "figure": 0, "other": 1},
            )
        finally:
            connection.close()

    def test_same_sha_paths_and_manual_override_share_one_projection(self) -> None:
        shared = b"org-shared-bytes"
        (self.source / "first.jpg").write_bytes(shared)
        (self.source / "second.jpg").write_bytes(shared)
        self.scan()
        sha256 = self.classify("first.jpg", "photo")
        self.set_organization(sha256, "figure", "done")
        item = self.lookup(sha256)
        self.assertEqual(item["category"], "figure")
        self.assertEqual(item["categorySource"], "manual")
        self.assertEqual(item["status"], "done")
        self.assertEqual(set(item["paths"]), {"first.jpg", "second.jpg"})
        self.assertEqual(item["manualCategory"], "figure")

    def test_archived_content_defaults_done_and_manual_category_wins(self) -> None:
        payload = b"org-archived-art"
        (self.source / "piece.png").write_bytes(payload)
        self.scan()
        sha256 = self.classify("piece.png", "artwork", "painting")
        archive_root = self.root / "archive-root"
        connection, _ = catalog.connect_database(str(self.database))
        try:
            created = archive_store.create_batch(
                connection, self.identity, "org-batch", [sha256], str(archive_root),
                category="artwork",
            )
            archive_store.execute_batch(connection, self.identity, created["batchId"])
        finally:
            connection.close()
        archived = self.lookup(sha256)
        self.assertTrue(archived["isArchived"])
        self.assertEqual(archived["status"], "done")
        self.assertEqual(archived["statusSource"], "archive")
        self.assertEqual(archived["category"], "artwork")
        self.assertEqual(archived["categorySource"], "archive")
        self.set_organization(sha256, "figure", "deferred")
        overridden = self.lookup(sha256)
        self.assertEqual(overridden["category"], "figure")
        self.assertEqual(overridden["categorySource"], "manual")
        self.assertEqual(overridden["status"], "deferred")
        self.assertEqual(overridden["statusSource"], "manual")

    def test_model_rerun_does_not_reset_manual_done(self) -> None:
        payload = b"org-rerun"
        (self.source / "rerun.png").write_bytes(payload)
        self.scan()
        sha256 = self.classify("rerun.png", "screenshot")
        self.set_organization(sha256, "screenshot", "done")
        self.classify("rerun.png", "document", "document")
        rerun = self.lookup(sha256)
        self.assertEqual(rerun["status"], "done")
        self.assertEqual(rerun["statusSource"], "manual")
        self.assertEqual(rerun["category"], "screenshot")

    def test_organization_command_reports_counts_and_filters(self) -> None:
        (self.source / "one.jpg").write_bytes(b"org-command-one")
        (self.source / "two.jpg").write_bytes(b"org-command-two")
        self.scan()
        first = self.classify("one.jpg", "photo")
        self.classify("two.jpg", "artwork", "painting")
        self.set_organization(first, "photo", "deferred")
        payload = catalog.command_organization(SimpleNamespace(
            database=str(self.database), source_identity=self.identity, scope="all",
            status="deferred", category="", category_source="", search="", sort="recent",
            limit=50, offset=0, counts_only=False,
        ))
        self.assertEqual(payload["total"], 1)
        self.assertEqual(payload["items"][0]["sha256"], first)
        self.assertEqual(
            {item["key"]: item["count"] for item in payload["counts"]["statuses"]},
            {"pending": 1, "done": 0, "deferred": 1},
        )

    def store(self) -> "review_server.ReviewStore":
        return review_server.ReviewStore(str(self.database), self.identity, self.taxonomy)

    def test_organization_decisions_complete_defer_reopen_and_undo(self) -> None:
        (self.source / "decide.png").write_bytes(b"org-decide")
        self.scan()
        sha256 = self.classify("decide.png", "screenshot")
        store = self.store()
        categorized = store.save_organization_decisions([sha256], "categorize_complete", "screenshot")
        self.assertEqual(categorized["updated"], 1)
        item = store.get_gallery_item(sha256)["organization"]
        self.assertEqual((item["category"], item["status"], item["categorySource"]),
                         ("screenshot", "done", "manual"))
        deferred = store.save_organization_decisions([sha256], "defer")
        self.assertEqual(store.get_gallery_item(sha256)["organization"]["status"], "deferred")
        self.assertEqual(store.undo_last(
            [{"sha256": sha256, "historyId": deferred["historyIds"][sha256]}], "organization"
        )["reverted"], 1)
        self.assertEqual(store.get_gallery_item(sha256)["organization"]["status"], "done")
        reopened = store.save_organization_decisions([sha256], "reopen")
        reopened_item = store.get_gallery_item(sha256)["organization"]
        self.assertEqual(reopened_item["status"], "pending")
        self.assertEqual(reopened_item["category"], "screenshot")
        self.assertEqual(store.undo_last(
            [{"sha256": sha256, "historyId": reopened["historyIds"][sha256]}], "organization"
        )["reverted"], 1)
        self.assertEqual(store.get_gallery_item(sha256)["organization"]["status"], "done")
        self.assertEqual(store.undo_last(
            [{"sha256": sha256, "historyId": reopened["historyIds"][sha256]}], "organization"
        )["reverted"], 0)

    def test_organization_complete_requires_suggestion_and_batch_is_atomic(self) -> None:
        (self.source / "suggest.png").write_bytes(b"org-suggest")
        (self.source / "notes.txt").write_bytes(b"org-notes-plain")
        self.scan()
        suggest_sha = self.classify("suggest.png", "photo")
        notes_sha = digest(b"org-notes-plain")
        store = self.store()
        with self.assertRaises(ValueError):
            store.save_organization_decisions([notes_sha], "complete")
        with self.assertRaises(ValueError):
            store.save_organization_decisions([suggest_sha, "0" * 64], "categorize_complete", "photo")
        connection = store.connect()
        try:
            self.assertEqual(connection.execute(
                "SELECT COUNT(*) FROM organization_history"
            ).fetchone()[0], 0)
            self.assertEqual(connection.execute(
                "SELECT COUNT(*) FROM organization_state"
            ).fetchone()[0], 0)
        finally:
            connection.close()
        with self.assertRaises(ValueError):
            store.save_organization_decisions([suggest_sha], "categorize_complete", "human_body")
        accepted = store.save_organization_decisions([suggest_sha], "complete")
        self.assertEqual(accepted["updated"], 1)
        organization = store.get_gallery_item(suggest_sha)["organization"]
        self.assertEqual(organization["basis"], "accepted_model")
        self.assertEqual(organization["status"], "done")
        self.assertEqual(organization["categorySource"], "manual")

    def test_organization_can_change_archived_content_without_moving_files(self) -> None:
        payload = b"org-archived-change"
        (self.source / "photo.jpg").write_bytes(payload)
        self.scan()
        sha256 = self.classify("photo.jpg", "photo")
        archive_root = self.root / "archive-root"
        connection, _ = catalog.connect_database(str(self.database))
        try:
            created = archive_store.create_batch(
                connection, self.identity, "org-change", [sha256], str(archive_root),
                category="figure",
            )
            archive_store.execute_batch(connection, self.identity, created["batchId"])
        finally:
            connection.close()
        store = self.store()
        store.save_organization_decisions([sha256], "categorize_complete", "photo")
        organization = store.get_gallery_item(sha256)["organization"]
        self.assertTrue(organization["isArchived"])
        self.assertEqual(organization["category"], "photo")
        self.assertEqual(organization["status"], "done")
        self.assertEqual(store.list_organization(scope="archived")["total"], 1)
        self.assertEqual(store.list_organization(status="pending")["total"], 0)
        self.assertFalse((self.source / "photo.jpg").exists())

    def test_organization_counts_and_gallery_projection_agree(self) -> None:
        (self.source / "a.jpg").write_bytes(b"org-count-a")
        (self.source / "b.jpg").write_bytes(b"org-count-b")
        self.scan()
        first = self.classify("a.jpg", "photo")
        second = self.classify("b.jpg", "artwork", "painting")
        store = self.store()
        store.save_organization_decisions([first], "complete")
        store.save_organization_decisions([second], "defer")
        counts = store.organization_counts("all")
        self.assertEqual(
            {item["key"]: item["count"] for item in counts["statuses"]},
            {"pending": 0, "done": 1, "deferred": 1},
        )
        self.assertEqual(
            {item["key"]: item["count"] for item in counts["categories"]},
            {"photo": 1, "artwork": 1, "screenshot": 0, "document": 0, "figure": 0, "other": 0},
        )
        self.assertEqual(store.list_organization(status="deferred")["total"], 1)
        self.assertEqual(store.list_organization(category="photo")["total"], 1)
        gallery = store.list_gallery("all", "", "", "", "recent", 20, 0)
        by_sha = {item["sha256"]: item for item in gallery["items"]}
        self.assertEqual(by_sha[first]["organization"]["status"], "done")
        self.assertEqual(by_sha[second]["organization"]["status"], "deferred")

    def test_organization_shared_sha_decision_covers_every_path_and_undo_restores_absence(self) -> None:
        shared = b"org-shared-decision"
        (self.source / "one.png").write_bytes(shared)
        (self.source / "two.png").write_bytes(shared)
        self.scan()
        sha256 = self.classify("one.png", "screenshot")
        store = self.store()
        result = store.save_organization_decisions([sha256], "categorize_complete", "document")
        listed = store.list_organization(status="done")["items"]
        self.assertEqual(len(listed), 1)
        self.assertEqual(set(listed[0]["paths"]), {"one.png", "two.png"})
        store.undo_last(
            [{"sha256": sha256, "historyId": result["historyIds"][sha256]}], "organization"
        )
        connection = store.connect()
        try:
            self.assertEqual(connection.execute(
                "SELECT COUNT(*) FROM organization_state"
            ).fetchone()[0], 0)
        finally:
            connection.close()
        self.assertEqual(store.get_gallery_item(sha256)["organization"]["status"], "pending")

    def test_failure_report_is_read_only_and_source_scoped(self) -> None:
        (self.source / "broken.jpg").write_bytes(b"org-failure-report")
        self.scan()
        self.classify("broken.jpg", "photo")
        connection, _ = catalog.connect_database(str(self.database))
        try:
            source_id = connection.execute(
                "SELECT id FROM sources WHERE identity = ?", (self.identity,)
            ).fetchone()[0]
            catalog.register_model_profile(
                connection, "wd:test", "wd_tagger", "wd-model", "wd-rev", 1, 1, {},
            )
            connection.execute(
                """INSERT INTO specialized_analysis(
                       source_id, sha256, model_id, model_revision, preprocessing_version,
                       provider, status, analyzed_at, analysis_kind, result_schema_version, error
                   ) VALUES (?, ?, 'wd-model', 'wd-rev', 1, 'CUDAExecutionProvider',
                       'error', '2026-01-01T00:00:00Z', 'wd_tagger', 1,
                       'FileNotFoundError')""",
                (source_id, hashlib.sha256(b"org-failure-report").hexdigest()),
            )
            connection.commit()
        finally:
            connection.close()
        store = self.store()
        before = hashlib.sha256(self.database.read_bytes()).hexdigest()
        report = store.failure_report()
        self.assertTrue(report["readOnly"])
        self.assertTrue(report["found"])
        self.assertEqual(report["sourceIdentity"], self.identity)
        self.assertEqual(report["current"]["failures"], 1)
        self.assertEqual(report["categories"].get("missing_file"), 1)
        self.assertEqual(hashlib.sha256(self.database.read_bytes()).hexdigest(), before)

    def test_failure_report_missing_source_is_safe(self) -> None:
        report = review_server.ReviewStore(
            str(self.database), "absent-identity", self.taxonomy
        ).failure_report()
        self.assertFalse(report["found"])
        self.assertTrue(report["readOnly"])


if __name__ == "__main__":
    unittest.main()
