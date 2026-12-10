"""Pre-cut tile sheets for the 全景 gallery view."""

from io import BytesIO
import sqlite3
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest import mock
from pathlib import Path

from PIL import Image

import background_prep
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

    def test_tile_numbers_use_the_smallest_active_id(self):
        self.assertEqual(overview_tiles.tile_numbers(self.db, 1), {"a" * 64: 3, "b" * 64: 5})

    def test_sheet_places_each_picture_in_its_cell_and_is_reused(self):
        path, signature = overview_tiles.build_sheet(self.db, 1, "all", "square", "s", 0, None, self.thumbs, self.root)
        width, height, columns = overview_tiles.SHEETS["square"]["s"]
        with Image.open(path) as sheet:
            self.assertEqual(sheet.size, (width * columns, height * columns))
            red = sheet.getpixel((3 * width + width // 2, height // 2))
            blue = sheet.getpixel((5 * width + width // 2, height // 2))
        self.assertGreater(red[0], 200)
        self.assertGreater(blue[2], 200)
        stamp = path.stat().st_mtime_ns
        again, same = overview_tiles.build_sheet(self.db, 1, "all", "square", "s", 0, None, self.thumbs, self.root)
        self.assertEqual((again, same), (path, signature))
        self.assertEqual(path.stat().st_mtime_ns, stamp)

    def test_pictures_outside_the_rating_are_left_out(self):
        path, _ = overview_tiles.build_sheet(self.db, 1, "safe", "wide", "s", 0, {"b" * 64}, self.thumbs, self.root)
        width, height, _ = overview_tiles.SHEETS["wide"]["s"]
        with Image.open(path) as sheet:
            pixel = sheet.getpixel((3 * width + width // 2, height // 2))
        # JPEG may shift the empty background by a step or two.
        for value, expected in zip(pixel, overview_tiles.BACKGROUND):
            self.assertLessEqual(abs(value - expected), 3)

    def test_tiles_come_back_in_the_order_asked(self):
        store = overview_tiles.TileStore(self.root / "tiles.sqlite3")
        wanted = ["b" * 64, "f" * 64, "a" * 64]  # "f" has no thumbnail yet
        tiles = store.fetch(wanted, "wide", "l", self.thumbs)
        self.assertEqual(set(tiles), {"a" * 64, "b" * 64})
        packed = overview_tiles.pack(tiles, wanted)
        at, found = 0, []
        for _ in wanted:
            length = int.from_bytes(packed[at:at + 4], "big")
            found.append(packed[at + 4:at + 4 + length])
            at += 4 + length
        self.assertEqual(at, len(packed))
        self.assertEqual(found[1], b"")
        with Image.open(BytesIO(found[0])) as blue, Image.open(BytesIO(found[2])) as red:
            self.assertEqual(blue.size, overview_tiles.TIERS["wide"]["l"])
            self.assertGreater(blue.getpixel((10, 10))[2], 200)
            self.assertGreater(red.getpixel((10, 10))[0], 200)
        # Kept: a second request reads them back without the thumbnails.
        for path in self.thumbs.iterdir():
            path.unlink()
        self.assertEqual(store.fetch(wanted, "wide", "l", self.thumbs), tiles)

    def test_fill_cuts_every_size_once(self):
        store = overview_tiles.TileStore(self.root / "tiles.sqlite3")
        self.assertEqual(store.fill("a" * 64, self.thumbs), 4)
        self.assertEqual(store.fill("f" * 64, self.thumbs), 0)
        self.assertEqual(store.complete(), {"a" * 64})
        with Image.open(BytesIO(store.fetch(["a" * 64], "square", "m", self.thumbs)["a" * 64])) as tile:
            self.assertEqual(tile.size, overview_tiles.TIERS["square"]["m"])

    def test_cancelled_sheet_writes_nothing(self):
        stop = threading.Event()
        stop.set()
        path, _ = overview_tiles.build_sheet(self.db, 1, "all", "square", "s", 0, None, self.thumbs, self.root,
                                             cancel=stop)
        self.assertIsNone(path)
        self.assertFalse(overview_tiles.sheet_path(self.root, 1, "all", "square", "s", 0).exists())


class BackgroundPrepTests(unittest.TestCase):
    """The background worker rests between steps, steps aside for tasks and stops when switched off."""

    def make(self, busy=False):
        database = sqlite3.connect(":memory:", check_same_thread=False)
        database.execute("CREATE TABLE project_preferences (key TEXT PRIMARY KEY, value TEXT NOT NULL)")

        class Store:
            def connect(self):
                return Shared(database)

            connect_readonly = connect

        class Shared:  # closing() must not close the one in-memory database
            def __init__(self, db):
                self.db = db

            def __getattr__(self, name):
                return getattr(self.db, name)

            def __enter__(self):
                return self.db.__enter__()

            def __exit__(self, *details):
                return self.db.__exit__(*details)

            def close(self):
                pass

        manager = SimpleNamespace(process=object() if busy else None)
        app = SimpleNamespace(store=Store(), library_lock=threading.RLock(), _task_managers=lambda: [manager])
        return background_prep.BackgroundPrep(app), database, manager

    def test_switching_off_stops_between_steps_and_is_remembered(self):
        prep, database, _ = self.make()
        stop = threading.Event()
        seen = []

        def work(item):
            seen.append(item)
            if item == 2:
                stop.set()

        with mock.patch.object(background_prep, "STEP_SECONDS", 0):
            self.assertFalse(prep._steps(stop, "缩略图", list(range(10)), work))
        self.assertEqual(seen, [0, 1, 2])
        prep._round = lambda stop: stop.wait(30) and False
        prep.set_enabled(True)
        self.assertEqual(database.execute("SELECT value FROM project_preferences").fetchone()[0], "on")
        started = time.monotonic()
        status = prep.set_enabled(False)
        self.assertLess(time.monotonic() - started, 2)
        self.assertEqual((status["enabled"], status["state"]), (False, "off"))
        self.assertFalse(prep.thread.is_alive())

    def test_waits_while_a_task_runs(self):
        prep, _, manager = self.make(busy=True)
        stop = threading.Event()
        result = []
        worker = threading.Thread(target=lambda: result.append(prep._rest(stop, 0)))
        with mock.patch.object(background_prep, "REST", 0):
            worker.start()
            time.sleep(0.2)
            self.assertEqual(prep.snapshot()["state"], "paused")
            manager.process = None
            worker.join(6)
        self.assertEqual(result, [True])
        self.assertEqual(prep.snapshot()["state"], "working")


if __name__ == "__main__":
    unittest.main()
