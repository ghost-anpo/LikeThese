from __future__ import annotations

import importlib.util
import sys
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "wsl"))
SPEC = importlib.util.spec_from_file_location(
    "image_library_sensitivity_fusion", ROOT / "wsl" / "sensitivity_fusion.py"
)
assert SPEC is not None and SPEC.loader is not None
fusion = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(fusion)


class SensitivityFusionTests(unittest.TestCase):
    def test_manual_privacy_floor_preserves_stronger_evidence(self) -> None:
        for sensitivity, expected in (
            ("normal", "personal_private"), ("adult", "adult"),
            ("financial", "financial"), ("identity_document", "identity_document"),
        ):
            with self.subTest(sensitivity=sensitivity):
                record = {"contentType": "photo", "sensitivity": sensitivity,
                          "manualPrivacy": "private_self"}
                original = dict(record)
                result = fusion.project(record)
                self.assertEqual(result["projectedSensitivity"], expected)
                self.assertEqual(result["sources"]["manualPrivacy"], "private_self")
                self.assertEqual(result["policyVersion"], fusion.POLICY_VERSION)
                self.assertEqual(record, original)

    def test_visual_nsfw_raises_photo_sensitivity(self) -> None:
        result = fusion.project({
            "contentType": "photo", "sensitivity": "normal",
            "marqo": {"label": "NSFW", "nsfwScore": 0.94},
        })
        self.assertEqual(result["domain"], "photo")
        self.assertEqual(result["projectedSensitivity"], "adult")
        self.assertTrue(result["adultVisual"])
        self.assertIn("visual_adult_not_general", result["conflicts"])
        self.assertTrue(result["reviewRequired"])

    def test_nudenet_explicit_is_visual_evidence(self) -> None:
        result = fusion.project({
            "contentType": "photo", "sensitivity": "normal",
            "nudenet": {"explicitCandidate": True, "maxExplicitScore": 0.7},
        })
        self.assertEqual(result["projectedSensitivity"], "adult")
        self.assertIn("visual_adult_not_general", result["conflicts"])

    def test_clean_photo_has_no_conflict(self) -> None:
        result = fusion.project({
            "contentType": "photo", "sensitivity": "normal",
            "marqo": {"label": "SFW", "nsfwScore": 0.02},
            "nudenet": {"explicitCandidate": False, "maxExplicitScore": 0.0},
        })
        self.assertEqual(result["projectedSensitivity"], "normal")
        self.assertEqual(result["conflicts"], [])
        self.assertFalse(result["reviewRequired"])

    def test_general_adult_without_visual_evidence_is_conflict(self) -> None:
        result = fusion.project({"contentType": "photo", "sensitivity": "adult"})
        self.assertIn("general_adult_without_visual", result["conflicts"])
        self.assertTrue(result["reviewRequired"])

    def test_screenshot_context_adult_uses_its_own_kind(self) -> None:
        result = fusion.project({"contentType": "screenshot", "sensitivity": "adult"})
        self.assertEqual(result["domain"], "screenshot")
        self.assertIn("screenshot_context_adult", result["conflicts"])
        self.assertNotIn("general_adult_without_visual", result["conflicts"])

    def test_screenshot_visual_adult_is_flagged_separately(self) -> None:
        result = fusion.project({
            "contentType": "screenshot", "sensitivity": "normal",
            "marqo": {"label": "NSFW", "nsfwScore": 0.8},
        })
        self.assertIn("screenshot_visual_adult", result["conflicts"])
        self.assertNotIn("visual_adult_not_general", result["conflicts"])

    def test_single_weak_ocr_rule_is_only_a_clue(self) -> None:
        for tag in fusion.OCR_WEAK_PRIVACY:
            with self.subTest(tag=tag):
                record = {"contentType": "photo", "sensitivity": "normal",
                          "marqo": {"label": "SFW"}, "ocr": {"privacyTags": [tag, tag]}}
                result = fusion.project(record)
                self.assertEqual(result["projectedSensitivity"], "normal")
                self.assertEqual(result["sources"]["ocrPrivacyClues"], [tag])
                self.assertFalse(result["reviewRequired"])
                self.assertEqual(fusion.project({**record, "manualPrivacy": "private_self"})
                                 ["projectedSensitivity"], "personal_private")
                self.assertEqual(fusion.project({**record, "manualPrivacy": "nsfw"})
                                 ["projectedSensitivity"], "adult")

    def test_credential_and_corroborating_rules_raise_privacy(self) -> None:
        for tags in (["credential_value"], ["phone_number_candidate", "address"]):
            record = {"sensitivity": "normal", "ocr": {"privacyTags": tags}}
            self.assertEqual(fusion.project(record)["projectedSensitivity"], "personal_private")
            self.assertTrue(fusion.project(record)["reviewRequired"])
            self.assertEqual(fusion.project({**record, "manualPrivacy": "normal"})
                             ["projectedSensitivity"], "normal")

    def test_ocr_privacy_raises_projection_and_conflict(self) -> None:
        result = fusion.project({
            "contentType": "screenshot", "sensitivity": "normal",
            "ocr": {"privacyTags": ["identity_number", "address"], "adultTags": []},
        })
        self.assertEqual(result["projectedSensitivity"], "identity_document")
        self.assertTrue(result["privacyCandidate"])
        self.assertIn("ocr_privacy_not_general", result["conflicts"])

    def test_ocr_adult_tags_raise_adult(self) -> None:
        result = fusion.project({
            "contentType": "screenshot", "sensitivity": "normal",
            "ocr": {"privacyTags": [], "adultTags": ["adult_text_candidate"]},
        })
        self.assertEqual(result["projectedSensitivity"], "adult")
        self.assertNotIn("ocr_privacy_not_general", result["conflicts"])

    def test_wd_rating_flags_artwork_without_rewriting_domain(self) -> None:
        result = fusion.project({
            "contentType": "artwork", "sensitivity": "normal", "wdRating": "explicit",
        })
        self.assertEqual(result["domain"], "artwork")
        self.assertEqual(result["projectedSensitivity"], "adult")
        self.assertIn("wd_adult_not_general", result["conflicts"])

    def test_financial_keeps_highest_rank(self) -> None:
        result = fusion.project({
            "contentType": "screenshot", "sensitivity": "adult",
            "ocr": {"privacyTags": ["bank_card"], "adultTags": []},
        })
        self.assertEqual(result["projectedSensitivity"], "financial")

    def test_conflict_sql_mentions_required_evidence(self) -> None:
        sql = fusion.conflict_sql("a")
        self.assertIn("nsfw_image_classifier", sql)
        self.assertIn("explicit_region_detector", sql)
        self.assertIn("text_safety_ocr", sql)
        self.assertIn("wd_tagger", sql)


if __name__ == "__main__":
    unittest.main()
