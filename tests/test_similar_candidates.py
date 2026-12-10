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

    def test_threshold_boundary_and_identical_separation(self) -> None:
        report = self.store.list_similar(self.target_sha, max_distance=6)
        self.assertTrue(report["ready"])
        candidates = {item["sha256"]: item["distance"] for item in report["candidates"]}
        self.assertEqual(candidates[self.near_sha], 1)
        self.assertEqual(candidates[self.boundary_sha], 6)
        self.assertNotIn(self.far_sha, candidates)
        self.assertEqual(report["missingHash"], 1)
        self.assertEqual(report["identical"], [{"sha256": self.target_sha, "path": "target.jpg"}])
        self.assertIn("不代表正确率", report["scoreNote"])

    def test_tighter_threshold_excludes_boundary(self) -> None:
        report = self.store.list_similar(self.target_sha, max_distance=1)
        candidates = {item["sha256"] for item in report["candidates"]}
        self.assertEqual(candidates, {self.near_sha})

    def test_album_scope_limits_candidates(self) -> None:
        report = self.store.list_similar(self.target_sha, album="albumX", max_distance=6)
        candidates = {item["sha256"] for item in report["candidates"]}
        self.assertEqual(candidates, {self.outsider_sha})

    def test_missing_hash_is_reported_not_analyzed(self) -> None:
        report = self.store.list_similar(self.missing_sha)
        self.assertFalse(report["ready"])
        self.assertTrue(report["candidates"] == [])
        self.assertIn("hash-scan", report["reason"])

    def test_never_runs_model_or_hashes_originals(self) -> None:
        with mock.patch.object(
            review_server.perceptual_hash, "difference_hash",
            side_effect=AssertionError("must not hash originals"),
        ):
            report = self.store.list_similar(self.target_sha)
        self.assertTrue(report["ready"])

    def test_invalid_inputs_are_rejected(self) -> None:
        with self.assertRaises(ValueError):
            self.store.list_similar("not-a-sha")
        with self.assertRaises(ValueError):
            self.store.list_similar(self.target_sha, max_distance=99)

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

    def test_same_sha_missing_hash_still_reports_identical_paths(self) -> None:
        sha = "7" * 64
        self._insert_asset("dup-root.jpg", sha)
        self._insert_asset("albumX/dup-album.jpg", sha)
        report = self.store.list_similar(sha)
        self.assertFalse(report["ready"])
        self.assertEqual(set(report["paths"]), {"dup-root.jpg", "albumX/dup-album.jpg"})
        # Sibling paths of the identical content are still reported without a hash.
        self.assertEqual(report["identical"], [{"sha256": sha, "path": "dup-root.jpg"}])
        self.assertIn("hash-scan", report["reason"])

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

    def test_album_scope_matches_content_with_path_inside_album(self) -> None:
        cross = "6" * 64
        # Representative asset is the root path; a second path lives in albumX.
        self._insert_asset("cross-root.jpg", cross)
        self._insert_asset("albumX/cross-album.jpg", cross)
        self._hash(cross, 0b11)
        report = self.store.list_similar(self.target_sha, album="albumX", max_distance=6)
        shas = {item["sha256"] for item in report["candidates"]}
        self.assertIn(cross, shas)
        entry = next(item for item in report["candidates"] if item["sha256"] == cross)
        self.assertIn("albumX/cross-album.jpg", entry["paths"])

    def test_ten_thousand_scan_is_bounded(self) -> None:
        run_id = self._run_id()
        connection = sqlite3.connect(self.database)
        try:
            assets = []
            hashes = []
            for index in range(10000):
                sha = f"{index:064x}"
                assets.append((
                    self.source_id, f"bulk/{index:05d}.jpg", 1, 0, sha, ".jpg", "image", 1,
                    "active", "2026-01-01T00:00:00Z", "2026-01-01T00:00:00Z", run_id, "classified",
                ))
                hashes.append((self.source_id, sha, "dhash64", 64, f"{index:016x}",
                               "2026-01-01T00:00:00Z"))
            connection.executemany(
                "INSERT INTO assets(source_id, relative_path, size_bytes, mtime_ns, sha256,"
                " extension, media_kind, classifier_supported, state, first_seen_at, last_seen_at,"
                " last_seen_run_id, classification_status) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", assets,
            )
            connection.executemany(
                "INSERT OR REPLACE INTO perceptual_hashes(source_id, sha256, algorithm,"
                " hash_bits, hash_hex, computed_at) VALUES (?, ?, ?, ?, ?, ?)", hashes,
            )
            connection.commit()
        finally:
            connection.close()
        statements: list[str] = []
        real_connect = review_server.ReviewStore.connect

        def traced(store_self: object) -> sqlite3.Connection:
            connection = real_connect(store_self)
            connection.set_trace_callback(lambda sql: statements.append(sql))
            return connection

        with mock.patch.object(review_server.ReviewStore, "connect", traced):
            started = time.perf_counter()
            report = self.store.list_similar(self.target_sha, classification="all")
            elapsed = time.perf_counter() - started
        self.assertTrue(report["scanTruncated"])
        self.assertEqual(report["scanned"], review_server.SIMILAR_SCAN_BUDGET)
        self.assertLessEqual(len(report["candidates"]), report["limit"])
        self.assertLessEqual(len(statements), 14)
        self.assertLess(elapsed, 3.0)


if __name__ == "__main__":
    unittest.main()
