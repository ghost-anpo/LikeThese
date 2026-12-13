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


if __name__ == "__main__":
    unittest.main()
