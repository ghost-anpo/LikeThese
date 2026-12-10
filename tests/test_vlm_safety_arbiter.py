from __future__ import annotations

import base64
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock, patch
from urllib.error import HTTPError

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "wsl"))

import catalog
import copier
import hq_cache
import multimodel_insights
import review_server
import vlm_safety_arbiter as arbiter


class VlmSafetyArbiterTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = self.root / "source"
        self.source.mkdir()
        self.database = self.root / "catalog.sqlite3"
        self.db, _ = catalog.connect_database(str(self.database))
        self.addCleanup(self.db.close)
        self.db.execute("INSERT INTO sources VALUES (1, 'synthetic', ?, '2026-01-01', NULL)", (str(self.source),))
        self.db.execute(
            """
            INSERT INTO scan_runs(id, source_id, started_at, status)
            VALUES (1, 1, '2026-01-01', 'complete')
            """
        )

    @staticmethod
    def sha(number: int) -> str:
        return f"{number:064x}"

    def asset(self, number: int, path: str, *, state: str = "active", sha: str | None = None) -> None:
        self.db.execute(
            """
            INSERT INTO assets(
                id, source_id, relative_path, size_bytes, mtime_ns, sha256, extension,
                media_kind, classifier_supported, state, first_seen_at, last_seen_at,
                last_seen_run_id, classification_status
            ) VALUES (?, 1, ?, 10, 0, ?, '.jpg', 'image', 1, ?, '2026-01-01', '2026-01-01', 1, 'pending')
            """,
            (number, path, sha or self.sha(number), state),
        )

    def analysis(
        self, number: int, kind: str, *, rating: str | None = None,
        result: dict | None = None, status: str = "succeeded", model: str | None = None,
    ) -> None:
        self.db.execute(
            """
            INSERT INTO specialized_analysis(
                source_id, sha256, analysis_kind, model_id, model_revision, preprocessing_version,
                provider, status, rating, result_json, analyzed_at
            ) VALUES (1, ?, ?, ?, 'test', 1, 'test', ?, ?, ?, '2026-01-01')
            """,
            (self.sha(number), kind, model or kind, status, rating, json.dumps(result)),
        )

    def dispute_fixture(self) -> None:
        for number, path, score in (
            (1, "z-missed.jpg", 0.49), (2, "b-only.jpg", 0.50),
            (3, "a-wd.jpg", 0.10), (4, "c-agree.jpg", 0.80),
            (5, "d-missing.jpg", 0.20),
        ):
            self.asset(number, path, state="missing" if number == 5 else "active")
            self.analysis(number, "nsfw_image_classifier", result={"nsfwScore": score})
        self.asset(6, "copy-missed.jpg", sha=self.sha(1))
        self.analysis(1, "nsfw_blue_eye_classifier", rating="suggestive")
        self.analysis(1, "wd_tagger", rating="questionable")
        self.analysis(2, "nsfw_blue_eye_classifier", result={"label": "safe"})
        self.analysis(3, "wd_tagger", rating="explicit")
        self.analysis(4, "nsfw_blue_eye_classifier", rating="explicit")
        self.analysis(5, "nsfw_blue_eye_classifier", rating="explicit")

    def test_candidate_priorities_modes_deduplication_and_model_specific_resume(self) -> None:
        self.dispute_fixture()

        def selected(**kwargs):
            return [row["sha256"] for row in arbiter.select_candidates(self.db, 1, **kwargs)]

        self.assertEqual(selected(limit=2), [self.sha(1), self.sha(2)])
        self.assertEqual(selected(dispute_mode="marqo_missed"), [self.sha(1), self.sha(3)])
        self.assertEqual(selected(dispute_mode="marqo_only"), [self.sha(2)])
        self.assertCountEqual(selected(dispute_mode="all"), [self.sha(n) for n in range(1, 5)])
        self.analysis(1, arbiter.ANALYSIS_KIND, rating="explicit", model=arbiter.DEFAULT_MODEL)
        self.analysis(2, arbiter.ANALYSIS_KIND, rating="safe", model="other-model")
        self.analysis(3, arbiter.ANALYSIS_KIND, status="error", model=arbiter.DEFAULT_MODEL)
        self.assertEqual(selected(), [self.sha(2), self.sha(3)])
        self.assertEqual(selected(force=True), [self.sha(1), self.sha(2), self.sha(3)])

    def test_high_value_dispute_priorities_and_gray_zone_exclusion(self) -> None:
        self.dispute_fixture()
        self.analysis(1, "nsfw_blue_eye_classifier", rating="explicit", model="newer-blue-eye")
        for number, score in ((7, 0.75), (8, 0.60)):
            self.asset(number, f"conflict-{number}.jpg")
            self.analysis(number, "nsfw_image_classifier", result={"nsfwScore": score})
            self.analysis(number, "nsfw_blue_eye_classifier", rating="safe")
            self.analysis(number, "wd_tagger", rating="general")
        high_value = arbiter.select_candidates(self.db, 1, dispute_mode="high_value")
        disputed = arbiter.select_candidates(self.db, 1, dispute_mode="disputed")
        self.assertEqual(
            [(row["sha256"], row["priority"]) for row in high_value],
            [(self.sha(1), 1), (self.sha(7), 2), (self.sha(3), 3)],
        )
        self.assertIn(self.sha(8), [row["sha256"] for row in disputed])

    def test_task_whitelist_passes_high_value_to_cli(self) -> None:
        manager = review_server.TaskManager({
            "windowsEntry": "image-library.ps1", "runtimeRoot": str(self.root / "runtime"),
            "database": str(self.database), "sourceIdentity": "synthetic", "albums": [],
        })
        command = manager._command(arbiter.TASK, {"disputeMode": "high_value"})
        self.assertEqual(command[command.index("--dispute-mode") + 1], "high_value")

    def test_parse_reasoning_fences_and_validation(self) -> None:
        raw = self.verdict("suggestive", confidence=1.4, reason="说明" * 40)
        result = arbiter.parse_response(f"<think>内部推理</think>\n```json\n{json.dumps(raw)}\n```")
        self.assertEqual(result, {
            "verdict": "suggestive", "isNsfw": True, "confidence": 1.0,
            "contentKind": "photo", "reason": "说明" * 30, "tags": ["vlm_arbiter:suggestive"],
        })
        self.assertEqual(arbiter.parse_response(json.dumps(self.verdict("safe", confidence=-1)))["confidence"], 0)
        for invalid in ("unknown", [], None):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                arbiter.parse_response(json.dumps(self.verdict(invalid)))

    @staticmethod
    def verdict(verdict: str, confidence: float = 0.92, reason: str = "普通生活照") -> dict:
        return {"verdict": verdict, "confidence": confidence, "contentKind": "photo", "reason": reason}

    def test_mocked_chat_uses_hq_cache_and_upserts_committed_results(self) -> None:
        self.asset(1, "missing-original.jpg")
        self.db.commit()
        cache_root = self.root / "cache"
        cached = hq_cache.hq_cache_path(self.sha(1), cache_root)
        cached.parent.mkdir(parents=True)
        Image.new("RGB", (1280, 640), "navy").save(cached)
        args = SimpleNamespace(
            database=str(self.database), source_identity="synthetic", model=arbiter.DEFAULT_MODEL,
            dispute_mode="all", limit=1, force=False, scope="active", classification="all",
            preview_root="", ollama_uri=arbiter.DEFAULT_OLLAMA_URI, timeout=9, only_failed_file=None,
            max_side=arbiter.DEFAULT_MAX_SIDE,
        )

        def respond(request, *, timeout):
            self.assertEqual(request.full_url, f"{args.ollama_uri}/api/chat")
            self.assertEqual(timeout, 9)
            payload = json.loads(request.data)
            self.assertEqual(payload["model"], arbiter.DEFAULT_MODEL)
            self.assertIs(payload["think"], False)
            self.assertIs(payload["stream"], False)
            self.assertEqual(payload["format"], arbiter.RESULT_FORMAT)
            self.assertEqual(payload["options"], {"temperature": 0, "num_ctx": 2048, "num_predict": 110})
            self.assertEqual(payload["keep_alive"], "10m")
            system, user = payload["messages"]
            self.assertEqual(system, {"role": "system", "content": arbiter.SYSTEM_PROMPT})
            self.assertEqual((user["role"], user["content"]), ("user", "请对这张图分级。"))
            encoded, = user["images"]
            with Image.open(io.BytesIO(base64.b64decode(encoded))) as image:
                self.assertEqual(image.size, (640, 320))
                self.assertEqual(image.format, "JPEG")
            return io.BytesIO(json.dumps({"message": {"content": json.dumps(self.verdict("safe"))}}).encode())

        with patch.object(hq_cache, "DEFAULT_CACHE_ROOT", cache_root), \
             patch.object(arbiter, "urlopen", side_effect=OSError("synthetic failure")):
            self.assertEqual(arbiter.command_analyze(args), 2)
        self.assertEqual(self.db.execute("SELECT status FROM specialized_analysis").fetchone()[0], "error")
        with patch.object(hq_cache, "DEFAULT_CACHE_ROOT", cache_root), \
             patch.object(arbiter, "urlopen", side_effect=respond) as request:
            self.assertEqual(arbiter.command_analyze(args), 0)
            self.assertEqual(arbiter.command_analyze(args), 0)
            request.assert_called_once()
        row, = self.db.execute("SELECT * FROM specialized_analysis").fetchall()
        self.assertEqual((row["status"], row["rating"], row["provider"]), ("succeeded", "safe", "Ollama-VLM"))
        self.assertFalse(json.loads(row["result_json"])["isNsfw"])

    def test_chat_fallback_when_think_is_unsupported(self) -> None:
        path = self.root / "small.jpg"
        Image.new("RGB", (50, 40)).save(path)
        unsupported = HTTPError("", 400, "Bad Request", {}, io.BytesIO(b"unknown field think"))
        content = "<think>内部推理</think>" + json.dumps(self.verdict("safe"))
        response = io.BytesIO(json.dumps({"message": {"content": content}}).encode())
        with patch.object(arbiter, "urlopen", side_effect=[unsupported, response]) as request:
            self.assertEqual(arbiter.analyze_image(path)["verdict"], "safe")
        self.assertIs(json.loads(request.call_args_list[0].args[0].data)["think"], False)
        self.assertNotIn("think", json.loads(request.call_args_list[1].args[0].data))

    def test_prefetch_preserves_order_and_interruption_keeps_committed_reviews(self) -> None:
        self.asset(1, "c.jpg")
        self.asset(2, "a.jpg")
        self.asset(3, "b.jpg")
        self.db.commit()
        first_request = Event()
        prefetched = Event()
        requests = []
        response = io.BytesIO(json.dumps({
            "message": {"content": json.dumps(self.verdict("safe"))},
        }).encode())
        argv = [
            "vlm_safety_arbiter.py", "--database", str(self.database),
            "--source-identity", "synthetic", "--dispute-mode", "all",
        ]

        def resolve(_connection, _source_id, root, row, _preview_root):
            return root / row["relative_path"]

        def encode(path, max_side):
            self.assertEqual(max_side, 640)
            if path.name == "b.jpg":
                self.assertTrue(first_request.wait(timeout=5))
                prefetched.set()
            return path.name

        def respond(request, *, timeout):
            encoded, = json.loads(request.data)["messages"][1]["images"]
            requests.append(encoded)
            if len(requests) == 1:
                first_request.set()
                self.assertTrue(prefetched.wait(timeout=5))
                return response
            raise KeyboardInterrupt

        with patch.object(sys, "argv", argv), patch.object(arbiter, "resolve_input", side_effect=resolve), \
             patch.object(arbiter, "encode_image", side_effect=encode), \
             patch.object(arbiter, "urlopen", side_effect=respond):
            self.assertEqual(arbiter.main(), 130)
        self.assertEqual(requests, ["a.jpg", "b.jpg"])
        rows = self.db.execute("SELECT sha256, status FROM specialized_analysis").fetchall()
        self.assertEqual([tuple(row) for row in rows], [(self.sha(2), "succeeded")])

    def test_retry_preview_limits_the_worker_to_failed_disputes(self) -> None:
        self.dispute_fixture()
        for number in (1, 4):
            arbiter.save_result(
                self.db, 1, self.sha(number), arbiter.DEFAULT_MODEL,
                result=None, error="synthetic failure",
            )
        self.db.commit()
        store = object.__new__(review_server.ReviewStore)
        store.database_path = self.database
        store.source_identity = "synthetic"
        preview = store.retry_counts(arbiter.TASK, {"disputeMode": "marqo_missed"})
        self.assertEqual(preview["retryableShas"], [self.sha(1)])
        selected = arbiter.select_candidates(
            self.db, 1, dispute_mode="marqo_missed", only_failed=set(preview["retryableShas"]), limit=5,
        )
        self.assertEqual([row["sha256"] for row in selected], [self.sha(1)])

    def test_insights_and_whitelisted_gallery_filters(self) -> None:
        self.dispute_fixture()
        self.analysis(1, arbiter.ANALYSIS_KIND, rating="explicit")
        self.analysis(2, arbiter.ANALYSIS_KIND, rating="safe")
        self.analysis(3, arbiter.ANALYSIS_KIND, status="error")
        self.analysis(4, arbiter.ANALYSIS_KIND, rating="suggestive")
        self.assertEqual(multimodel_insights.build_multimodel_insights(self.db, 1)["vlmArbiter"], {
            "covered": 3, "safe": 1, "suggestive": 1, "explicit": 1,
            "disputedTotal": 3, "disputedPending": 1,
        })
        for suffix, number in (("safe", 2), ("suggestive", 4), ("explicit", 1), ("pending", 3)):
            condition, params = multimodel_insights.cross_filter_sql(f"vlm_arbiter_{suffix}", 1)
            rows = self.db.execute(
                f"SELECT DISTINCT sha256 FROM assets a WHERE state = 'active' AND ({condition})", params,
            ).fetchall()
            self.assertEqual([row[0] for row in rows], [self.sha(number)])
        with self.assertRaises(ValueError):
            multimodel_insights.cross_filter_sql("vlm_arbiter_unknown", 1)

    def test_preferred_verdict_overrides_both_corrections_with_fallback(self) -> None:
        self.dispute_fixture()
        self.asset(7, "no-marqo.jpg")
        self.analysis(1, "wd_tagger", rating="questionable", model="second-wd")
        self.analysis(1, arbiter.ANALYSIS_KIND, rating="safe")
        self.analysis(2, "wd_tagger", rating="general")
        self.analysis(2, arbiter.ANALYSIS_KIND, rating="suggestive")
        self.analysis(3, arbiter.ANALYSIS_KIND, status="error")
        self.analysis(7, arbiter.ANALYSIS_KIND, rating="explicit")

        def plan(level, prefer):
            return copier.plan_output(
                self.db, "synthetic", str(self.root / "output"), classification="all",
                nsfw_level=level, exclude_gray_false_positives=True, include_wd_missed_nsfw=True,
                prefer_vlm_arbiter=prefer,
            )

        def shas(output):
            return {item["sha256"] for item in output["items"]}

        raw = plan("nsfw", False)
        preferred = plan("nsfw", True)
        self.assertEqual(shas(raw), {self.sha(1), self.sha(3), self.sha(4)})
        self.assertEqual(shas(preferred), {self.sha(2), self.sha(3), self.sha(4), self.sha(7)})
        self.assertEqual(shas(plan("sfw", True)), {self.sha(1)})
        self.assertTrue(preferred["preferVlmArbiter"])

    def test_execute_rejects_a_changed_frozen_output_rule(self) -> None:
        app = object.__new__(review_server.ReviewApplication)
        app.output_plan_root = self.root
        app.store = Mock()
        plan_id = self.sha(1)
        (self.root / f"{plan_id}.json").write_text(json.dumps({"preferVlmArbiter": True}))
        with self.assertRaisesRegex(ValueError, "纠正规则已变化"):
            app.execute_output(plan_id)
        app.store.execute_output.assert_not_called()

    def test_preflight_checks_the_installed_model_without_inference(self) -> None:
        tasks = SimpleNamespace(ollama_uri=arbiter.DEFAULT_OLLAMA_URI)
        checker = review_server.PreflightChecker(tasks)
        for models, state in (([], "missing"), ([{"model": arbiter.DEFAULT_MODEL}], "ok")):
            with patch.object(
                review_server, "urlopen", return_value=io.BytesIO(json.dumps({"models": models}).encode()),
            ) as call:
                check = checker._capability("vlm_arbiter")
            call.assert_called_once_with(f"{arbiter.DEFAULT_OLLAMA_URI}/api/tags", timeout=3)
            self.assertEqual(check["state"], state)
        with patch.object(review_server, "urlopen", side_effect=OSError):
            self.assertTrue(checker._capability("vlm_arbiter")["blocking"])


if __name__ == "__main__":
    unittest.main()
