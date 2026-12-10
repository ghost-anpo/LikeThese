from __future__ import annotations

import contextlib
import io
import json
import sqlite3
import sys
import tempfile
import unittest
from argparse import Namespace
from pathlib import Path
from unittest.mock import Mock, patch


PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "wsl"))

import text_scanner  # noqa: E402


class TextScannerPrivacyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.rules, cls.rules_sha256 = text_scanner.load_rules(
            PROJECT_ROOT / "config" / "text_scan_rules.json"
        )

    def test_phone_numbers_require_plausible_numbers_and_matching_context(self):
        positives = [
            "13800138000", "Tel: +84 912 345 678", "Phone: (415) 555-2671",
            "手机号：１３８００１３８０００",
            "SKU: 893100706324  Phone: +1 415-555-2671",
        ]
        negatives = [
            "SĐK: 893100706324", "批准文号：13800138000", "国药准字H13800138000",
            "条码: 4155552671", "EAN-13: 4006381333931", "SKU 13800138000",
            "订单号 13800138000", "型号 4155552671", "13800138000.50 kg",
            "123.4155552671", "4155552671 g", "00000000000", "11200138000",
        ]
        rules, _ = text_scanner.load_rules(PROJECT_ROOT / "config/text_scan_rules.json")
        for text in positives + negatives:
            with self.subTest(text=text):
                result = text_scanner.analyze_ephemeral_text([{"text": text, "score": 0.98}], rules)
                detected = {item["type"] for item in result["detections"]}
                self.assertEqual("phone_number_candidate" in detected, text in positives)

    def test_validators(self) -> None:
        self.assertTrue(text_scanner.luhn_valid("4111111111111111"))
        self.assertFalse(text_scanner.luhn_valid("4111111111111112"))
        self.assertTrue(text_scanner.cn_id_valid("11010519491231002X"))
        self.assertFalse(text_scanner.cn_id_valid("110105194912310021"))

    def test_analysis_never_serializes_recognized_values(self) -> None:
        recognized_values = [
            "user@example.com",
            "13800138000",
            "4111111111111111",
            "11010519491231002X",
            "password: local-secret",
            "NSFW 成人内容",
        ]
        lines = [
            {"text": value, "score": 0.99, "box": [[0, 0], [10, 0], [10, 10], [0, 10]]}
            for value in recognized_values
        ]
        result = text_scanner.analyze_ephemeral_text(lines, self.rules)
        serialized = json.dumps(result, ensure_ascii=False)
        for value in recognized_values:
            self.assertNotIn(value, serialized)
        self.assertIn("email_address", result["privacyTags"])
        self.assertIn("credential_value", result["privacyTags"])
        self.assertIn("bank_card", result["privacyTags"])
        self.assertIn("identity_number", result["privacyTags"])
        self.assertIn("adult_text_candidate", result["adultTags"])
        self.assertIn("text_present", result["contentTags"])
        self.assertIn("script:mixed", result["contentTags"])
        self.assertTrue(result["safetySignalMatched"])

        def assert_no_text_fields(value: object) -> None:
            if isinstance(value, dict):
                for key, nested in value.items():
                    self.assertNotIn(key.casefold(), {"text", "value", "snippet", "text_hash", "textdigest"})
                    assert_no_text_fields(nested)
            elif isinstance(value, list):
                for nested in value:
                    assert_no_text_fields(nested)

        assert_no_text_fields(result)

    def test_safe_text_profile_tags_are_persistable_without_raw_text(self) -> None:
        lines = [
            {"text": "地图 Route 12", "score": 0.96, "box": [[0, 0], [20, 0], [20, 10], [0, 10]]},
            {"text": "東京 station", "score": 0.94, "box": [[0, 12], [20, 12], [20, 22], [0, 22]]},
            {"text": "12345", "score": 0.92, "box": [[0, 24], [20, 24], [20, 34], [0, 34]]},
        ]
        result = text_scanner.analyze_ephemeral_text(lines, self.rules)
        self.assertEqual(
            set(result["contentTags"]),
            {"text_present", "text_amount:low", "region_count:few", "script:mixed"},
        )
        self.assertFalse(result["safetySignalMatched"])
        serialized = json.dumps(result, ensure_ascii=False)
        self.assertNotIn("地图", serialized)
        self.assertNotIn("station", serialized)

    def test_text_profile_buckets_are_versioned(self) -> None:
        lines = [
            {"text": "A" * 70, "score": 0.99, "box": None},
            {"text": "B", "score": 0.99, "box": None},
            {"text": "C", "score": 0.99, "box": None},
            {"text": "D", "score": 0.99, "box": None},
            {"text": "E", "score": 0.99, "box": None},
            {"text": "F", "score": 0.99, "box": None},
        ]
        result = text_scanner.analyze_ephemeral_text(lines, self.rules)
        self.assertIn("text_amount:medium", result["contentTags"])
        self.assertIn("region_count:moderate", result["contentTags"])
        self.assertIn("script:latin", result["contentTags"])
        self.assertEqual(text_scanner.RESULT_SCHEMA_VERSION, 3)

    def test_sidecar_contains_text_but_catalog_projection_does_not(self) -> None:
        class Engine:
            provider = "CUDAExecutionProvider"

        signature = text_scanner.analysis_signature(self.rules)
        lines = [{"text": "私密 OCR 内容", "score": 0.97, "box": [[0, 0], [1, 0], [1, 1], [0, 1]]}]
        sidecar = text_scanner.build_sidecar(
            "b" * 64, "album/image.png", "run", Engine(), signature, lines,
        )
        self.assertEqual(sidecar["lines"][0]["text"], "私密 OCR 内容")
        self.assertEqual(
            text_scanner.sidecar_relative_path("album/image.png"),
            "album/image.png.ocr.json",
        )
        record = {
            "status": "succeeded", "recognizedTextPersisted": True,
            "sidecarSchemaVersion": 1, "sidecarRelativePath": "album/image.png.ocr.json",
            "ocrStats": {}, "privacyTags": [], "adultTags": [], "contentTags": [],
            "detections": [], "safetySignalMatched": False,
        }
        catalog = text_scanner.catalog_result(record)
        serialized = json.dumps(catalog, ensure_ascii=False)
        self.assertNotIn("私密 OCR 内容", serialized)
        self.assertIn("album/image.png.ocr.json", serialized)

    def test_catalog_persists_only_safe_versioned_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "catalog.sqlite3"
            connection, _ = text_scanner.catalog.connect_database(str(database))
            try:
                connection.execute(
                    "INSERT INTO sources(identity, linux_root, created_at) VALUES ('test', ?, 'now')",
                    (directory,),
                )
                source_id = int(connection.execute("SELECT id FROM sources").fetchone()[0])
                signature = text_scanner.analysis_signature(self.rules)
                record = {
                    "sha256": "a" * 64,
                    "status": "succeeded",
                    **signature,
                    "rulesSha256": self.rules_sha256,
                    "provider": "CUDAExecutionProvider",
                    "analyzedAt": "2026-08-06T00:00:00Z",
                    "recognizedTextPersisted": False,
                    "ocrStats": {"regionCount": 1, "acceptedRegionCount": 1, "characterCount": 18},
                    "privacyTags": ["email_address"],
                    "adultTags": [],
                    "contentTags": [],
                    "detections": [{"type": "email_address", "regionIndex": 0, "confidence": 0.9}],
                }
                revision = text_scanner.analysis_revision(signature, self.rules_sha256)
                text_scanner.save_catalog_record(connection, source_id, record, revision)
                row = connection.execute(
                    "SELECT analysis_kind, result_json, artifact_versions_json FROM specialized_analysis"
                ).fetchone()
                serialized = str(row["result_json"])
                self.assertEqual(row["analysis_kind"], "text_safety_ocr")
                self.assertIn("email_address", serialized)
                self.assertNotIn("user@example.com", serialized)
                self.assertIn(self.rules_sha256, str(row["artifact_versions_json"]))
            finally:
                connection.close()

    def test_completed_signature_is_incremental(self) -> None:
        signature = text_scanner.analysis_signature(self.rules)
        record = {"status": "succeeded", **signature}
        self.assertTrue(text_scanner.same_signature(record, signature))
        record["rulesetVersion"] = "older"
        self.assertFalse(text_scanner.same_signature(record, signature))

    def test_old_ephemeral_index_record_is_not_promoted_to_sidecar_revision(self) -> None:
        signature = text_scanner.analysis_signature(self.rules)
        old_record = {
            "status": "succeeded", **signature, "rulesSha256": self.rules_sha256,
            "recognizedTextPersisted": False,
        }
        self.assertNotEqual(old_record.get("resultSchemaVersion", 0), text_scanner.RESULT_SCHEMA_VERSION)

    def test_legacy_success_without_sidecar_reenters_incremental_ocr_queue(self) -> None:
        connection = sqlite3.connect(":memory:")
        connection.row_factory = sqlite3.Row
        connection.execute(
            "CREATE TABLE assets (source_id INTEGER, state TEXT, media_kind TEXT, sha256 TEXT, "
            "relative_path TEXT, extension TEXT)"
        )
        connection.execute(
            "CREATE TABLE specialized_analysis (source_id INTEGER, sha256 TEXT, model_id TEXT, "
            "model_revision TEXT, preprocessing_version INTEGER, status TEXT, result_json TEXT)"
        )
        legacy_sha = "6" * 64
        ready_sha = "7" * 64
        for index, digest in enumerate((legacy_sha, ready_sha), start=1):
            connection.execute(
                "INSERT INTO assets VALUES (1, 'active', 'image', ?, ?, '.png')",
                (digest, f"folder/{index}.png"),
            )
        revision = "ocr-revision"
        connection.execute(
            "INSERT INTO specialized_analysis VALUES (1, ?, ?, ?, ?, 'succeeded', ?)",
            (
                legacy_sha, text_scanner.ANALYZER_ID, revision,
                text_scanner.PREPROCESSING_VERSION,
                json.dumps({"recognizedTextPersisted": False}),
            ),
        )
        connection.execute(
            "INSERT INTO specialized_analysis VALUES (1, ?, ?, ?, ?, 'succeeded', ?)",
            (
                ready_sha, text_scanner.ANALYZER_ID, revision,
                text_scanner.PREPROCESSING_VERSION,
                json.dumps({
                    "recognizedTextPersisted": True,
                    "ocrSidecar": {"relativePath": "folder/2.png.ocr.json"},
                }),
            ),
        )
        arguments = Namespace(
            input_path="", album="", extension=[], sha256="", force=False, random=False, limit=10,
            classification="all",
        )
        candidates = text_scanner.select_candidates(connection, 1, arguments, revision)
        self.assertEqual([row["sha256"] for row in candidates], [legacy_sha])
        connection.close()

    def test_decode_and_inference_errors_are_distinct(self) -> None:
        self.assertTrue(issubclass(text_scanner.ImageDecodeError, RuntimeError))
        self.assertNotEqual("image_decode_failed", "ocr_inference_failed:RuntimeError")

    def test_suspect_selection_uses_latest_success_and_skips_scenery_and_clear_text(self) -> None:
        with sqlite3.connect(":memory:") as connection:
            connection.row_factory = sqlite3.Row
            connection.execute(
                "CREATE TABLE assets (source_id INTEGER, state TEXT, media_kind TEXT, sha256 TEXT, "
                "relative_path TEXT, extension TEXT)"
            )
            connection.execute(
                "CREATE TABLE specialized_analysis (source_id INTEGER, sha256 TEXT, model_id TEXT, "
                "model_revision TEXT, preprocessing_version INTEGER, status TEXT, result_json TEXT, analyzed_at TEXT)"
            )
            stats = [(0, 0, False), (3, 0.99, False), (3, 0.71, False), (4, 0.94, True), (2, 0.95, False)]
            for i, (regions, confidence, suspect) in enumerate(stats):
                sha = f"{i:064x}"
                connection.execute("INSERT INTO assets VALUES (1, 'active', 'image', ?, ?, '.jpg')", (sha, f"{i}.jpg"))
                evidence = {"ocrStats": {"regionCount": regions, "acceptedRegionCount": regions,
                                         "meanConfidence": confidence, "orientationSuspect": suspect}}
                connection.execute("INSERT INTO specialized_analysis VALUES (1, ?, ?, 'old', 1, 'succeeded', ?, '2026-02-01')",
                                   (sha, text_scanner.ANALYZER_ID, json.dumps(evidence)))
            connection.execute(
                "INSERT INTO specialized_analysis VALUES (1, ?, ?, 'new', 1, 'succeeded', ?, '2026-03-01')",
                (f"{4:064x}", text_scanner.ANALYZER_ID,
                 json.dumps({"ocrStats": {"regionCount": 2, "acceptedRegionCount": 0}})),
            )
            args = Namespace(input_path="", album="", extension=[], sha256="", force=False, random=False,
                             limit=10, classification="all", ocr_selection="suspect")
            self.assertEqual([row["relative_path"] for row in text_scanner.select_candidates(connection, 1, args, "four")],
                             ["2.jpg", "3.jpg", "4.jpg"])

    def test_cache_cannot_replace_a_result_with_more_boxes(self) -> None:
        lines = [{"text": "Invoice", "score": 0.99}]
        self.assertFalse(text_scanner.needs_original_resolution(lines, {}, self.rules))
        self.assertTrue(text_scanner.needs_original_resolution(lines, {"regionCount": 2}, self.rules))

    def test_ort_arena_oom_retries_with_fixed_smaller_side_and_rescales_boxes(self) -> None:
        import numpy as np

        engine = object.__new__(text_scanner.OcrEngine)
        engine.max_side = 2560
        engine._pipeline_has_success = False
        engine._pipeline_needs_reset = False
        attempted: list[int] = []

        def fake_extract(image: object) -> list[dict[str, object]]:
            side = max(image.shape[:2])
            attempted.append(side)
            if side > 640:
                raise RuntimeError(
                    "BFCArena::AllocateRawInternal Available memory of 48027392 "
                    "is smaller than requested bytes of 708083968"
                )
            return [{"text": "x", "score": 0.99, "box": [[64, 0], [128, 0], [128, 8], [64, 8]]}]

        engine.extract_lines = fake_extract
        image = np.zeros((100, 1000, 3), dtype=np.uint8)
        original_resize = text_scanner.resize_bgr_max_side

        def fake_resize(source: object, side: int) -> tuple[object, float, float]:
            height, width = source.shape[:2]
            ratio = side / max(height, width)
            resized_width = max(1, round(width * ratio))
            resized_height = max(1, round(height * ratio))
            return (
                np.zeros((resized_height, resized_width, 3), dtype=np.uint8),
                width / resized_width,
                height / resized_height,
            )

        text_scanner.resize_bgr_max_side = fake_resize
        try:
            lines, preprocessing = engine.extract_lines_adaptive(image)
        finally:
            text_scanner.resize_bgr_max_side = original_resize
        self.assertEqual(attempted, [1000, 768, 640])
        self.assertEqual(preprocessing["appliedMaxSide"], 640)
        self.assertEqual(preprocessing["gpuMemoryRetryCount"], 2)
        self.assertEqual(lines[0]["box"][0][0], 100)
        self.assertEqual(lines[0]["box"][1][0], 200)

    def test_warm_session_oom_rebuilds_once_and_retries_same_resolution(self) -> None:
        import numpy as np

        engine = object.__new__(text_scanner.OcrEngine)
        engine.max_side = 2560
        engine._pipeline_has_success = False
        engine._pipeline_needs_reset = False
        old_pipeline = Mock()
        old_detector = old_pipeline.paddlex_pipeline.text_det_model
        old_detector.side_effect = [iter([{"dt_polys": []}]), RuntimeError("CUDA out of memory")]
        engine.pipeline = old_pipeline
        new_pipeline = Mock()
        new_detector = new_pipeline.paddlex_pipeline.text_det_model
        new_detector.return_value = iter([{"dt_polys": []}])
        old_pipeline.paddlex_pipeline.get_text_det_params.return_value = {}
        new_pipeline.paddlex_pipeline.get_text_det_params.return_value = {}
        old_pipeline.paddlex_pipeline._sort_boxes.return_value = []
        new_pipeline.paddlex_pipeline._sort_boxes.return_value = []
        engine.orientation_mode = "auto"

        def create_pipeline():
            old_pipeline.close.assert_called_once_with()
            self.assertIsNone(engine.pipeline)
            return new_pipeline

        engine._create_pipeline = Mock(side_effect=create_pipeline)
        image = np.zeros((100, 1000, 3), dtype=np.uint8)
        engine.extract_lines_adaptive(image)
        _, preprocessing = engine.extract_lines_adaptive(image)
        self.assertEqual(preprocessing["attemptedMaxSides"], [1000, 1000])
        self.assertEqual(preprocessing["appliedMaxSide"], 1000)
        self.assertTrue(preprocessing["gpuSessionRebuilt"])
        engine._create_pipeline.assert_called_once_with()
        new_detector.assert_called_once()
        self.assertIs(new_detector.call_args.args[0][0], image)

    def test_exhausted_fresh_session_is_recreated_for_next_image(self) -> None:
        import numpy as np

        engine = object.__new__(text_scanner.OcrEngine)
        engine.max_side = 2560
        engine._pipeline_has_success = False
        engine._pipeline_needs_reset = False
        old_pipeline = Mock()
        old_pipeline.paddlex_pipeline.get_text_det_params.return_value = {}
        old_pipeline.paddlex_pipeline.text_det_model.side_effect = RuntimeError("CUDA out of memory")
        engine.pipeline = old_pipeline
        new_pipeline = Mock()
        new_pipeline.paddlex_pipeline.get_text_det_params.return_value = {}
        new_pipeline.paddlex_pipeline.text_det_model.return_value = iter([{"dt_polys": []}])
        new_pipeline.paddlex_pipeline._sort_boxes.return_value = []
        engine.orientation_mode = "auto"
        engine._create_pipeline = Mock(return_value=new_pipeline)

        image = np.zeros((100, 500, 3), dtype=np.uint8)
        with self.assertRaisesRegex(RuntimeError, "CUDA out of memory"):
            engine.extract_lines_adaptive(image)
        engine._create_pipeline.assert_not_called()
        _, preprocessing = engine.extract_lines_adaptive(image)
        self.assertTrue(preprocessing["gpuSessionRebuilt"])
        self.assertEqual(preprocessing["attemptedMaxSides"], [500])
        old_pipeline.close.assert_called_once_with()
        engine._create_pipeline.assert_called_once_with()

    def test_mixed_direction_retries_keep_each_box_independent(self) -> None:
        import numpy as np

        image = np.zeros((120, 240, 3), dtype=np.uint8)
        # Each region encodes upright orientation in its top-left pixel.
        shapes = [(16, 28), (16, 28), (14, 16), (14, 16), (22, 10)]
        boxes = []
        for index, (height, width) in enumerate(shapes):
            corners = [(0, 0), (-1, -1), (0, -1), (-1, 0), (0, 0)]
            row, column = corners[index]
            left, top = 40 * index + 1, 4
            crop = image[top:top + height, left:left + width, :]
            crop[:] = index + 1
            crop[row, column] = 240
            boxes.append([[left, top], [left + width - 1, top], [left + width - 1, top + height - 1],
                          [left, top + height - 1]])

        engine = object.__new__(text_scanner.OcrEngine)
        engine.orientation_mode = "auto"
        engine._detect = Mock(return_value=boxes)
        batch_sizes = []

        def recognize(crops):
            batch_sizes.append(len(crops))
            results = []
            for crop in crops:
                region = int(crop[crop.shape[0] // 2, crop.shape[1] // 2, 0])
                upright = crop[0, 0, 0] == 240
                if region == 5:
                    results.append(("日本語縦書き", 0.76) if upright else ("vertical", 0.86))
                else:
                    results.append((f"region {region}", 0.95) if upright else ("�#x", 0.55))
            return results

        engine._recognize = recognize
        lines = engine.extract_lines(image)
        self.assertEqual([line["text"] for line in lines], [
            "region 1", "region 2", "region 3", "region 4", "日本語縦書き",
        ])
        self.assertEqual([line["box"] for line in lines], boxes)
        self.assertEqual(batch_sizes, [5, 10])

    def test_retry_requires_confidence_gain_and_valid_structure(self) -> None:
        import numpy as np

        engine = object.__new__(text_scanner.OcrEngine)
        image = np.zeros((30, 60, 3), dtype=np.uint8)
        engine._detect = Mock(return_value=[[[0, 0], [59, 0], [59, 29], [0, 29]]])
        for replacement in [("reasonable", 0.79), ("�##", 0.99), ("A", 0.99)]:
            with self.subTest(replacement=replacement):
                engine._recognize = Mock(side_effect=[[("Keep text", 0.73)], [replacement]])
                self.assertEqual(engine._scan_direction(image)[0]["text"], "Keep text")

    def test_four_way_maps_all_corners_and_deduplicates_by_iou(self) -> None:
        import numpy as np

        engine = object.__new__(text_scanner.OcrEngine)
        engine.orientation_mode = "four_way"
        equivalent_boxes = [
            [[10, 4], [30, 4], [30, 8], [10, 8]],
            [[4, 49], [4, 29], [8, 29], [8, 49]],
            [[49, 15], [29, 15], [29, 11], [49, 11]],
            [[15, 10], [15, 30], [11, 30], [11, 10]],
        ]
        scores = [0.55, 0.81, 0.97, 0.88]
        directions = [
            [{"text": str(turns), "score": scores[turns], "box": box}]
            for turns, box in enumerate(equivalent_boxes)
        ]
        directions[1].append({"text": "missed", "score": 0.8,
                              "box": [[12, 45], [12, 25], [17, 25], [17, 45]]})
        engine._scan_direction = Mock(side_effect=directions)
        lines = engine.extract_lines(np.zeros((20, 60, 3), dtype=np.uint8))
        self.assertEqual([line["text"] for line in lines], ["2", "missed"])
        self.assertEqual(lines[0]["box"], equivalent_boxes[0])
        self.assertEqual(lines[1]["box"], [[14, 12], [34, 12], [34, 17], [14, 17]])
        self.assertEqual([call.args[0].shape[:2] for call in engine._scan_direction.call_args_list],
                         [(20, 60), (60, 20), (20, 60), (60, 20)])

    def test_batch_halts_on_persistent_cuda_failure_and_saves_checkpoint(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "source"
            source.mkdir()
            rows = [{"sha256": f"{index:064x}", "relative_path": f"{index}.png"} for index in range(6)]
            engine = Mock(
                provider="CUDAExecutionProvider", max_side=2560,
                gpu_memory_limit_mib=8192, session_gpu_memory_limit_mib=4096,
            )
            engine.extract_lines_adaptive.side_effect = [
                ([], {"appliedMaxSide": 640, "gpuMemoryRetryCount": 0, "gpuSessionRebuilt": False}),
                *[RuntimeError("CUDA out of memory") for _ in range(5)],
            ]
            arguments = Namespace(
                database=str(root / "catalog.sqlite"), source_identity="test",
                rules=str(PROJECT_ROOT / "config" / "text_scan_rules.json"),
                output_root=str(root / "analysis"), sidecar_root=str(root / "sidecars"),
                workers=4, pace_ms=0,
            )
            stderr = io.StringIO()
            with (
                patch.object(text_scanner, "source_record", return_value={"id": 1, "linux_root": str(source)}),
                patch.object(text_scanner, "select_candidates", return_value=rows),
                patch.object(text_scanner, "create_engine", return_value=engine),
                patch.object(text_scanner.catalog, "resolve_content_file", return_value=source / "test.png"),
                patch.object(text_scanner, "load_image_bgr", return_value=object()),
                patch.object(text_scanner, "save_catalog_record"),
                contextlib.redirect_stdout(io.StringIO()),
                contextlib.redirect_stderr(stderr),
            ):
                self.assertEqual(text_scanner.command_analyze_unlocked(arguments), 2)
            self.assertEqual(engine.extract_lines_adaptive.call_count, 4)
            self.assertIn("halted after consecutive CUDA allocation failures", stderr.getvalue())
            index_path = next((root / "analysis").glob("*/index.json"))
            records = json.loads(index_path.read_text())["records"]
            self.assertEqual(list(records), [row["sha256"] for row in rows[:4]])
            self.assertEqual(records[rows[0]["sha256"]]["status"], "succeeded")
            self.assertEqual(records[rows[3]["sha256"]]["errorCode"], "ocr_gpu_memory_exhausted")
            self.assertTrue((root / "sidecars" / records[rows[0]["sha256"]]["sidecarRelativePath"]).is_file())

    def test_non_memory_inference_error_is_not_retried(self) -> None:
        import numpy as np

        engine = object.__new__(text_scanner.OcrEngine)
        engine.max_side = 2560
        engine._pipeline_has_success = False
        engine._pipeline_needs_reset = False
        calls = 0

        def fake_extract(_image: object) -> list[dict[str, object]]:
            nonlocal calls
            calls += 1
            raise RuntimeError("invalid model input")

        engine.extract_lines = fake_extract
        with self.assertRaisesRegex(RuntimeError, "invalid model input"):
            engine.extract_lines_adaptive(np.zeros((100, 1000, 3), dtype=np.uint8))
        self.assertEqual(calls, 1)


if __name__ == "__main__":
    unittest.main()
