import json
from pathlib import Path
import sqlite3
import sys
import unittest


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "wsl"))

import freepik_nsfw_scanner
import multimodel_insights


class FreepikPayloadTests(unittest.TestCase):
    def test_payload_maps_all_labels_and_scores(self) -> None:
        payload = freepik_nsfw_scanner.build_payload([0.05, 0.15, 0.30, 0.50])
        self.assertEqual(payload["label"], "high")
        self.assertEqual(payload["scores"], {
            "neutral": 0.05, "low": 0.15, "medium": 0.3, "high": 0.5,
        })
        self.assertEqual(payload["nsfwScore"], 0.8)
        self.assertEqual(payload["suggestiveScore"], 0.15)
        self.assertEqual(payload["tags"], ["freepik:high"])

    def test_payload_rejects_unknown_label_mapping(self) -> None:
        with self.assertRaisesRegex(ValueError, "unexpected"):
            freepik_nsfw_scanner.build_payload(
                [0.1, 0.2, 0.3, 0.4], ["safe", "low", "medium", "high"],
            )


class FreepikDatabaseTests(unittest.TestCase):
    def setUp(self) -> None:
        self.db = sqlite3.connect(":memory:")
        self.db.row_factory = sqlite3.Row
        self.db.executescript(
            """
            CREATE TABLE specialized_analysis (
              id INTEGER PRIMARY KEY, source_id INTEGER NOT NULL, sha256 TEXT NOT NULL,
              model_id TEXT NOT NULL, model_revision TEXT NOT NULL,
              preprocessing_version INTEGER NOT NULL, provider TEXT, status TEXT,
              analyzed_at TEXT, error TEXT, analysis_kind TEXT,
              result_schema_version INTEGER, rating TEXT, result_json TEXT,
              artifact_versions_json TEXT,
              UNIQUE(source_id, sha256, model_id, model_revision, preprocessing_version)
            );
            """
        )

    def tearDown(self) -> None:
        self.db.close()

    def test_success_and_error_upsert(self) -> None:
        sha256 = "a" * 64
        result = freepik_nsfw_scanner.build_payload([0.1, 0.2, 0.6, 0.1])
        freepik_nsfw_scanner.save_result(
            self.db, 1, sha256, result=result, error=None, provider="测试运行环境",
        )
        row = self.db.execute("SELECT * FROM specialized_analysis").fetchone()
        self.assertEqual(row["analysis_kind"], "nsfw_secondary_classifier")
        self.assertEqual(row["model_id"], "Freepik/nsfw_image_detector")
        self.assertEqual(row["status"], "succeeded")
        self.assertEqual(row["rating"], "medium")
        self.assertEqual(json.loads(row["result_json"]), result)

        freepik_nsfw_scanner.save_result(
            self.db, 1, sha256, result=None, error="decode failed", provider="测试运行环境",
        )
        rows = self.db.execute("SELECT * FROM specialized_analysis").fetchall()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["status"], "error")
        self.assertIsNone(rows[0]["rating"])
        self.assertIsNone(rows[0]["result_json"])


class FreepikCrossModelTests(unittest.TestCase):
    def setUp(self) -> None:
        self.db = sqlite3.connect(":memory:")
        self.db.row_factory = sqlite3.Row
        self.db.executescript(
            """
            CREATE TABLE assets (
              id INTEGER PRIMARY KEY, source_id INTEGER, relative_path TEXT,
              sha256 TEXT, state TEXT, classification_status TEXT, content_type TEXT
            );
            CREATE TABLE specialized_analysis (
              id INTEGER PRIMARY KEY, source_id INTEGER, sha256 TEXT,
              analysis_kind TEXT, status TEXT, rating TEXT, result_json TEXT,
              analyzed_at TEXT
            );
            CREATE TABLE face_detections (id INTEGER PRIMARY KEY, source_id INTEGER, sha256 TEXT);
            CREATE TABLE asset_ocr_text (source_id INTEGER, sha256 TEXT, full_text TEXT);
            """
        )
        for number in range(1, 6):
            self.db.execute(
                "INSERT INTO assets VALUES (?, 1, ?, ?, 'active', 'classified', 'photo')",
                (number, f"{number}.jpg", self.sha(number)),
            )
        marqo = {1: 0.2, 2: 0.7, 3: 0.8, 4: 0.1, 5: 0.4}
        freepik = {1: "medium", 2: "high", 3: "neutral", 4: "low"}
        for number, score in marqo.items():
            self.analysis(number, "nsfw_image_classifier", {"nsfwScore": score})
        for number, label in freepik.items():
            self.analysis(number, "nsfw_secondary_classifier", {"label": label}, rating=label)

    def tearDown(self) -> None:
        self.db.close()

    @staticmethod
    def sha(number: int) -> str:
        return f"{number:064x}"

    def analysis(self, number: int, kind: str, result: dict, rating: str | None = None) -> None:
        self.db.execute(
            """INSERT INTO specialized_analysis(
                 source_id, sha256, analysis_kind, status, rating, result_json, analyzed_at
               ) VALUES (1, ?, ?, 'succeeded', ?, ?, '2026-12-07')""",
            (self.sha(number), kind, rating, json.dumps(result)),
        )

    def test_cross_counts_and_filters(self) -> None:
        insights = multimodel_insights.build_multimodel_insights(self.db, 1)
        self.assertEqual(insights["secondarySafety"], {
            "covered": 4,
            "marqoSfwFreepikNsfw": 1,
            "bothNsfw": 1,
            "marqoOnlyFreepikNeutral": 1,
            "freepikLow": 1,
        })
        expected = {
            "marqo_sfw_freepik_nsfw": {1},
            "both_nsfw": {2},
            "marqo_only_freepik_neutral": {3},
            "freepik_low": {4},
        }
        for key, numbers in expected.items():
            with self.subTest(key=key):
                predicate, parameters = multimodel_insights.cross_filter_sql(key, 1)
                rows = self.db.execute(
                    f"SELECT a.sha256 FROM assets a WHERE a.source_id = 1 AND ({predicate})",
                    parameters,
                ).fetchall()
                self.assertEqual({int(row[0], 16) for row in rows}, numbers)


if __name__ == "__main__":
    unittest.main()
