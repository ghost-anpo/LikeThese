from __future__ import annotations

import hashlib
import importlib.util
import json
import sys
import tempfile
import threading
import time
import types
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from types import SimpleNamespace
from unittest import mock


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "wsl"))

CATALOG_SPEC = importlib.util.spec_from_file_location(
    "image_library_catalog_retry", ROOT / "wsl" / "catalog.py"
)
assert CATALOG_SPEC is not None and CATALOG_SPEC.loader is not None
catalog = importlib.util.module_from_spec(CATALOG_SPEC)
CATALOG_SPEC.loader.exec_module(catalog)
sys.modules["catalog"] = catalog

REVIEW_SPEC = importlib.util.spec_from_file_location(
    "image_library_review_retry", ROOT / "wsl" / "review_server.py"
)
assert REVIEW_SPEC is not None and REVIEW_SPEC.loader is not None
review_server = importlib.util.module_from_spec(REVIEW_SPEC)
REVIEW_SPEC.loader.exec_module(review_server)


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _load_wd_tagger():
    """Import the WD worker even when the model runtime is not installed.

    ``select_candidates`` is pure SQL over the catalog and never needs the
    inference runtime; the heavy dependencies are only referenced inside
    methods.  Stub any missing ``onnxruntime``/``PIL``/``numpy`` at import time
    so the real candidate query is still executed instead of being skipped.
    """
    stub_map = {}
    if importlib.util.find_spec("onnxruntime") is None:
        stub_map["onnxruntime"] = types.ModuleType("onnxruntime")
    if importlib.util.find_spec("PIL") is None:
        pil = types.ModuleType("PIL")
        pil.__path__ = []  # type: ignore[attr-defined]
        pil.Image = types.ModuleType("PIL.Image")
        pil.ImageOps = types.ModuleType("PIL.ImageOps")
        stub_map.update({"PIL": pil, "PIL.Image": pil.Image, "PIL.ImageOps": pil.ImageOps})
    if importlib.util.find_spec("numpy") is None:
        stub_map["numpy"] = types.ModuleType("numpy")
    spec = importlib.util.spec_from_file_location(
        "image_library_wd_tagger_retry", ROOT / "wsl" / "wd_tagger.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    with mock.patch.dict(sys.modules, stub_map):
        spec.loader.exec_module(module)
    return module


class RetryScopeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.source = self.root / "source"
        self.source.mkdir()
        self.database = self.root / "catalog.sqlite3"
        self.identity = "synthetic-retry-source"
        self.taxonomy = str(ROOT / "config" / "taxonomy.json")
        self.error_bytes = b"retry-error-photo"
        self.good_bytes = b"retry-success-photo"
        self.missing_bytes = b"retry-missing-photo"
        self.fresh_bytes = b"retry-unanalyzed-photo"
        (self.source / "error.jpg").write_bytes(self.error_bytes)
        (self.source / "good.jpg").write_bytes(self.good_bytes)
        (self.source / "missing.jpg").write_bytes(self.missing_bytes)
        (self.source / "fresh.jpg").write_bytes(self.fresh_bytes)
        catalog.command_scan(SimpleNamespace(
            database=str(self.database), source=str(self.source), source_identity=self.identity,
        ))
        for name in ("error.jpg", "good.jpg", "missing.jpg", "fresh.jpg"):
            self.classify(name)
        self.error_sha = digest(self.error_bytes)
        self.good_sha = digest(self.good_bytes)
        self.missing_sha = digest(self.missing_bytes)
        self.fresh_sha = digest(self.fresh_bytes)
        self._seed_failure(self.error_sha, "RuntimeError: inference failed")
        self._seed_failure(self.good_sha, "RuntimeError")  # superseded by a success below
        self._seed_failure(self.missing_sha, "FileNotFoundError")
        connection, _ = catalog.connect_database(str(self.database))
        try:
            source_id = connection.execute(
                "SELECT id FROM sources WHERE identity = ?", (self.identity,)
            ).fetchone()[0]
            connection.execute(
                """INSERT INTO specialized_analysis(
                       source_id, sha256, model_id, model_revision, preprocessing_version,
                       provider, status, analyzed_at, analysis_kind, result_schema_version)
                   VALUES (?, ?, 'wd-model', 'wd-rev', 1, 'CUDAExecutionProvider',
                       'succeeded', '2026-01-02T00:00:00Z', 'wd_tagger', 1)
                   ON CONFLICT(source_id, sha256, model_id, model_revision, preprocessing_version)
                   DO UPDATE SET status = 'succeeded', error = NULL, result_schema_version = 1""",
                (source_id, self.good_sha),
            )
            connection.commit()
        finally:
            connection.close()
        self.config = {
            "host": "127.0.0.1", "port": 0, "token": "retry-scope-token-0123456789abcdef",
            "legacyAssetsRoot": str(ROOT / "archive" / "review-ui-v1"),
            "previewRoot": str(self.root / "preview"),
            "database": str(self.database), "sourceIdentity": self.identity,
            "taxonomyPath": self.taxonomy, "windowsEntry": str(ROOT / "image-library.ps1"),
            "runtimeRoot": str(self.root / "runtime"), "libraryName": "retry",
        }
        self.application = review_server.ReviewApplication(self.config)

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def _seed_failure(self, sha256: str, error: str) -> None:
        connection, _ = catalog.connect_database(str(self.database))
        try:
            source_id = connection.execute(
                "SELECT id FROM sources WHERE identity = ?", (self.identity,)
            ).fetchone()[0]
            catalog.register_model_profile(
                connection, "wd:retry-current", "wd_tagger", "wd-model", "wd-rev", 1, 1, {},
            )
            connection.execute(
                """INSERT INTO specialized_analysis(
                       source_id, sha256, model_id, model_revision, preprocessing_version,
                       provider, status, analyzed_at, analysis_kind, result_schema_version, error)
                   VALUES (?, ?, 'wd-model', 'wd-rev', 1, 'CUDAExecutionProvider',
                       'error', '2026-01-01T00:00:00Z', 'wd_tagger', 1, ?)""",
                (source_id, sha256, error),
            )
            connection.commit()
        finally:
            connection.close()

    def classify(self, relative_path: str) -> None:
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

    def test_preview_excludes_old_errors_and_successes(self) -> None:
        preview = self.application.retry_preview("wd-tagger", {"classification": "uncategorized"})
        self.assertEqual(preview["retryable"], 1)
        self.assertEqual(preview["notRecommended"], 1)
        self.assertEqual(preview["total"], 2)
        self.assertEqual(preview["byCategory"][review_server.diagnose_failures.MISSING_FILE], 1)
        self.assertEqual(preview["byCategory"][review_server.diagnose_failures.INFERENCE], 1)

    def test_fingerprint_changes_when_scope_changes(self) -> None:
        first = self.application.retry_preview("wd-tagger", {"classification": "uncategorized"})
        second = self.application.retry_preview("wd-tagger", {"classification": "all"})
        self.assertNotEqual(first["fingerprint"], second["fingerprint"])

    def test_stale_preview_is_rejected_before_starting(self) -> None:
        preview = self.application.retry_preview("wd-tagger", {"classification": "uncategorized"})
        with mock.patch.object(self.application.tasks, "start") as start:
            with self.assertRaises(ValueError) as caught:
                self.application.start_retry(
                    "wd-tagger", {"classification": "uncategorized"}, "stale-fingerprint",
                )
            self.assertIn("过期", str(caught.exception))
            start.assert_not_called()
        self.assertTrue(preview["fingerprint"])

    def test_safe_parameters_drop_arbitrary_sha_and_path(self) -> None:
        safe = review_server.ReviewApplication._retry_safe_parameters({
            "sha256": "a" * 64, "path": "private/secret.jpg", "album": "旅行",
            "classification": "uncategorized", "batchId": 7, "itemIds": [1, 2],
        })
        self.assertEqual(safe, {"album": "旅行", "classification": "uncategorized"})

    def test_start_retry_uses_whitelist_and_calls_trusted_plan(self) -> None:
        preview = self.application.retry_preview("wd-tagger", {"classification": "uncategorized"})
        with mock.patch.object(
            self.application.tasks, "start_retry_plan", return_value={"status": "running"}
        ) as start:
            self.application.start_retry(
                "wd-tagger", {"classification": "uncategorized", "sha256": "b" * 64},
                preview["fingerprint"],
            )
            start.assert_called_once()
            task, parameters, shas = start.call_args.args
            self.assertEqual(task, "wd-tagger")
            self.assertNotIn("sha256", parameters)
            self.assertNotIn("_retryShaFile", parameters)
            self.assertEqual(parameters["limit"], 1)
            self.assertEqual(list(shas), [self.error_sha])
        # A busy process lock is surfaced instead of silently queueing.
        with mock.patch.object(
            self.application.tasks, "start_retry_plan",
            side_effect=ValueError("已有任务正在运行"),
        ):
            with self.assertRaises(ValueError):
                self.application.start_retry(
                    "wd-tagger", {"classification": "uncategorized"}, preview["fingerprint"],
                )

    def test_public_start_rejects_internal_parameters(self) -> None:
        """A forged internal control field must fail closed, not reach _command."""
        with self.assertRaises(ValueError) as caught:
            self.application.tasks.start(
                "wd-tagger",
                {"classification": "uncategorized", "_retryShaFile": "/etc/passwd"},
            )
        self.assertIn("内部字段", str(caught.exception))
        # Even an unknown underscore key is reserved, not silently ignored.
        with self.assertRaises(ValueError):
            self.application.tasks.start("wd-tagger", {"_internal": "x"})

    def test_http_jobs_rejects_internal_parameters(self) -> None:
        """End-to-end: an authenticated POST /api/jobs cannot forge internal fields."""
        thread = threading.Thread(target=self.application.run, daemon=True)
        thread.start()
        try:
            deadline = time.time() + 5
            while self.application.server is None and time.time() < deadline:
                time.sleep(0.02)
            self.assertIsNotNone(self.application.server, "server did not start")
            port = int(self.application.server.server_address[1])
            payload = json.dumps({
                "name": "scan", "parameters": {"_retryShaFile": "/etc/passwd"},
            }).encode("utf-8")
            request = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/jobs", data=payload, method="POST",
                headers={
                    "Content-Type": "application/json",
                    "X-Review-Token": self.application.token,
                },
            )
            with self.assertRaises(urllib.error.HTTPError) as caught:
                urllib.request.urlopen(request, timeout=10)
            self.assertEqual(caught.exception.code, 400)
            body = json.loads(caught.exception.read().decode("utf-8"))
            self.assertIn("内部字段", body["error"])
        finally:
            if self.application.server is not None:
                self.application.server.shutdown()
            thread.join(timeout=5)

    def test_start_retry_plan_rejects_arbitrary_shas(self) -> None:
        safe = {"classification": "uncategorized"}
        with self.assertRaises(ValueError):
            self.application.tasks.start_retry_plan("wd-tagger", safe, ["not-a-sha"])
        with self.assertRaises(ValueError):
            self.application.tasks.start_retry_plan("wd-tagger", safe, [])
        with self.assertRaises(ValueError):
            self.application.tasks.start_retry_plan("wd-tagger", dict(safe, _retryShaFile="x"), [self.error_sha])

    def test_retry_plans_are_content_addressed_and_isolated(self) -> None:
        """Default and risky selections must never share one plan file."""
        manager = self.application.tasks
        with manager.lock:
            default_plan = manager._write_retry_plan_locked([self.error_sha])
            risky_plan = manager._write_retry_plan_locked([self.error_sha, self.missing_sha])
        self.assertNotEqual(default_plan, risky_plan)
        self.assertEqual(default_plan.read_text(encoding="utf-8").split(), [self.error_sha])
        self.assertEqual(
            sorted(risky_plan.read_text(encoding="utf-8").split()),
            sorted([self.error_sha, self.missing_sha]),
        )
        # Rewriting the identical selection is idempotent (same content key).
        with manager.lock:
            again = manager._write_retry_plan_locked([self.error_sha])
        self.assertEqual(again, default_plan)

    def test_command_consumes_only_server_retry_plan(self) -> None:
        """The worker gets ``--only-failed-file`` from the plan argument only."""
        manager = self.application.tasks
        manager.specialized_models = {review_server.WD_MODEL_KEY: {
            "key": review_server.WD_MODEL_KEY, "installed": True,
            "modelDir": str(self.root / "wd-model"), "python": str(self.root / "wd-python"),
        }}
        with manager.lock:
            plan = manager._write_retry_plan_locked([self.error_sha])
            command = manager._command(
                "wd-tagger", {"classification": "uncategorized"}, plan,
            )
        self.assertIn("--only-failed-file", command)
        self.assertEqual(command[command.index("--only-failed-file") + 1], str(plan))
        # Without a plan argument the internal flag never appears.
        plain = manager._command("wd-tagger", {"classification": "uncategorized"})
        self.assertNotIn("--only-failed-file", plain)

    def test_preview_exposes_exact_current_failure_set(self) -> None:
        preview = self.application.retry_preview("wd-tagger", {"classification": "uncategorized"})
        self.assertEqual(preview["retryableShas"], [self.error_sha])
        self.assertEqual(preview["riskyShas"], [self.missing_sha])
        self.assertNotIn(self.fresh_sha, preview["retryableShas"] + preview["riskyShas"])
        self.assertNotIn(self.good_sha, preview["retryableShas"] + preview["riskyShas"])
        self.assertFalse(preview["truncated"])
        self.assertTrue(preview["executable"])

    def test_fingerprint_locks_set_not_only_counts(self) -> None:
        first = self.application.retry_preview("wd-tagger", {"classification": "uncategorized"})
        connection, _ = catalog.connect_database(str(self.database))
        try:
            source_id = connection.execute(
                "SELECT id FROM sources WHERE identity = ?", (self.identity,)
            ).fetchone()[0]
            connection.execute(
                "DELETE FROM specialized_analysis WHERE source_id = ? AND sha256 = ?",
                (source_id, self.error_sha),
            )
            connection.execute(
                """INSERT INTO specialized_analysis(
                       source_id, sha256, model_id, model_revision, preprocessing_version,
                       provider, status, analyzed_at, analysis_kind, result_schema_version, error)
                   VALUES (?, ?, 'wd-model', 'wd-rev', 1, 'CUDAExecutionProvider',
                       'error', '2026-01-03T00:00:00Z', 'wd_tagger', 1, 'RuntimeError: other')""",
                (source_id, self.fresh_sha),
            )
            connection.commit()
        finally:
            connection.close()
        second = self.application.retry_preview("wd-tagger", {"classification": "uncategorized"})
        self.assertEqual(second["retryable"], first["retryable"])
        self.assertEqual(second["retryableShas"], [self.fresh_sha])
        self.assertNotEqual(first["fingerprint"], second["fingerprint"])

    def test_start_retry_includes_risky_only_when_selected(self) -> None:
        preview = self.application.retry_preview("wd-tagger", {"classification": "uncategorized"})
        with mock.patch.object(
            self.application.tasks, "start_retry_plan", return_value={"status": "running"}
        ) as start:
            self.application.start_retry(
                "wd-tagger", {"classification": "uncategorized"}, preview["fingerprint"],
                include_risky=True,
            )
            _, parameters, shas = start.call_args.args
            self.assertEqual(set(shas), {self.error_sha, self.missing_sha})
            self.assertEqual(parameters["limit"], 2)

    def test_non_exact_task_retry_is_refused(self) -> None:
        preview = self.application.retry_preview("text-scan", {"classification": "uncategorized"})
        self.assertFalse(preview["executable"])
        with mock.patch.object(self.application.tasks, "start_retry_plan", return_value={}) as start:
            with self.assertRaises(ValueError):
                self.application.start_retry(
                    "text-scan", {"classification": "uncategorized"}, preview["fingerprint"],
                )
            start.assert_not_called()

    def test_worker_candidate_query_matches_preview(self) -> None:
        """Run the real WD worker candidate SQL against the previewed plan file."""
        wd_tagger = _load_wd_tagger()

        preview = self.application.retry_preview("wd-tagger", {"classification": "uncategorized"})
        plan = Path(self.root / "runtime" / "retry-plans" / f"{preview['fingerprint']}.sha256")
        plan.write_text("\n".join(preview["retryableShas"]) + "\n", encoding="utf-8")
        arguments = SimpleNamespace(
            sha256=None, only_failed_file=str(plan), scope="active", classification="uncategorized",
            album="", extension="", random=False, limit=100, force=False, all_content=True,
        )
        connection, _ = catalog.connect_database(str(self.database))
        try:
            source_id = connection.execute(
                "SELECT id FROM sources WHERE identity = ?", (self.identity,)
            ).fetchone()[0]
            rows = wd_tagger.select_candidates(connection, source_id, arguments)
        finally:
            connection.close()
        self.assertEqual(
            {str(row["sha256"]) for row in rows}, set(preview["retryableShas"]),
        )

    def test_general_classification_error_is_retryable(self) -> None:
        connection, _ = catalog.connect_database(str(self.database))
        try:
            source_id = connection.execute(
                "SELECT id FROM sources WHERE identity = ?", (self.identity,)
            ).fetchone()[0]
            connection.execute(
                "UPDATE assets SET classification_status = 'error', "
                "classification_error = 'RuntimeError: inference failed' WHERE sha256 = ?",
                (self.error_sha,),
            )
            connection.commit()
        finally:
            connection.close()
        preview = self.application.retry_preview("retry", {"classification": "uncategorized"})
        general = next(
            item for item in preview["byKind"]
            if item["analysisKind"] == "general_vision_classifier"
        )
        self.assertEqual(general["retryable"], 1)

    def test_unknown_or_non_retry_task_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            self.application.retry_preview("scan", {})
        with self.assertRaises(ValueError):
            self.application.retry_preview("wd-tagger", {"album": "未注册相册"})


if __name__ == "__main__":
    unittest.main()
