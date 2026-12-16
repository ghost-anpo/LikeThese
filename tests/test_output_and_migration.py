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
from contextlib import closing
from unittest.mock import patch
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
from legacy_archive_fixture import seed_legacy_archive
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
        # Resolve only the fixture root. On macOS /var itself is a symlink.
        self.root = Path(self.temporary.name).resolve()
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
            return seed_legacy_archive(
                connection, self.identity, f"batch-{names[0]}",
                [digest(self.payloads[name]) for name in names],
                str(self.root / f"archive-{category}"), category=category,
            )
        finally:
            connection.close()


class OutputCopyTests(CatalogFixture):
    def test_safe_export_leaves_out_every_other_grade(self) -> None:
        self.enterContext(patch("plugins._data_directory", return_value=self.root))
        self.enterContext(patch("plugins.installed", return_value=True))
        connection, _ = self.connect()
        try:
            source_id = catalog.get_source_id(connection, self.identity)
            ratings = {
                "done.jpg": "safe", "pending.png": "suggestive", "deferred.jpg": "explicit",
                "artwork.jpg": "safe", "archived.png": "explicit", "model_pending_done.png": "explicit",
            }
            for name, rating in ratings.items():
                connection.execute(
                    """INSERT INTO specialized_analysis(
                         source_id, sha256, model_id, model_revision, preprocessing_version,
                         provider, status, rating, analyzed_at, analysis_kind,
                         result_schema_version, result_json
                       ) VALUES (?, ?, 'pp1618/Blue-Eye', 'test', 1, 'test', 'succeeded', ?, 'now',
                                 'nsfw_blue_eye_classifier', 1, '{}')""",
                    (source_id, digest(self.payloads[name]), rating),
                )
            connection.execute(
                "INSERT INTO manual_privacy_state(source_id, sha256, tag, basis, updated_at) VALUES (?, ?, 'nsfw', 'manual', 'now')",
                (source_id, digest(self.payloads["artwork.jpg"])),
            )
            connection.commit()

            def safe_names():
                plan = copier.plan_output(
                    connection, self.identity, str(self.root / "output-safe"),
                    classification="all", nsfw_level="safe",
                )
                return {item["relativePath"] for item in plan["items"]}

            with patch.object(copier.multimodel_insights, "unrated_visible", True):
                self.assertEqual(safe_names(), {"done.jpg", "model_pending.png"})
            with patch.object(copier.multimodel_insights, "unrated_visible", False):
                self.assertEqual(safe_names(), {"done.jpg"})
                selected = [digest(data) for data in self.payloads.values()]
                selected.extend(f"{i:064x}" for i in range(1277 - len(selected)))
                plan = copier.plan_output(
                    connection, self.identity, str(self.root / "output-safe"),
                    sha256s=selected, classification="all", nsfw_level="safe",
                )
                self.assertEqual([item["relativePath"] for item in plan["items"]], ["done.jpg"])
        finally:
            connection.close()

    def test_private_after_preview_stops_export(self):
        target = self.root / "export"
        sha = digest(self.payloads["done.jpg"])
        with closing(self.connect()[0]) as connection:
            with patch.object(copier.multimodel_insights, "unrated_visible", True):
                plan = copier.plan_output(connection, self.identity, str(target),
                                          sha256s=[sha], nsfw_level="safe")
                self.assertEqual(plan["readyCount"], 1)
                connection.execute(
                    """INSERT INTO manual_privacy_state(source_id, sha256, tag, basis, updated_at)
                       VALUES (?, ?, 'private_self', 'manual', 'now')""",
                    (catalog.get_source_id(connection, self.identity), sha),
                )
                with self.assertRaises(ValueError):
                    copier.execute_output(plan, connection)
                self.assertFalse(target.exists())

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

    def test_export_rechecks_other_libraries_before_copy(self):
        target = self.root / "other" / "export"
        with closing(self.connect()[0]) as connection:
            plan = copier.plan_output(connection, self.identity, str(target), category="photo")
            catalog.ensure_source(connection, "other", target.parent)
            with self.assertRaises(ValueError):
                copier.execute_output(plan, connection)
            self.assertFalse(target.exists())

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


if __name__ == "__main__":
    unittest.main()
