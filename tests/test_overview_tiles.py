"""Pre-cut tile sheets for the 全景 gallery view."""

from io import BytesIO
import sqlite3
import tempfile
import unittest
from pathlib import Path
import sys

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "wsl"))
import overview_tiles


class OverviewTileTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="overview-tiles-test-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.thumbs = self.root / "thumbs"
        self.thumbs.mkdir()
        self.db = sqlite3.connect(":memory:")
        self.db.execute("CREATE TABLE assets (id INTEGER PRIMARY KEY, source_id INTEGER, sha256 TEXT, state TEXT)")
        self.colours = {"a" * 64: (255, 0, 0), "b" * 64: (0, 0, 255)}
        # Two paths for the red picture: its tile is the smaller id. The trashed row never counts.
        self.db.executemany("INSERT INTO assets VALUES (?,?,?,?)", [
            (3, 1, "a" * 64, "active"), (9, 1, "a" * 64, "active"),
            (5, 1, "b" * 64, "active"), (1, 1, "c" * 64, "trashed"),
        ])
        for sha, colour in self.colours.items():
            Image.new("RGB", (480, 360), colour).save(self.thumbs / f"{sha}.jpg")

    def test_pictures_outside_the_rating_are_left_out(self):
        store = overview_tiles.TileStore(self.root / "tiles.sqlite3")
        for sha in self.colours:
            store.fill(sha, self.thumbs)
        args = (self.db, 1, "safe", "wide", "s", 0)
        # A cached sheet containing red must not survive a change to private.
        overview_tiles.build_sheet(*args, set(self.colours), self.thumbs, self.root, store=store)
        payload, _ = overview_tiles.build_sheet(*args, {"b" * 64}, self.thumbs, self.root,
                                                store=store, read_bytes=True)
        width, height, _ = overview_tiles.SHEETS["wide"]["s"]
        with Image.open(BytesIO(payload)) as sheet:
            pixel = sheet.getpixel((3 * width + width // 2, height // 2))
            self.assertGreater(sheet.getpixel((5 * width + width // 2, height // 2))[2], 245)
        # JPEG may shift the empty background by a step or two.
        for value, expected in zip(pixel, overview_tiles.BACKGROUND):
            self.assertLessEqual(abs(value - expected), 3)


if __name__ == "__main__":
    unittest.main()
