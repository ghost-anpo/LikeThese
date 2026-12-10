from __future__ import annotations

import importlib.util
import json
import sqlite3
import sys
import tempfile
import unittest
from argparse import Namespace
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
WSL = ROOT / "wsl"
if str(WSL) not in sys.path:
    sys.path.insert(0, str(WSL))

CATALOG_SPEC = importlib.util.spec_from_file_location("catalog", WSL / "catalog.py")
assert CATALOG_SPEC is not None and CATALOG_SPEC.loader is not None
catalog = importlib.util.module_from_spec(CATALOG_SPEC)
CATALOG_SPEC.loader.exec_module(catalog)
sys.modules["catalog"] = catalog

SPEC = importlib.util.spec_from_file_location("text_semantics", WSL / "text_semantics.py")
assert SPEC is not None and SPEC.loader is not None
text_semantics = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(text_semantics)


class TextSemanticParserTests(unittest.TestCase):
    def test_batch_candidates_require_successful_ocr_sidecar_reference(self) -> None:
        connection = sqlite3.connect(":memory:")
        connection.row_factory = sqlite3.Row
        connection.execute(
            "CREATE TABLE assets (source_id INTEGER, state TEXT, media_kind TEXT, sha256 TEXT, "
            "relative_path TEXT, extension TEXT)"
        )
        connection.execute(
            "CREATE TABLE specialized_analysis (source_id INTEGER, sha256 TEXT, analysis_kind TEXT, "
            "status TEXT, result_json TEXT, model_id TEXT, model_revision TEXT, "
            "preprocessing_version TEXT, analyzed_at TEXT, id INTEGER, error TEXT)"
        )
        missing_sha = "1" * 64
        legacy_sha = "2" * 64
        ready_sha = "3" * 64
        for index, digest in enumerate((missing_sha, legacy_sha, ready_sha), start=1):
            connection.execute(
                "INSERT INTO assets VALUES (1, 'active', 'image', ?, ?, '.png')",
                (digest, f"folder/{index}.png"),
            )
        connection.execute(
            "INSERT INTO specialized_analysis VALUES (1, ?, 'text_safety_ocr', 'succeeded', ?, "
            "'ocr', 'legacy', 'v1', '2026-01-01', 1, NULL)",
            (legacy_sha, json.dumps({"recognizedTextPersisted": False})),
        )
        connection.execute(
            "INSERT INTO specialized_analysis VALUES (1, ?, 'text_safety_ocr', 'succeeded', ?, "
            "'ocr', 'current', 'v2', '2026-01-02', 2, NULL)",
            (ready_sha, json.dumps({"ocrSidecar": {"relativePath": "folder/3.png.ocr.json"}})),
        )
        arguments = Namespace(
            input_path="", album="", extension=[], sha256="", force=False, random=False, limit=10,
            classification="all",
        )
        candidates = text_semantics.select_candidates(connection, 1, arguments)
        self.assertEqual([item["sha256"] for item in candidates], [ready_sha])
        connection.close()

    def test_false_missing_sidecar_failure_is_removed_from_current_projection(self) -> None:
        connection = sqlite3.connect(":memory:")
        connection.row_factory = sqlite3.Row
        connection.execute(
            "CREATE TABLE specialized_analysis (source_id INTEGER, sha256 TEXT, analysis_kind TEXT, "
            "status TEXT, result_json TEXT, model_id TEXT, model_revision TEXT, "
            "preprocessing_version TEXT, analyzed_at TEXT, id INTEGER, error TEXT)"
        )
        missing_sha = "4" * 64
        ready_sha = "5" * 64
        profile = text_semantics.SEMANTIC_PROFILES[text_semantics.TEXT_SAFETY_KIND]
        for index, digest in enumerate((missing_sha, ready_sha), start=1):
            connection.execute(
                "INSERT INTO specialized_analysis VALUES (1, ?, ?, 'error', NULL, ?, ?, ?, "
                "'2026-01-01', ?, 'ocr_evidence_missing')",
                (
                    digest, text_semantics.TEXT_SAFETY_KIND, profile["modelId"],
                    profile["modelRevision"], text_semantics.PREPROCESSING_VERSION, index,
                ),
            )
        connection.execute(
            "INSERT INTO specialized_analysis VALUES (1, ?, 'text_safety_ocr', 'succeeded', ?, "
            "'ocr', 'current', 'v2', '2026-01-02', 3, NULL)",
            (ready_sha, json.dumps({"ocrSidecar": {"relativePath": "folder/5.png.ocr.json"}})),
        )
        removed = text_semantics.clear_ineligible_input_errors(connection, 1)
        self.assertEqual(removed, 1)
        remaining = connection.execute(
            "SELECT sha256 FROM specialized_analysis WHERE analysis_kind = ? AND status = 'error'",
            (text_semantics.TEXT_SAFETY_KIND,),
        ).fetchall()
        self.assertEqual([row["sha256"] for row in remaining], [ready_sha])
        connection.close()

    def test_qwen_guard_parser_uses_exact_categories(self) -> None:
        result = text_semantics.parse_safety_output(
            "Safety: Unsafe\nCategories: Non-violent Illegal Acts, Sexual Content or Sexual Acts"
        )
        self.assertEqual(result["severity"], "unsafe")
        self.assertEqual(result["categories"], ["non_violent_illegal_acts", "sexual_content_or_acts"])
        self.assertNotIn("violent", result["categories"])

    def test_privacy_parser_accepts_only_fixed_enums(self) -> None:
        result = text_semantics.parse_privacy_output(
            "PRIVACY_LEVEL: high\nCATEGORIES: financial, identity_document, invented"
        )
        self.assertEqual(result["privacyLevel"], "high")
        self.assertEqual(result["categories"], ["financial", "identity_document"])

    def test_sidecar_text_is_numbered_bounded_and_reports_regions(self) -> None:
        text, stats = text_semantics.sidecar_text({
            "lines": [{"text": " first   line "}, {"text": "第二行"}, {"text": ""}],
        })
        self.assertEqual(text, "[1] first line\n[2] 第二行")
        self.assertEqual(stats["sourceRegionCount"], 3)
        self.assertEqual(stats["analyzedRegionCount"], 2)
        self.assertFalse(stats["truncated"])

    def test_sidecar_validation_never_returns_text_in_catalog_reference(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            sidecar_root = root / "source.ocr"
            sidecar_path = sidecar_root / "folder" / "image.png.ocr.json"
            sidecar_path.parent.mkdir(parents=True)
            sha256 = "a" * 64
            sidecar_path.write_text(json.dumps({
                "schemaVersion": 1, "sha256": sha256, "relativePath": "folder/image.png",
                "lines": [{"text": "secret value", "confidence": .99, "box": None}],
            }), encoding="utf-8")
            connection = sqlite3.connect(":memory:")
            connection.row_factory = sqlite3.Row
            connection.execute(
                "CREATE TABLE specialized_analysis (source_id INTEGER, sha256 TEXT, analysis_kind TEXT, "
                "status TEXT, result_json TEXT, model_revision TEXT, analyzed_at TEXT, id INTEGER)"
            )
            connection.execute(
                "INSERT INTO specialized_analysis VALUES (1, ?, 'text_safety_ocr', 'succeeded', ?, 'ocr-v1', 'now', 1)",
                (sha256, json.dumps({"ocrSidecar": {"relativePath": "folder/image.png.ocr.json"}})),
            )
            loaded = text_semantics.load_sidecar(
                connection, 1, {"sha256": sha256, "relativePath": "folder/image.png"}, sidecar_root,
            )
            self.assertEqual(loaded["relativePath"], "folder/image.png.ocr.json")
            self.assertNotIn("secret value", json.dumps({key: value for key, value in loaded.items() if key != "sidecar"}))
            connection.close()


if __name__ == "__main__":
    unittest.main()
