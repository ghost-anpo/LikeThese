import json
from pathlib import Path
import sqlite3
import sys
import unittest


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "wsl"))

import multimodel_insights


class OutputCorrectionRuleTests(unittest.TestCase):
    def setUp(self) -> None:
        self.db = sqlite3.connect(":memory:")
        self.db.row_factory = sqlite3.Row
        self.db.executescript(
            """
            CREATE TABLE assets (
              id INTEGER PRIMARY KEY, source_id INTEGER, sha256 TEXT
            );
            CREATE TABLE specialized_analysis (
              id INTEGER PRIMARY KEY, source_id INTEGER, sha256 TEXT,
              analysis_kind TEXT, status TEXT, rating TEXT, result_json TEXT,
              analyzed_at TEXT
            );
            """
        )
        cases = (
            (1, 0.49, "general"),
            (2, 0.50, "general"),
            (3, 0.74, "sensitive"),
            (4, 0.74, "questionable"),
            (5, 0.74, "explicit"),
            (6, 0.75, "general"),
            (7, 0.20, "questionable"),
            (8, 0.20, "explicit"),
            (9, 0.20, "sensitive"),
            (10, 0.30, None),
        )
        for number, score, rating in cases:
            sha = self.sha(number)
            self.db.execute("INSERT INTO assets VALUES (?, 1, ?)", (number, sha))
            self.db.execute(
                """INSERT INTO specialized_analysis
                   (source_id, sha256, analysis_kind, status, result_json, analyzed_at)
                   VALUES (1, ?, 'nsfw_image_classifier', 'succeeded', ?, '2026-01-02')""",
                (sha, json.dumps({"nsfwScore": score})),
            )
            if rating is not None:
                self.db.execute(
                    """INSERT INTO specialized_analysis
                       (source_id, sha256, analysis_kind, status, rating, result_json, analyzed_at)
                       VALUES (1, ?, 'wd_tagger', 'succeeded', ?, '{}', '2026-01-02')""",
                    (sha, rating),
                )

    def tearDown(self) -> None:
        self.db.close()

    @staticmethod
    def sha(number: int) -> str:
        return f"{number:064x}"

    def selected(self, level: str, exclude: bool = False, include: bool = False) -> set[int]:
        condition = multimodel_insights.output_nsfw_condition(
            level, "a", exclude_gray_false_positives=exclude,
            include_wd_missed_nsfw=include,
        )
        rows = self.db.execute(f"SELECT id FROM assets a WHERE {condition}").fetchall()
        return {int(row[0]) for row in rows}

    def test_default_uses_marqo_threshold(self) -> None:
        self.assertEqual(self.selected("sfw"), {1, 7, 8, 9, 10})
        self.assertEqual(self.selected("nsfw"), {2, 3, 4, 5, 6})

    def test_exclude_gray_false_positives(self) -> None:
        self.assertEqual(self.selected("sfw", exclude=True), {1, 2, 7, 8, 9, 10})
        self.assertEqual(self.selected("nsfw", exclude=True), {3, 4, 5, 6})

    def test_include_wd_missed_nsfw(self) -> None:
        self.assertEqual(self.selected("sfw", include=True), {1, 9, 10})
        self.assertEqual(self.selected("nsfw", include=True), {2, 3, 4, 5, 6, 7, 8})

    def test_both_rules_apply_without_overlap(self) -> None:
        self.assertEqual(self.selected("sfw", exclude=True, include=True), {1, 2, 9, 10})
        self.assertEqual(self.selected("nsfw", exclude=True, include=True), {3, 4, 5, 6, 7, 8})

    def test_latest_successful_results_win_and_flags_are_strict_booleans(self) -> None:
        self.db.execute(
            """INSERT INTO specialized_analysis
               (source_id, sha256, analysis_kind, status, rating, result_json, analyzed_at)
               VALUES (1, ?, 'wd_tagger', 'error', 'explicit', '{}', '2026-01-04')""",
            (self.sha(2),),
        )
        self.db.execute(
            """INSERT INTO specialized_analysis
               (source_id, sha256, analysis_kind, status, rating, result_json, analyzed_at)
               VALUES (1, ?, 'wd_tagger', 'succeeded', 'questionable', '{}', '2026-01-03')""",
            (self.sha(2),),
        )
        self.assertIn(2, self.selected("nsfw", exclude=True))
        with self.assertRaisesRegex(ValueError, "布尔值"):
            multimodel_insights.output_nsfw_condition(
                "sfw", exclude_gray_false_positives=1,
            )


if __name__ == "__main__":
    unittest.main()
