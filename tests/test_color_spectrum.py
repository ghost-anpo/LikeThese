from __future__ import annotations

from contextlib import closing, redirect_stdout
import hashlib
from io import StringIO
import json
from pathlib import Path
import shutil
import sys
import tempfile
from types import SimpleNamespace
import unittest

from PIL import Image, ImageDraw


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "wsl"))

import catalog
import color_spectrum
from review_server import ReviewStore


class SpectrumColorTests(unittest.TestCase):
    def test_unified_tones_score_above_a_multicolor_white_screenshot(self):
        screenshot = Image.new("RGB", (192, 192), "white")
        draw = ImageDraw.Draw(screenshot)
        for i, color in enumerate(("#e62a31", "#2258c8", "#24b462", "#e7ad13", "#5423ac")):
            y = 20 + i * 32
            draw.rectangle((24, y, 88, y + 18), fill=color)
            draw.rectangle((105, y + 5, 167, y + 8), fill="#121212")

        mixed = color_spectrum.analyze_image(screenshot)
        self.assertLess(mixed["purity_score"], 0.28)
        palette = json.loads(mixed["palette_json"])
        self.assertEqual(len(palette), 5)
        weights = [color["weight"] for color in palette]
        self.assertEqual(weights, sorted(weights, reverse=True))
        self.assertAlmostEqual(sum(weights), 1, places=5)
        for swatch in ("#387db6", "#b9442a", "#ab682c"):
            with self.subTest(swatch=swatch):
                tone = color_spectrum.analyze_image(Image.new("RGB", (192, 120), swatch))
                self.assertGreater(tone["purity_score"], 0.70)
                self.assertGreater(tone["purity_score"] - mixed["purity_score"], 0.45)
                self.assertEqual(tone["dominant_hex"], swatch)

    def test_black_white_and_gray_remain_achromatic(self):
        image = Image.new("RGB", (100, 40), "#808080")
        draw = ImageDraw.Draw(image)
        draw.rectangle((0, 0, 24, 39), fill="black")
        draw.rectangle((75, 0, 99, 39), fill="white")
        neutral = color_spectrum.analyze_image(image)
        self.assertEqual(neutral["is_achromatic"], 1)
        self.assertIsNone(neutral["dominant_hue_deg"])
        self.assertEqual(neutral["purity_score"], 0)

    def test_circular_distance_and_top_three_area_threshold(self):
        self.assertEqual(color_spectrum.hue_distance(355, 5), 10)
        self.assertEqual(color_spectrum.hue_distance(5, 355), 10)
        palette = [{"h": h, "weight": w, "c": 0.16, "l": 0.6}
                   for h, w in [(120, 0.55), (5, 0.20), (355, 0.04), (355, 0.03)]]
        self.assertEqual(color_spectrum.matching_distance(json.dumps(palette), 355), 10)


class SpectrumCatalogTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = self.root / "source"
        self.source.mkdir()
        self.database = self.root / "catalog.sqlite3"
        self.identity = "spectrum-test"
        self.shas = {}
        for name, color in [("safe", "#ff2020"), ("mild", "#209030"), ("private", "#3049aa"),
                            ("gray", "#888888")]:
            path = self.source / (name + ".png")
            Image.new("RGB", (120, 80), color).save(path)
            self.shas[name] = hashlib.sha256(path.read_bytes()).hexdigest()
        shutil.copyfile(self.source / "safe.png", self.source / "duplicate.png")
        with redirect_stdout(StringIO()):
            catalog.command_scan(SimpleNamespace(
                database=str(self.database), source=str(self.source), source_identity=self.identity,
            ))
        self.store = ReviewStore(str(self.database), self.identity, str(ROOT / "config/taxonomy.json"))

    def index(self, limit=0):
        with redirect_stdout(StringIO()):
            return color_spectrum.index_colors(str(self.database), self.identity, self.source,
                                               self.root / "preview", limit=limit)

    def query(self, **parameters):
        return self.store.list_spectrum({key: [str(value)] for key, value in parameters.items()})

    def test_missing_table_and_incremental_resume(self):
        before = self.query()
        self.assertEqual((before["indexedCount"], before["libraryTotal"]), (0, 4))
        self.assertEqual(self.index(limit=2)["indexed"], 2)
        self.assertEqual(self.query()["indexedCount"], 2)
        self.assertEqual(self.index()["indexed"], 2)
        self.assertEqual(self.index()["attempted"], 0)

    def test_rating_modes_achromatic_and_pagination(self):
        self.index()
        with closing(self.store.connect()) as connection, connection:
            connection.executemany("""
                INSERT INTO specialized_analysis(source_id, sha256, analysis_kind, model_id,
                    model_revision, preprocessing_version, provider, status, rating, analyzed_at, result_json)
                VALUES (?, ?, 'wd_tagger', 'test', '1', 1, 'test', 'succeeded', ?, 'now', '{}')
            """, [
                (self.store.source_id(connection), self.shas["mild"], "sensitive"),
                (self.store.source_id(connection), self.shas["private"], "explicit"),
            ])
        for rating, expected in {
            "safe": {"safe", "gray"}, "mild": {"safe", "gray", "mild"},
            "all": set(self.shas), "private": {"private"},
        }.items():
            with self.subTest(rating=rating):
                result = self.query(rating=rating)
                self.assertEqual({item["sha256"] for item in result["items"]},
                                 {self.shas[name] for name in expected})
                self.assertEqual(result["total"], len(expected))
                self.assertEqual(result["indexedCount"], 4)
        neutral, = self.query(mode="achromatic")["items"]
        self.assertEqual(neutral["sha256"], self.shas["gray"])
        self.assertEqual(self.query(mode="achromatic", minPurity=0.5)["items"], [])

        first = self.query(rating="all", limit=2, sort="purity")
        second = self.query(rating="all", limit=2, sort="purity", cursor=first["nextCursor"])
        self.assertEqual({item["sha256"] for item in first["items"] + second["items"]}, set(self.shas.values()))
        self.assertIsNone(second["nextCursor"])
        with self.assertRaises(ValueError):
            self.query(rating="safe", sort="purity", cursor=first["nextCursor"])

    def test_secondary_palette_hue_matches_across_zero(self):
        self.index()
        palette = [{"h": h, "weight": w, "c": 0.16, "l": 0.6, "hex": "#ff4818"}
                   for h, w in [(150, 0.8), (5, 0.2)]]
        with closing(self.store.connect()) as connection, connection:
            connection.execute("""
                UPDATE asset_color_spectrum SET dominant_hue_deg=150, palette_json=?
                WHERE sha256=?
            """, (json.dumps(palette), self.shas["safe"]))
        result = self.query(rating="all", mode="hue", hue=355, tolerance=10)
        self.assertEqual([item["sha256"] for item in result["items"]], [self.shas["safe"]])
        self.assertEqual(self.query(rating="all", mode="hue", hue=355, tolerance=9)["total"], 0)


if __name__ == "__main__":
    unittest.main()
