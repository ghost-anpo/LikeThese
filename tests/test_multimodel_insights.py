from contextlib import closing
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "wsl"))

import multimodel_insights
import plugins


class VisualRatingTests(unittest.TestCase):
    def test_enabled_visual_votes_and_manual_override(self):
        with tempfile.TemporaryDirectory() as data, closing(sqlite3.connect(":memory:")) as db, \
                patch.object(plugins, "_data_directory", return_value=Path(data)), \
                patch.object(plugins, "installed", return_value=True):
            db.executescript("""
                CREATE TABLE assets(source_id, sha256);
                CREATE TABLE specialized_analysis(
                    id INTEGER PRIMARY KEY, source_id, sha256, analysis_kind, model_id,
                    rating, result_json, status, analyzed_at
                );
                CREATE TABLE manual_privacy_state(source_id, sha256, tag);
                INSERT INTO assets VALUES (1, 'blue'), (1, 'wd'), (1, 'low'), (1, 'mild'),
                    (1, 'private'), (1, 'manual-safe'), (1, 'manual-private'), (1, 'unrated');
                INSERT INTO manual_privacy_state VALUES (1, 'manual-safe', 'normal'),
                    (1, 'manual-private', 'private_self');
            """)
            db.executemany("""
                INSERT INTO specialized_analysis(source_id, sha256, analysis_kind, model_id,
                    rating, result_json, status, analyzed_at)
                VALUES (1, ?, ?, ?, ?, ?, 'succeeded', '2026-01-01')
            """, [
                ("blue", "nsfw_blue_eye_classifier", "pp1618/Blue-Eye", "", '{"label":"suggestive"}'),
                ("blue", "wd_tagger", "SmilingWolf/wd-eva02-large-tagger-v3", "general", "{}"),
                ("wd", "wd_tagger", "SmilingWolf/wd-eva02-large-tagger-v3", "questionable", "{}"),
                ("low", "nsfw_image_classifier", "Marqo/nsfw-image-detection-384", None, '{"nsfwScore":0.49}'),
                ("mild", "nsfw_image_classifier", "Marqo/nsfw-image-detection-384", None, '{"nsfwScore":0.50}'),
                ("private", "nsfw_image_classifier", "Marqo/nsfw-image-detection-384", None, '{"nsfwScore":0.75}'),
                ("manual-safe", "nsfw_blue_eye_classifier", "pp1618/Blue-Eye", "explicit", "{}"),
                ("manual-safe", "wd_tagger", "SmilingWolf/wd-eva02-large-tagger-v3", "explicit", "{}"),
                ("manual-safe", "nsfw_image_classifier", "Marqo/nsfw-image-detection-384", None, '{"nsfwScore":0.90}'),
            ])

            for ids, expected, absent in (
                (None, [1, 2, 0, 0, 0, 0, 2, 0], ("low", "mild", "private", "unrated")),
                (["wd-tagger"], [0, 2, 0, 0, 0, 0, 2, 0], ("low", "mild", "private", "unrated")),
                (["marqo"], [0, 0, 0, 1, 2, 0, 2, 0], ("blue", "wd", "unrated")),
            ):
                if ids:
                    plugins.set_active("rating", ids)
                for visible in (True, False):
                    with patch.object(multimodel_insights, "unrated_visible", visible):
                        risk = multimodel_insights.visual_risk_sql("a")
                        rows = db.execute(f"SELECT sha256, {risk} FROM assets a ORDER BY rowid").fetchall()
                    self.assertEqual(
                        [level for _, level in rows],
                        [2 if not visible and sha in absent else level
                         for (sha, _), level in zip(rows, expected, strict=True)],
                    )
