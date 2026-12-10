from __future__ import annotations

import hashlib
import importlib.util
import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "wsl"))
SPEC = importlib.util.spec_from_file_location(
    "image_library_diagnose_failures", ROOT / "wsl" / "diagnose_failures.py"
)
assert SPEC is not None and SPEC.loader is not None
diagnose_failures = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(diagnose_failures)


SCHEMA = """
CREATE TABLE sources (id INTEGER PRIMARY KEY, identity TEXT UNIQUE, linux_root TEXT);
CREATE TABLE assets (
    id INTEGER PRIMARY KEY, source_id INTEGER, relative_path TEXT, sha256 TEXT, state TEXT,
    classification_status TEXT, classification_error TEXT, model TEXT, model_version TEXT
);
CREATE TABLE model_profiles (
    profile_key TEXT PRIMARY KEY, analysis_kind TEXT, model_id TEXT,
    model_revision TEXT, enabled INTEGER,
    preprocessing_version INTEGER, result_schema_version INTEGER, registered_at TEXT
);
CREATE TABLE specialized_analysis (
    id INTEGER PRIMARY KEY, source_id INTEGER, sha256 TEXT, model_id TEXT,
    model_revision TEXT, provider TEXT, status TEXT, error TEXT, analysis_kind TEXT,
    preprocessing_version INTEGER, result_schema_version INTEGER
);
CREATE TABLE analysis_run_history (
    id INTEGER PRIMARY KEY, source_id INTEGER, sha256 TEXT, profile_key TEXT,
    status TEXT, error TEXT
);
"""


def file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class DiagnoseFailureTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.path = Path(self.temporary.name) / "catalog.sqlite3"
        connection = sqlite3.connect(self.path)
        connection.executescript(SCHEMA)
        connection.execute("PRAGMA user_version = 9")
        connection.execute(
            "INSERT INTO sources(id, identity, linux_root) VALUES (1, 'synthetic', '/src')"
        )
        connection.execute(
            "INSERT INTO model_profiles(profile_key, analysis_kind, model_id, model_revision, "
            "enabled, preprocessing_version, result_schema_version) "
            "VALUES ('wd:current', 'wd_tagger', 'wd-model', 'rev-current', 1, 1, 1)"
        )
        connection.execute(
            "INSERT INTO model_profiles(profile_key, analysis_kind, model_id, model_revision, "
            "enabled, preprocessing_version, result_schema_version) "
            "VALUES ('wd:old', 'wd_tagger', 'wd-model', 'rev-old', 0, 1, 1)"
        )
        # Active, base-classified content (specialized queues only reach these).
        for asset_id, sha in enumerate(("a" * 64, "c" * 64, "d" * 64), start=1):
            self._asset(connection, asset_id, sha, "active", "classified")
        # One missing asset with a failure row: must not be counted as current.
        self._asset(connection, 4, "b" * 64, "missing", "classified")
        # Current profile: one missing-file error, one decode error, one success.
        self._analysis(connection, "a" * 64, "error", "FileNotFoundError: /home/private/secret")
        self._analysis(connection, "c" * 64, "error", "ImageDecodeError: cannot identify image")
        self._analysis(connection, "d" * 64, "succeeded", None)
        # Historical failure of an old profile plus a historical success of same content.
        connection.execute(
            "INSERT INTO analysis_run_history(source_id, sha256, profile_key, status, error) "
            "VALUES (1, ?, 'wd:old', 'error', 'RuntimeError: old dtype cublas failure')",
            ("d" * 64,),
        )
        connection.execute(
            "INSERT INTO analysis_run_history(source_id, sha256, profile_key, status, error) "
            "VALUES (1, ?, 'wd:old', 'succeeded', NULL)",
            ("d" * 64,),
        )
        connection.commit()
        connection.close()
        self.before = file_sha256(self.path)
        self.before_version = self._user_version()

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def _asset(
        self, connection: sqlite3.Connection, asset_id: int, sha: str, state: str,
        classification_status: str, relative_path: str | None = None,
    ) -> None:
        connection.execute(
            "INSERT INTO assets(id, source_id, relative_path, sha256, state, classification_status) "
            "VALUES (?, 1, ?, ?, ?, ?)",
            (
                asset_id, relative_path or f"private/secret/photo-{asset_id}.jpg",
                sha, state, classification_status,
            ),
        )

    def _analysis(
        self, connection: sqlite3.Connection, sha: str, status: str, error: str | None,
        *, preprocessing_version: int = 1, result_schema_version: int = 1,
    ) -> None:
        connection.execute(
            "INSERT INTO specialized_analysis(source_id, sha256, model_id, model_revision, "
            "status, error, analysis_kind, preprocessing_version, result_schema_version) "
            "VALUES (1, ?, 'wd-model', 'rev-current', ?, ?, 'wd_tagger', ?, ?)",
            (sha, status, error, preprocessing_version, result_schema_version),
        )

    def _user_version(self) -> int:
        connection = sqlite3.connect(self.path)
        try:
            return int(connection.execute("PRAGMA user_version").fetchone()[0])
        finally:
            connection.close()

    def test_diagnosis_separates_current_and_historical(self) -> None:
        report = diagnose_failures.diagnose(str(self.path), "synthetic")
        self.assertTrue(report["found"])
        self.assertEqual(report["current"]["failures"], 2)
        self.assertEqual(report["current"]["succeeded"], 1)
        self.assertEqual(report["historical"]["failures"], 1)
        self.assertEqual(report["categories"][diagnose_failures.MISSING_FILE], 1)
        self.assertEqual(report["categories"][diagnose_failures.DECODE], 1)
        self.assertEqual(report["categories"][diagnose_failures.ENVIRONMENT], 1)

    def test_no_private_text_leaks_into_report(self) -> None:
        report = diagnose_failures.diagnose(str(self.path), "synthetic")
        text = json.dumps(report, ensure_ascii=False)
        self.assertNotIn("/home/private/secret", text)
        self.assertNotIn("private/secret/photo.jpg", text)
        self.assertNotIn("old dtype cublas failure", text)
        self.assertIn("FileNotFoundError", text)

    def test_report_is_read_only(self) -> None:
        diagnose_failures.diagnose(str(self.path), "synthetic", check_files=True)
        self.assertEqual(file_sha256(self.path), self.before)
        self.assertEqual(self._user_version(), self.before_version)

    def test_unknown_source_is_safe(self) -> None:
        report = diagnose_failures.diagnose(str(self.path), "missing-source")
        self.assertFalse(report["found"])
        self.assertEqual(report["current"]["failures"], 0)
        self.assertTrue(report["readOnly"])
        self.assertIn(diagnose_failures.INFERENCE, report["categoryLabels"])

    def test_general_classification_failures_are_current(self) -> None:
        connection = sqlite3.connect(self.path)
        connection.execute(
            "INSERT INTO assets(id, source_id, relative_path, sha256, state, "
            "classification_status, classification_error, model, model_version) "
            "VALUES (50, 1, 'private/secret/other.jpg', ?, 'active', 'error', "
            "'RuntimeError: inference shape mismatch', 'general-model', 'v1')",
            ("e" * 64,),
        )
        connection.commit()
        connection.close()
        report = diagnose_failures.diagnose(str(self.path), "synthetic")
        general = [
            profile for profile in report["current"]["profiles"]
            if profile["analysisKind"] == "general_vision_classifier"
        ]
        self.assertEqual(len(general), 1)
        self.assertEqual(general[0]["failures"], 1)
        self.assertEqual(general[0]["sample"][0]["sha256"], "e" * 64)
        self.assertEqual(general[0]["sample"][0]["category"], diagnose_failures.INFERENCE)
        self.assertEqual(report["current"]["failures"], 3)

    def test_sample_exposes_full_sha_but_no_private_paths(self) -> None:
        report = diagnose_failures.diagnose(str(self.path), "synthetic")
        current = next(
            profile for profile in report["current"]["profiles"]
            if profile["profileKey"] == "wd:current"
        )
        self.assertIn("a" * 64, {sample["sha256"] for sample in current["sample"]})
        self.assertNotIn("relative_path", json.dumps(report, ensure_ascii=False))

    def test_old_preprocessing_failure_is_not_current_after_new_success(self) -> None:
        connection = sqlite3.connect(self.path)
        self._asset(connection, 10, "f" * 64, "active", "classified")
        # Old preprocessing failure plus the new preprocessing success of the same content.
        self._analysis(connection, "f" * 64, "error", "RuntimeError: old preprocessing", preprocessing_version=0)
        self._analysis(connection, "f" * 64, "succeeded", None, preprocessing_version=1)
        connection.commit()
        connection.close()
        report = diagnose_failures.diagnose(str(self.path), "synthetic")
        current = next(
            profile for profile in report["current"]["profiles"]
            if profile["profileKey"] == "wd:current"
        )
        self.assertEqual(current["failures"], 2)  # a + c, not the superseded f
        self.assertEqual(report["current"]["failures"], 2)
        self.assertEqual(report["categories"].get(diagnose_failures.INFERENCE, 0), 0)

    def test_old_result_schema_failure_is_not_current(self) -> None:
        connection = sqlite3.connect(self.path)
        self._asset(connection, 11, "9" * 64, "active", "classified")
        self._analysis(connection, "9" * 64, "error", "RuntimeError: old schema", result_schema_version=0)
        connection.commit()
        connection.close()
        report = diagnose_failures.diagnose(str(self.path), "synthetic")
        current = next(
            profile for profile in report["current"]["profiles"]
            if profile["profileKey"] == "wd:current"
        )
        self.assertEqual(current["failures"], 2)

    def test_missing_and_unclassified_content_are_excluded(self) -> None:
        connection = sqlite3.connect(self.path)
        # Asset exists but is missing on disk.
        self._analysis(connection, "b" * 64, "error", "RuntimeError: inference failed")
        # Content never classified: no asset row at all.
        self._analysis(connection, "1" * 64, "error", "RuntimeError: inference failed")
        # Content exists but is not yet classified by the base classifier.
        self._asset(connection, 12, "2" * 64, "active", "pending")
        self._analysis(connection, "2" * 64, "error", "RuntimeError: inference failed")
        connection.commit()
        connection.close()
        report = diagnose_failures.diagnose(str(self.path), "synthetic")
        current = next(
            profile for profile in report["current"]["profiles"]
            if profile["profileKey"] == "wd:current"
        )
        self.assertEqual(current["failures"], 2)

    def test_same_sha_multiple_paths_counted_once(self) -> None:
        connection = sqlite3.connect(self.path)
        self._asset(connection, 13, "a" * 64, "active", "classified", "private/dup/a.jpg")
        self._asset(connection, 14, "a" * 64, "active", "classified", "private/dup/b.jpg")
        connection.commit()
        connection.close()
        report = diagnose_failures.diagnose(str(self.path), "synthetic")
        current = next(
            profile for profile in report["current"]["profiles"]
            if profile["profileKey"] == "wd:current"
        )
        self.assertEqual(current["failures"], 2)
        shas = [sample["sha256"] for sample in current["sample"]]
        self.assertEqual(shas.count("a" * 64), 1)

    def test_category_totals_cover_all_failures_beyond_sample(self) -> None:
        connection = sqlite3.connect(self.path)
        for index in range(25):
            sha = f"{index:064x}"
            self._asset(connection, 100 + index, sha, "active", "classified")
            self._analysis(connection, sha, "error", "RuntimeError: inference failed")
        connection.commit()
        connection.close()
        report = diagnose_failures.diagnose(str(self.path), "synthetic")
        current = next(
            profile for profile in report["current"]["profiles"]
            if profile["profileKey"] == "wd:current"
        )
        self.assertEqual(current["failures"], 27)  # 2 original + 25
        self.assertLessEqual(len(current["sample"]), 20)
        self.assertEqual(current["categoryCounts"][diagnose_failures.INFERENCE], 25)
        self.assertEqual(report["categories"][diagnose_failures.INFERENCE], 25)
        self.assertEqual(
            sum(report["categories"].values()),
            report["current"]["failures"] + report["historical"]["failures"],
        )


if __name__ == "__main__":
    unittest.main()
