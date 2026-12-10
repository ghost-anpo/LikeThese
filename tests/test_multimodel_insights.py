import json
from pathlib import Path
import sqlite3
import sys
import unittest


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "wsl"))

import multimodel_insights


class MultimodelInsightsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.db = sqlite3.connect(":memory:")
        self.db.row_factory = sqlite3.Row
        self.db.executescript(
            """
            CREATE TABLE assets (
              id INTEGER PRIMARY KEY, source_id INTEGER, relative_path TEXT,
              sha256 TEXT, state TEXT, classification_status TEXT, content_type TEXT
            );
            CREATE INDEX assets_source_state_sha256_idx ON assets(source_id, state, sha256);
            CREATE TABLE specialized_analysis (
              id INTEGER PRIMARY KEY, source_id INTEGER, sha256 TEXT,
              analysis_kind TEXT, status TEXT, rating TEXT, result_json TEXT,
              analyzed_at TEXT
            );
            CREATE INDEX specialized_analysis_source_sha_kind_idx
              ON specialized_analysis(source_id, sha256, analysis_kind, status);
            CREATE TABLE face_detections (id INTEGER PRIMARY KEY, source_id INTEGER, sha256 TEXT);
            CREATE INDEX face_detections_source_sha_idx ON face_detections(source_id, sha256);
            CREATE TABLE asset_ocr_text (
              source_id INTEGER, sha256 TEXT, full_text TEXT,
              PRIMARY KEY (source_id, sha256)
            );
            """
        )
        types = ["screenshot", "document", "meme", "photo", "artwork"]
        for number, content_type in enumerate(types, 1):
            self.db.execute(
                "INSERT INTO assets VALUES (?, 1, ?, ?, 'active', 'classified', ?)",
                (number, f"{number}.jpg", self.sha(number), content_type),
            )
        self.db.execute(
            "INSERT INTO assets VALUES (99, 1, 'copy.jpg', ?, 'active', 'classified', 'screenshot')",
            (self.sha(1),),
        )
        self.db.execute(
            "INSERT INTO assets VALUES (100, 2, 'other.jpg', ?, 'active', 'classified', 'photo')",
            (self.sha(99),),
        )
        for number, score in enumerate((0.60, 0.62, 0.70, 0.20, 0.80), 1):
            self.analysis(number, "nsfw_image_classifier", {"nsfwScore": score})
        for number, rating in ((1, "general"), (2, "sensitive"), (4, "explicit"), (5, "general")):
            self.analysis(number, "wd_tagger", {"rating": rating}, rating=rating)
        for number, values in {
            1: (6.0, 80.0, False),
            2: (5.0, 70.0, False),
            3: (4.0, 70.0, False),
            4: (6.0, 30.0, True),
        }.items():
            score, sharpness, blurry = values
            self.analysis(number, "aesthetic_quality", {
                "aestheticScore": score, "sharpnessScore": sharpness, "isBlurry": blurry,
            })
        self.db.executemany(
            "INSERT INTO face_detections(source_id, sha256) VALUES (1, ?)",
            [(self.sha(1),), (self.sha(1),), (self.sha(4),)],
        )
        self.db.executemany(
            "INSERT INTO asset_ocr_text VALUES (1, ?, ?)",
            [(self.sha(number), f"正文 {number}") for number in range(1, 6)],
        )

    def tearDown(self) -> None:
        self.db.close()

    @staticmethod
    def sha(number: int) -> str:
        return f"{number:064x}"

    def analysis(self, number: int, kind: str, result: dict, rating: str | None = None) -> None:
        self.db.execute(
            """INSERT INTO specialized_analysis(
                 source_id, sha256, analysis_kind, status, rating, result_json, analyzed_at
               ) VALUES (1, ?, ?, 'succeeded', ?, ?, '2026-01-02')""",
            (self.sha(number), kind, rating, json.dumps(result)),
        )

    def test_all_four_cross_model_aggregations(self) -> None:
        result = multimodel_insights.build_multimodel_insights(self.db, 1)
        self.assertEqual(result["activeAssetCount"], 5)
        self.assertEqual(result["sensitiveAudit"], {
            "graySuspectedFalsePositive": 1,
            "grayConfirmedSensitive": 1,
            "grayNoWd": 1,
            "sfwButWdExplicit": 1,
            "highConfidenceNsfw": 1,
            "grayRange": {"minimum": 0.5, "maximumExclusive": 0.75},
        })
        self.assertEqual(
            {key: result["quality"][key] for key in ("covered", "bestSharp", "normal", "lowOrBlurry")},
            {"covered": 4, "bestSharp": 1, "normal": 1, "lowOrBlurry": 2},
        )
        self.assertEqual(result["portraits"], {"withFaces": 2, "best": 1, "blurry": 1})
        self.assertEqual(result["textImages"], {
            "total": 5,
            "byContentType": {"screenshot": 1, "document": 1, "meme": 1, "photo": 1, "other": 1},
            "withSensitiveSignal": 4,
        })

    def test_every_whitelisted_cross_filter_predicate(self) -> None:
        expected = {
            "marqo_gray_wd_general": {1},
            "marqo_gray_wd_sensitive": {2},
            "marqo_sfw_wd_nsfw": {4},
            "aesthetic_best_sharp": {1},
            "aesthetic_low_blurry": {3, 4},
            "has_face": {1, 4},
            "portrait_best": {1},
            "portrait_blurry": {4},
            "has_ocr_text": {1, 2, 3, 4, 5},
            "ocr_with_nsfw": {1, 2, 3, 5},
        }
        for key, numbers in expected.items():
            with self.subTest(cross_filter=key):
                predicate, parameters = multimodel_insights.cross_filter_sql(key, 1)
                rows = self.db.execute(
                    f"SELECT DISTINCT a.sha256 FROM assets a WHERE a.source_id = 1 AND ({predicate})",
                    parameters,
                ).fetchall()
                self.assertEqual({int(row[0], 16) for row in rows}, numbers)

    def test_cross_filter_rejects_unknown_keys_and_unsafe_aliases(self) -> None:
        self.assertEqual(multimodel_insights.cross_filter_sql("", 1), ("", []))
        with self.assertRaisesRegex(ValueError, "未知"):
            multimodel_insights.cross_filter_sql("not_allowed", 1)
        with self.assertRaisesRegex(ValueError, "别名"):
            multimodel_insights.cross_filter_sql("has_face", 1, "a; DROP TABLE assets")


if __name__ == "__main__":
    unittest.main()
