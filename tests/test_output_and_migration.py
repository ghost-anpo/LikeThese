from __future__ import annotations

import copy
import hashlib
import importlib.util
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace


def symlinks_available() -> bool:
    if not hasattr(os, "symlink"):
        return False
    try:
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            (base / "target").mkdir()
            (base / "link").symlink_to(base / "target", target_is_directory=True)
            return (base / "link").is_symlink()
    except (OSError, NotImplementedError):
        return False


SYMLINKS_AVAILABLE = symlinks_available()


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "wsl"))


def load_module(name: str, relative: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / relative)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


catalog = load_module("image_library_catalog", "wsl/catalog.py")
sys.modules["catalog"] = catalog
archive_store = load_module("image_library_archiver", "wsl/archiver.py")
copier = load_module("image_library_copier", "wsl/copier.py")


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


CONTENT_TYPES = {
    "done.jpg": "photo",
    "pending.png": "screenshot",
    "deferred.jpg": "document",
    "archived.png": "document",
    "artwork.jpg": "artwork",
    "model_pending.png": "photo",
    "model_pending_done.png": "photo",
}


class CatalogFixture(unittest.TestCase):
    """Shared synthetic catalog spanning both classification axes."""

    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.source = self.root / "source"
        self.source.mkdir()
        self.database = self.root / "catalog.sqlite3"
        self.identity = "synthetic-output-source"
        self.payloads = {
            "done.jpg": b"done-content",
            "pending.png": b"pending-content",
            "deferred.jpg": b"deferred-content",
            "archived.png": b"archived-content",
            "artwork.jpg": b"artwork-content",
            "model_pending.png": b"model-pending-content",
            "model_pending_done.png": b"model-pending-done-content",
        }
        for name, payload in self.payloads.items():
            (self.source / name).write_bytes(payload)
        catalog.command_scan(SimpleNamespace(
            database=str(self.database), source=str(self.source), source_identity=self.identity,
        ))
        for name, content_type in CONTENT_TYPES.items():
            if name in {"model_pending.png", "model_pending_done.png"}:
                continue  # intentionally not classified -> model-pending queue
            self.classify(name, content_type)
        connection, _ = catalog.connect_database(str(self.database))
        try:
            source_id = catalog.get_source_id(connection, self.identity)
            for name in self.payloads:
                self._decide(connection, source_id, name)
            connection.commit()
        finally:
            connection.close()

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def classify(self, relative_path: str, content_type: str = "photo") -> str:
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
            }],
        }), encoding="utf-8")
        catalog.command_import(SimpleNamespace(
            database=str(self.database), source_identity=self.identity,
            manifest=str(manifest), last_only=False,
        ))
        return sha256

    def _decide(self, connection, source_id: int, name: str) -> None:
        if name == "archived.png":
            return  # legacy archive alone marks it done; keep the default projection
        sha256 = digest(self.payloads[name])
        if name == "done.jpg":
            category, status, basis = "photo", "done", "manual"
        elif name == "deferred.jpg":
            category, status, basis = None, "deferred", None
        elif name == "model_pending_done.png":
            category, status, basis = "screenshot", "done", "manual"
        elif name == "artwork.jpg":
            category, status, basis = "artwork", "done", "manual"
        else:
            category, status, basis = None, "pending", None
        connection.execute(
            """INSERT INTO organization_state(source_id, sha256, category, status, basis, note, updated_at)
               VALUES (?, ?, ?, ?, ?, NULL, ?)""",
            (source_id, sha256, category, status, basis, catalog.utc_now()),
        )

    def connect(self):
        return catalog.connect_database(str(self.database))

    def archive(self, names: list[str], category: str = "document") -> int:
        connection, _ = self.connect()
        try:
            created = archive_store.create_batch(
                connection, self.identity, f"batch-{names[0]}",
                [digest(self.payloads[name]) for name in names],
                str(self.root / f"archive-{category}"), category=category,
            )
            archive_store.execute_batch(connection, self.identity, created["batchId"])
            return created["batchId"]
        finally:
            connection.close()


class ClassificationScopeTests(CatalogFixture):
    def setUp(self) -> None:
        super().setUp()
        self.archive(["archived.png"], category="document")

    def test_query_organization_classification_axis(self) -> None:
        connection, _ = self.connect()
        try:
            source_id = catalog.get_source_id(connection, self.identity)
            uncategorized = catalog.query_organization(
                connection, source_id, scope="all", classification="uncategorized", limit=200,
            )
            categorized = catalog.query_organization(
                connection, source_id, scope="all", classification="categorized", limit=200,
            )
            everything = catalog.query_organization(
                connection, source_id, scope="all", classification="all", limit=200,
            )
            uncategorized_names = {item["relativePath"] for item in uncategorized["items"]}
            categorized_names = {item["relativePath"] for item in categorized["items"]}
            self.assertIn("pending.png", uncategorized_names)
            self.assertIn("deferred.jpg", uncategorized_names)
            self.assertIn("model_pending.png", uncategorized_names)
            self.assertIn("done.jpg", categorized_names)
            self.assertIn("archived.png", categorized_names)
            self.assertIn("model_pending_done.png", categorized_names)
            self.assertEqual(everything["total"], 7)
            self.assertEqual(uncategorized["total"] + categorized["total"], everything["total"])
        finally:
            connection.close()

    def test_counts_expose_classification_totals(self) -> None:
        connection, _ = self.connect()
        try:
            source_id = catalog.get_source_id(connection, self.identity)
            counts = catalog.organization_counts(connection, source_id, "all")
            totals = counts["classificationTotals"]
            self.assertEqual(totals["uncategorized"], 3)
            self.assertEqual(totals["categorized"], 4)
            self.assertEqual(totals["all"], 7)
        finally:
            connection.close()

    def test_pending_command_intersects_model_and_manual_axes(self) -> None:
        def pending(classification: str) -> set:
            result = catalog.command_pending(SimpleNamespace(
                database=str(self.database), source_identity=self.identity,
                input_path=None, extension=None, limit=50, force=False, retry_errors=False,
                random=False, classification=classification,
            ))
            return {item["relative_path"] for item in result["files"]}

        uncategorized = pending("uncategorized")
        self.assertIn("model_pending.png", uncategorized)
        self.assertNotIn("model_pending_done.png", uncategorized)
        self.assertNotIn("done.jpg", uncategorized)
        categorized = pending("categorized")
        self.assertIn("model_pending_done.png", categorized)
        self.assertNotIn("model_pending.png", categorized)


class ArchiveMigrationTests(CatalogFixture):
    def test_plan_and_execute_with_conflicts_missing_and_reuse(self) -> None:
        self.archive(["archived.png", "artwork.jpg"], category="artwork")
        # Conflict: recreate the original path with different bytes.
        (self.source / "artwork.jpg").write_bytes(b"different-content")
        # Missing: remove the archived.png copy from the archive tree.
        archived_copy = self.root / "archive-artwork" / "batch-archived.png" / "archived.png"
        archived_copy.unlink()
        connection, _ = self.connect()
        try:
            plan = archive_store.migrate_plan(connection, self.identity)
            self.assertEqual(plan["counts"]["conflict"], 1)
            self.assertEqual(plan["counts"]["missing"], 1)
            self.assertEqual(plan["counts"]["restore"] + plan["counts"]["reuse"], 0)
            result = archive_store.migrate_execute(connection, self.identity, plan)
            self.assertEqual(result["blocked"], 2)
            self.assertEqual(result["failed"], 0)
            # Blocked items keep their archive files and ledger errors.
            rows = connection.execute(
                "SELECT state FROM archive_items WHERE sha256 = ?",
                (digest(self.payloads["artwork.jpg"]),),
            ).fetchall()
            self.assertTrue(all(str(row["state"]) == "archived" for row in rows))
        finally:
            connection.close()

    def test_plan_restores_missing_and_releases_archived_ignore(self) -> None:
        self.archive(["archived.png"], category="document")
        connection, _ = self.connect()
        try:
            plan = archive_store.migrate_plan(connection, self.identity)
            self.assertEqual(plan["counts"]["restore"], 1)
            result = archive_store.migrate_execute(connection, self.identity, plan)
            self.assertEqual(result["restored"], 1)
            self.assertTrue((self.source / "archived.png").is_file())
            sha256 = digest(self.payloads["archived.png"])
            self.assertIsNone(connection.execute(
                "SELECT 1 FROM ignored_contents WHERE sha256 = ?", (sha256,)
            ).fetchone())
            organization = catalog.query_organization(
                connection, catalog.get_source_id(connection, self.identity),
                scope="all", sha256s=[sha256], limit=1,
            )["items"][0]
            self.assertEqual(organization["status"], "done")
            self.assertEqual(organization["category"], "document")
            self.assertEqual(organization["categorySource"], "manual")
            second = archive_store.migrate_execute(connection, self.identity, plan)
            self.assertEqual(second["restored"], 0)
        finally:
            connection.close()

    def test_plan_reports_reuse_when_target_already_matches(self) -> None:
        self.archive(["archived.png"], category="document")
        (self.source / "archived.png").write_bytes(self.payloads["archived.png"])
        connection, _ = self.connect()
        try:
            plan = archive_store.migrate_plan(connection, self.identity)
            actions = {item["relativePath"]: item["action"] for item in plan["items"]}
            self.assertEqual(actions["archived.png"], "reuse")
        finally:
            connection.close()

    def test_plan_flags_archive_copy_that_changed(self) -> None:
        self.archive(["archived.png"], category="document")
        archived_copy = self.root / "archive-document" / "batch-archived.png" / "archived.png"
        archived_copy.write_bytes(b"corrupted-after-archive")
        connection, _ = self.connect()
        try:
            plan = archive_store.migrate_plan(connection, self.identity)
            actions = {item["relativePath"]: item["action"] for item in plan["items"]}
            self.assertEqual(actions["archived.png"], "conflict")
            self.assertEqual(plan["counts"]["restore"], 0)
        finally:
            connection.close()

    def test_execute_rejects_tampered_plan_fields(self) -> None:
        self.archive(["archived.png"], category="document")
        connection, _ = self.connect()
        try:
            base = archive_store.migrate_plan(connection, self.identity)
            for field, value in (
                ("sha256", "0" * 64),
                ("relativePath", "evil/../../escape.png"),
                ("archivePath", str(self.root / "elsewhere.png")),
            ):
                with self.subTest(field=field):
                    tampered = copy.deepcopy(base)
                    tampered["items"][0][field] = value
                    result = archive_store.migrate_execute(connection, self.identity, tampered)
                    self.assertEqual(result["blocked"], 1)
                    self.assertEqual(result["restored"], 0)
                    self.assertEqual(result["reused"], 0)
            # frozenCategory is recomputed from the current manual/archive decision.
            crafted = copy.deepcopy(base)
            crafted["items"][0]["frozenCategory"] = "artwork"
            result = archive_store.migrate_execute(connection, self.identity, crafted)
            self.assertEqual(result["restored"], 1)
            sha256 = digest(self.payloads["archived.png"])
            item = catalog.query_organization(
                connection, catalog.get_source_id(connection, self.identity),
                scope="all", sha256s=[sha256], limit=1,
            )["items"][0]
            self.assertEqual(item["category"], "document")
            self.assertEqual(item["status"], "done")
        finally:
            connection.close()

    def test_execute_blocks_unknown_ledger_item(self) -> None:
        self.archive(["archived.png"], category="document")
        connection, _ = self.connect()
        try:
            plan = archive_store.migrate_plan(connection, self.identity)
            plan["items"][0]["itemId"] = 987654321
            result = archive_store.migrate_execute(connection, self.identity, plan)
            self.assertEqual(result["blocked"], 1)
            self.assertEqual(result["reused"], 0)
            self.assertEqual(result["restored"], 0)
        finally:
            connection.close()

    @unittest.skipUnless(SYMLINKS_AVAILABLE, "symbolic links unavailable")
    def test_execute_rejects_symlinked_source_component(self) -> None:
        nested = self.source / "album"
        nested.mkdir()
        (nested / "pic.png").write_bytes(b"nested-symlink-content")
        catalog.command_scan(SimpleNamespace(
            database=str(self.database), source=str(self.source), source_identity=self.identity,
        ))
        sha256 = digest(b"nested-symlink-content")
        connection, _ = self.connect()
        try:
            created = archive_store.create_batch(
                connection, self.identity, "batch-nested", [sha256],
                str(self.root / "archive-nested"), category="document",
            )
            archive_store.execute_batch(connection, self.identity, created["batchId"])
            plan = archive_store.migrate_plan(connection, self.identity)
            shutil.rmtree(nested)
            outside = self.root / "outside"
            outside.mkdir()
            (outside / "pic.png").write_bytes(b"nested-symlink-content")
            nested.symlink_to(outside, target_is_directory=True)
            result = archive_store.migrate_execute(connection, self.identity, plan)
            self.assertEqual(result["restored"], 0)
            self.assertEqual(result["failed"], 0)
            self.assertEqual(result["blocked"], 1)
            # The archive copy is preserved, not silently deleted.
            archived_copy = self.root / "archive-nested" / "batch-nested" / "album" / "pic.png"
            self.assertTrue(archived_copy.is_file())
        finally:
            connection.close()

    @unittest.skipUnless(SYMLINKS_AVAILABLE, "symbolic links unavailable")
    def test_execute_rejects_symlinked_archive_file(self) -> None:
        self.archive(["archived.png"], category="document")
        archive_path = self.root / "archive-document" / "batch-archived.png" / "archived.png"
        archive_path.unlink()
        decoy = self.root / "decoy.png"
        decoy.write_bytes(self.payloads["archived.png"])
        archive_path.symlink_to(decoy)
        connection, _ = self.connect()
        try:
            plan = archive_store.migrate_plan(connection, self.identity)
            result = archive_store.migrate_execute(connection, self.identity, plan)
            self.assertEqual(result["restored"], 0)
            self.assertEqual(result["blocked"] + result["failed"], 1)
            self.assertTrue(archive_path.is_symlink())
        finally:
            connection.close()

    def test_execute_repairs_after_database_rollback(self) -> None:
        self.archive(["archived.png"], category="document")
        connection, _ = self.connect()
        original = archive_store._release_archived_ignore
        calls = {"count": 0}

        def flaky(conn, sha256):
            calls["count"] += 1
            if calls["count"] == 1:
                raise RuntimeError("injected failure after the file moved")
            return original(conn, sha256)

        try:
            plan = archive_store.migrate_plan(connection, self.identity)
            archive_store._release_archived_ignore = flaky
            first = archive_store.migrate_execute(connection, self.identity, plan)
            self.assertEqual(first["failed"], 1)
            # The file already moved even though the database transaction rolled back.
            self.assertTrue((self.source / "archived.png").is_file())
            row = connection.execute(
                "SELECT state FROM archive_items WHERE sha256 = ?",
                (digest(self.payloads["archived.png"]),),
            ).fetchone()
            self.assertEqual(str(row["state"]), "archived")
            # The next run must finish the ledger instead of reporting it missing.
            archive_store._release_archived_ignore = original
            second = archive_store.migrate_execute(connection, self.identity, plan)
            self.assertEqual(second["restored"], 1)
            self.assertEqual(
                str(connection.execute(
                    "SELECT state FROM archive_items WHERE sha256 = ?",
                    (digest(self.payloads["archived.png"]),),
                ).fetchone()["state"]),
                "restored",
            )
        finally:
            archive_store._release_archived_ignore = original
            connection.close()

    def test_already_restored_requires_verified_file(self) -> None:
        self.archive(["archived.png"], category="document")
        connection, _ = self.connect()
        try:
            plan = archive_store.migrate_plan(connection, self.identity)
            archive_store.migrate_execute(connection, self.identity, plan)
            (self.source / "archived.png").unlink()
            result = archive_store.migrate_execute(connection, self.identity, plan)
            self.assertEqual(result["reused"], 0)
            self.assertEqual(result["restored"], 0)
            self.assertEqual(result["blocked"], 1)
        finally:
            connection.close()

    def _archived_copy(self, name: str = "archived.png", batch: str = "batch-archived.png") -> Path:
        return self.root / "archive-document" / batch / name

    def test_restore_never_overwrites_a_competing_file(self) -> None:
        import unittest.mock as mock

        self.archive(["archived.png"], category="document")
        connection, _ = self.connect()
        original_link = archive_store.os.link
        competing = b"competing-different"
        try:
            plan = archive_store.migrate_plan(connection, self.identity)

            def racing_link(source, destination, *args, **kwargs):
                Path(destination).write_bytes(competing)
                return original_link(source, destination, *args, **kwargs)

            with mock.patch.object(archive_store.os, "link", side_effect=racing_link):
                result = archive_store.migrate_execute(connection, self.identity, plan)
            self.assertEqual(result["restored"], 0)
            self.assertEqual(result["failed"] + result["blocked"], 1)
            # Both sides survive: the competitor and the still-intact archive.
            self.assertEqual((self.source / "archived.png").read_bytes(), competing)
            archived_copy = self._archived_copy()
            self.assertTrue(archived_copy.is_file())
            self.assertEqual(archived_copy.read_bytes(), self.payloads["archived.png"])
            # The unique temporary file never leaks next to the destination.
            self.assertEqual(list(self.source.glob(".archived.png.*.partial")), [])
        finally:
            connection.close()

    def test_restore_reuses_an_identical_competing_file(self) -> None:
        import unittest.mock as mock

        self.archive(["archived.png"], category="document")
        connection, _ = self.connect()
        original_link = archive_store.os.link
        try:
            plan = archive_store.migrate_plan(connection, self.identity)

            def racing_link(source, destination, *args, **kwargs):
                Path(destination).write_bytes(self.payloads["archived.png"])
                return original_link(source, destination, *args, **kwargs)

            with mock.patch.object(archive_store.os, "link", side_effect=racing_link):
                result = archive_store.migrate_execute(connection, self.identity, plan)
            self.assertEqual(result["failed"], 0)
            self.assertEqual(result["restored"], 1)
            self.assertEqual(
                (self.source / "archived.png").read_bytes(), self.payloads["archived.png"]
            )
            # Identical content is reconciled, so only one copy remains.
            self.assertFalse(self._archived_copy().exists())
        finally:
            connection.close()

    def test_restore_falls_back_when_hardlinks_are_unavailable(self) -> None:
        import errno
        import unittest.mock as mock

        self.archive(["archived.png"], category="document")
        connection, _ = self.connect()

        def no_hardlink(*args, **kwargs):
            raise OSError(errno.EXDEV, "cross-device link")

        try:
            plan = archive_store.migrate_plan(connection, self.identity)
            with mock.patch.object(archive_store.os, "link", side_effect=no_hardlink):
                result = archive_store.migrate_execute(connection, self.identity, plan)
            self.assertEqual(result["failed"], 0)
            self.assertEqual(result["restored"], 1)
            self.assertEqual(
                (self.source / "archived.png").read_bytes(), self.payloads["archived.png"]
            )
            self.assertFalse(self._archived_copy().exists())
            self.assertEqual(list(self.source.glob(".archived.png.*.partial")), [])
        finally:
            connection.close()

    def test_restore_fallback_conflict_keeps_both_sides(self) -> None:
        import errno
        import unittest.mock as mock

        archive_path = self.root / "archive-direct" / "pic.png"
        archive_path.parent.mkdir(parents=True)
        archive_path.write_bytes(b"archived-direct-content")
        destination = self.source / "direct-pic.png"
        destination.write_bytes(b"competing-direct-content")

        def no_hardlink(*args, **kwargs):
            raise OSError(errno.EXDEV, "cross-device link")

        with mock.patch.object(archive_store.os, "link", side_effect=no_hardlink):
            with self.assertRaises(ValueError):
                archive_store._publish_restore(
                    archive_path, destination, digest(b"archived-direct-content")
                )
        self.assertEqual(destination.read_bytes(), b"competing-direct-content")
        self.assertTrue(archive_path.is_file())
        self.assertEqual(archive_path.read_bytes(), b"archived-direct-content")

    def test_migrate_plan_cli_defaults_without_batch(self) -> None:
        import contextlib
        import io

        self.archive(["archived.png"], category="document")
        original_argv = sys.argv
        sys.argv = [
            "archiver.py", "--database", str(self.database),
            "migrate-plan", "--source-identity", self.identity,
        ]
        captured = io.StringIO()
        try:
            with contextlib.redirect_stdout(captured):
                exit_code = archive_store.main()
        finally:
            sys.argv = original_argv
        self.assertEqual(exit_code, 0)
        self.assertIn('"total":1', captured.getvalue())


class OutputCopyTests(CatalogFixture):
    def test_album_plan_defaults_to_categorized_and_all_is_explicit(self) -> None:
        target = self.root / "output"
        target.mkdir()
        (target / "artwork.jpg").write_bytes(b"stale-different")
        connection, _ = self.connect()
        try:
            artwork = copier.plan_output(connection, self.identity, str(target), category="artwork")
            self.assertEqual(artwork["classification"], "categorized")
            self.assertEqual(artwork["total"], 1)
            self.assertEqual(artwork["counts"]["conflict"], 1)

            categorized = copier.plan_output(connection, self.identity, str(target), category="")
            self.assertEqual(categorized["total"], 3)
            self.assertEqual(categorized["counts"]["copy"], 2)
            self.assertEqual(categorized["counts"]["conflict"], 1)
            self.assertNotIn("pending.png", {item["relativePath"] for item in categorized["items"]})
            self.assertNotIn("model_pending.png", {item["relativePath"] for item in categorized["items"]})

            uncategorized = copier.plan_output(
                connection, self.identity, str(target), category="", classification="uncategorized",
            )
            self.assertEqual(uncategorized["total"], 4)
            self.assertNotIn("done.jpg", {item["relativePath"] for item in uncategorized["items"]})

            everything = copier.plan_output(
                connection, self.identity, str(target), category="", classification="all",
            )
            self.assertEqual(everything["total"], 7)
            self.assertEqual(everything["counts"]["copy"], 6)
            self.assertEqual(everything["counts"]["conflict"], 1)
        finally:
            connection.close()

    def test_manual_selection_may_include_uncategorized(self) -> None:
        target = self.root / "output-manual"
        connection, _ = self.connect()
        try:
            plan = copier.plan_output(
                connection, self.identity, str(target),
                sha256s=[digest(self.payloads["model_pending.png"])], scope="all",
            )
            self.assertEqual(plan["selection"], "manual")
            self.assertEqual(plan["total"], 1)
            self.assertEqual(plan["counts"]["copy"], 1)
        finally:
            connection.close()

    def test_output_plan_applies_both_safety_corrections_to_the_frozen_selection(self) -> None:
        target = self.root / "output-corrected-split"
        connection, _ = self.connect()
        try:
            source_id = catalog.get_source_id(connection, self.identity)

            def analysis(name, kind, result, rating=None):
                connection.execute(
                    """INSERT INTO specialized_analysis(
                         source_id, sha256, model_id, model_revision, preprocessing_version,
                         provider, status, rating, analyzed_at, analysis_kind,
                         result_schema_version, result_json
                       ) VALUES (?, ?, ?, 'test', 1, 'test', 'succeeded', ?, ?, ?, 1, ?)""",
                    (
                        source_id, digest(self.payloads[name]), f"{kind}-test", rating,
                        catalog.utc_now(), kind, json.dumps(result),
                    ),
                )

            analysis("done.jpg", "nsfw_image_classifier", {"nsfwScore": 0.60})
            analysis("done.jpg", "wd_tagger", {}, "general")
            analysis("artwork.jpg", "nsfw_image_classifier", {"nsfwScore": 0.40})
            analysis("artwork.jpg", "wd_tagger", {}, "questionable")
            connection.commit()

            default_sfw = copier.plan_output(
                connection, self.identity, str(target), classification="all", nsfw_level="sfw",
            )
            corrected_sfw = copier.plan_output(
                connection, self.identity, str(target), classification="all", nsfw_level="sfw",
                exclude_gray_false_positives=True, include_wd_missed_nsfw=True,
            )
            default_names = {item["relativePath"] for item in default_sfw["items"]}
            corrected_names = {item["relativePath"] for item in corrected_sfw["items"]}
            self.assertIn("artwork.jpg", default_names)
            self.assertNotIn("done.jpg", default_names)
            self.assertIn("done.jpg", corrected_names)
            self.assertNotIn("artwork.jpg", corrected_names)
            self.assertTrue(corrected_sfw["excludeGrayFalsePositives"])
            self.assertTrue(corrected_sfw["includeWdMissedNsfw"])
            self.assertNotEqual(default_sfw["planId"], corrected_sfw["planId"])
        finally:
            connection.close()

    def test_execute_copies_and_verifies_without_touching_source(self) -> None:
        target = self.root / "output-exec"
        connection, _ = self.connect()
        try:
            plan = copier.plan_output(connection, self.identity, str(target), category="photo")
            result = copier.execute_output(plan, connection)
            self.assertEqual(result["summary"]["failed"], 0)
            self.assertEqual(result["summary"]["copied"], 1)
            copied = target / "done.jpg"
            self.assertTrue(copied.is_file())
            self.assertEqual(copied.read_bytes(), self.payloads["done.jpg"])
            self.assertTrue((self.source / "done.jpg").is_file())
            manifest = copier.write_manifest(plan, result, target)
            self.assertTrue(manifest.is_file())
            self.assertEqual(json.loads(manifest.read_text(encoding="utf-8"))["execution"]["copied"], 1)
        finally:
            connection.close()

    def test_execute_resumes_and_skips_identical(self) -> None:
        target = self.root / "output-resume"
        connection, _ = self.connect()
        try:
            plan = copier.plan_output(connection, self.identity, str(target), category="photo")
            copier.execute_output(plan, connection)
            rerun = copier.execute_output(plan, connection)
            self.assertEqual(rerun["summary"]["copied"], 0)
            self.assertEqual(rerun["summary"]["skipped"], 1)
        finally:
            connection.close()

    def test_archived_content_can_be_output(self) -> None:
        self.archive(["archived.png"], category="document")
        target = self.root / "output-archived"
        connection, _ = self.connect()
        try:
            plan = copier.plan_output(
                connection, self.identity, str(target),
                sha256s=[digest(self.payloads["archived.png"])], scope="all",
            )
            self.assertEqual(plan["counts"]["copy"], 1)
            result = copier.execute_output(plan, connection)
            self.assertEqual(result["summary"]["copied"], 1)
            self.assertEqual((target / "archived.png").read_bytes(), self.payloads["archived.png"])
        finally:
            connection.close()

    def test_rejects_target_inside_source_and_archive_overlap(self) -> None:
        connection, _ = self.connect()
        try:
            with self.assertRaises(ValueError):
                copier.plan_output(connection, self.identity, str(self.source / "inside"))
            self.archive(["archived.png"], category="document")
            with self.assertRaises(ValueError):
                copier.plan_output(
                    connection, self.identity, str(self.root / "archive-document" / "nested")
                )
        finally:
            connection.close()

    @unittest.skipUnless(SYMLINKS_AVAILABLE, "symbolic links unavailable")
    def test_rejects_symlinked_target_ancestor(self) -> None:
        real = self.root / "real-output"
        real.mkdir()
        link = self.root / "link-output"
        link.symlink_to(real, target_is_directory=True)
        connection, _ = self.connect()
        try:
            with self.assertRaises(ValueError):
                copier.plan_output(connection, self.identity, str(link))
        finally:
            connection.close()

    @unittest.skipUnless(SYMLINKS_AVAILABLE, "symbolic links unavailable")
    def test_plan_marks_symlinked_destination_component_unsafe(self) -> None:
        target = self.root / "output-symlink"
        target.mkdir()
        decoy = self.root / "decoy-done.jpg"
        decoy.write_bytes(b"decoy")
        (target / "done.jpg").symlink_to(decoy)
        connection, _ = self.connect()
        try:
            plan = copier.plan_output(connection, self.identity, str(target), category="photo")
            actions = {item["relativePath"]: item["action"] for item in plan["items"]}
            self.assertEqual(actions["done.jpg"], "unsafe")
        finally:
            connection.close()

    def test_publish_refuses_to_overwrite_competing_file(self) -> None:
        import unittest.mock as mock

        target = self.root / "output-race"
        connection, _ = self.connect()
        original = copier.os.link
        try:
            plan = copier.plan_output(connection, self.identity, str(target), category="photo")
            competing = b"competing-different"

            def racing_link(source, destination, *args, **kwargs):
                Path(destination).write_bytes(competing)
                return original(source, destination, *args, **kwargs)

            with mock.patch.object(copier.os, "link", side_effect=racing_link):
                result = copier.execute_output(plan, connection)
            self.assertEqual(result["summary"]["failed"], 1)
            self.assertEqual(result["summary"]["copied"], 0)
            self.assertEqual((target / "done.jpg").read_bytes(), competing)
        finally:
            connection.close()

    def test_publish_reuses_identical_competing_file(self) -> None:
        import unittest.mock as mock

        target = self.root / "output-race-same"
        connection, _ = self.connect()
        original = copier.os.link
        try:
            plan = copier.plan_output(connection, self.identity, str(target), category="photo")

            def racing_link(source, destination, *args, **kwargs):
                Path(destination).write_bytes(self.payloads["done.jpg"])
                return original(source, destination, *args, **kwargs)

            with mock.patch.object(copier.os, "link", side_effect=racing_link):
                result = copier.execute_output(plan, connection)
            self.assertEqual(result["summary"]["failed"], 0)
            self.assertEqual(result["summary"]["skipped"], 1)
            self.assertEqual((target / "done.jpg").read_bytes(), self.payloads["done.jpg"])
        finally:
            connection.close()

    def test_manifest_names_do_not_collide_in_the_same_second(self) -> None:
        target = self.root / "output-manifest"
        connection, _ = self.connect()
        try:
            plan = copier.plan_output(connection, self.identity, str(target), category="photo")
            execution = copier.execute_output(plan, connection)
            first = copier.write_manifest(plan, execution, target)
            second = copier.write_manifest(plan, execution, target)
            self.assertNotEqual(first, second)
            self.assertTrue(first.is_file())
            self.assertTrue(second.is_file())
        finally:
            connection.close()


class OutputClassificationPaginationTests(unittest.TestCase):
    """More categorized items than one gallery page, mixed with uncategorized."""

    TOTAL = 240
    CATEGORIZED = 210

    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.source = self.root / "big-source"
        self.source.mkdir()
        self.database = self.root / "big.sqlite3"
        self.identity = "synthetic-pagination-source"
        for index in range(self.TOTAL):
            (self.source / f"item-{index:03d}.jpg").write_bytes(f"content-{index}".encode())
        catalog.command_scan(SimpleNamespace(
            database=str(self.database), source=str(self.source), source_identity=self.identity,
        ))
        connection, _ = catalog.connect_database(str(self.database))
        try:
            source_id = catalog.get_source_id(connection, self.identity)
            for index in range(self.TOTAL):
                sha256 = digest(f"content-{index}".encode())
                categorized = index < self.CATEGORIZED
                connection.execute(
                    """INSERT INTO organization_state(
                           source_id, sha256, category, status, basis, note, updated_at)
                       VALUES (?, ?, ?, ?, ?, NULL, ?)""",
                    (
                        source_id, sha256, "photo" if categorized else None,
                        "done" if categorized else "pending",
                        "manual" if categorized else None, catalog.utc_now(),
                    ),
                )
            connection.commit()
        finally:
            connection.close()

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def test_categorized_album_is_not_truncated_by_a_page(self) -> None:
        target = self.root / "big-output"
        connection, _ = catalog.connect_database(str(self.database))
        try:
            categorized = copier.plan_output(connection, self.identity, str(target), category="")
            self.assertEqual(categorized["total"], self.CATEGORIZED)
            self.assertTrue(all(item["category"] == "photo" for item in categorized["items"]))
            uncategorized = copier.plan_output(
                connection, self.identity, str(target), category="", classification="uncategorized",
            )
            self.assertEqual(uncategorized["total"], self.TOTAL - self.CATEGORIZED)
            everything = copier.plan_output(
                connection, self.identity, str(target), category="", classification="all",
            )
            self.assertEqual(everything["total"], self.TOTAL)
        finally:
            connection.close()


if __name__ == "__main__":
    unittest.main()
