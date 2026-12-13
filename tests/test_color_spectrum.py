from __future__ import annotations

from contextlib import closing, redirect_stdout
import hashlib
from io import StringIO
from pathlib import Path
import shutil
import sys
import tempfile
from types import SimpleNamespace
import unittest

from unittest.mock import patch

from PIL import Image


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "wsl"))

import catalog
import color_spectrum
import plugins
from review_server import ReviewStore


class SpectrumCatalogTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.enterContext(patch.object(plugins, "_data_directory", return_value=self.root))
        self.enterContext(patch.object(plugins, "installed", return_value=False))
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

    def test_rating_modes_achromatic_and_pagination(self):
        self.index()
        with closing(self.store.connect()) as connection, connection:
            connection.executemany("""
                INSERT INTO specialized_analysis(source_id, sha256, analysis_kind, model_id,
                    model_revision, preprocessing_version, provider, status, rating, analyzed_at, result_json)
                VALUES (?, ?, 'wd_tagger', 'SmilingWolf/wd-eva02-large-tagger-v3', '1', 1, 'test', 'succeeded', ?, 'now', '{}')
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


if __name__ == "__main__":
    unittest.main()
