from __future__ import annotations

import hashlib
import importlib.util
import json
import sqlite3
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "wsl"))

CATALOG_SPEC = importlib.util.spec_from_file_location(
    "image_library_catalog_similar", ROOT / "wsl" / "catalog.py"
)
assert CATALOG_SPEC is not None and CATALOG_SPEC.loader is not None
catalog = importlib.util.module_from_spec(CATALOG_SPEC)
CATALOG_SPEC.loader.exec_module(catalog)
sys.modules["catalog"] = catalog

REVIEW_SPEC = importlib.util.spec_from_file_location(
    "image_library_review_similar", ROOT / "wsl" / "review_server.py"
)
assert REVIEW_SPEC is not None and REVIEW_SPEC.loader is not None
review_server = importlib.util.module_from_spec(REVIEW_SPEC)
REVIEW_SPEC.loader.exec_module(review_server)


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class SimilarCandidateTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.source = self.root / "source"
        (self.source / "albumX").mkdir(parents=True)
        self.database = self.root / "catalog.sqlite3"
        self.identity = "synthetic-similar-source"
        self.payloads = {
            "target.jpg": b"similar-target",
            "target-dup.jpg": b"similar-target",
            "near.jpg": b"similar-near",
            "boundary.jpg": b"similar-boundary",
            "far.jpg": b"similar-far",
            "missing.jpg": b"similar-missing",
        }
        for name, payload in self.payloads.items():
            (self.source / name).write_bytes(payload)
        (self.source / "albumX" / "outsider.jpg").write_bytes(b"similar-outsider")
        catalog.command_scan(SimpleNamespace(
            database=str(self.database), source=str(self.source), source_identity=self.identity,
        ))
        for name in (*self.payloads, "albumX/outsider.jpg"):
            self._classify(name)
        self.source_id = self._source_id()
        self.target_sha = digest(self.payloads["target.jpg"])
        self.near_sha = digest(self.payloads["near.jpg"])
        self.boundary_sha = digest(self.payloads["boundary.jpg"])
        self.far_sha = digest(self.payloads["far.jpg"])
        self.missing_sha = digest(self.payloads["missing.jpg"])
        self.outsider_sha = digest(b"similar-outsider")
        self._hash(self.target_sha, 0)
        self._hash(self.near_sha, 0b1)
        self._hash(self.boundary_sha, 0b111111)
        self._hash(self.far_sha, 0b11111111)
        self._hash(self.outsider_sha, 0b111111)
        self.store = review_server.ReviewStore(
            str(self.database), self.identity, str(ROOT / "config" / "taxonomy.json"),
        )

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def _source_id(self) -> int:
        connection = sqlite3.connect(self.database)
        try:
            return int(connection.execute(
                "SELECT id FROM sources WHERE identity = ?", (self.identity,),
            ).fetchone()[0])
        finally:
            connection.close()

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

    def _hash(self, sha: str, value: int) -> None:
        connection = sqlite3.connect(self.database)
        try:
            connection.execute(
                "INSERT OR REPLACE INTO perceptual_hashes("
                "source_id, sha256, algorithm, hash_bits, hash_hex, computed_at) "
                "VALUES (?, ?, 'dhash64', 64, ?, '2026-01-01T00:00:00Z')",
                (self.source_id, sha, f"{value:016x}"),
            )
            connection.commit()
        finally:
            connection.close()

    def _run_id(self) -> int:
        connection = sqlite3.connect(self.database)
        try:
            return int(connection.execute(
                "SELECT id FROM scan_runs ORDER BY id DESC LIMIT 1"
            ).fetchone()[0])
        finally:
            connection.close()

    def _insert_asset(self, relative_path: str, sha256: str, *, status: str = "classified") -> None:
        connection = sqlite3.connect(self.database)
        try:
            connection.execute(
                "INSERT OR IGNORE INTO assets(source_id, relative_path, size_bytes, mtime_ns,"
                " sha256, extension, media_kind, classifier_supported, state, first_seen_at,"
                " last_seen_at, last_seen_run_id, classification_status) "
                "VALUES (?, ?, 42, 0, ?, '.jpg', 'image', 1, 'active',"
                " '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z', ?, ?)",
                (self.source_id, relative_path, sha256, self._run_id(), status),
            )
            connection.commit()
        finally:
            connection.close()

    def test_hide_unanalyzed_filters_candidates(self) -> None:
        pending = "8" * 64
        self._insert_asset("pending-similar.jpg", pending, status="pending")
        self._hash(pending, 0b11)
        with_pending = self.store.list_similar(self.target_sha, classification="all")
        self.assertIn(pending, {item["sha256"] for item in with_pending["candidates"]})
        hidden = self.store.list_similar(
            self.target_sha, classification="all", hide_unanalyzed=True,
        )
        self.assertNotIn(pending, {item["sha256"] for item in hidden["candidates"]})


if __name__ == "__main__":
    unittest.main()
