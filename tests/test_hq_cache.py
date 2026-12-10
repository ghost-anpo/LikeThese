from __future__ import annotations

import importlib.util
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest import mock

from PIL import Image


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "wsl"))

import hq_cache  # noqa: E402

SPEC = importlib.util.spec_from_file_location(
    "image_library_review_server_hq_test", ROOT / "wsl" / "review_server.py"
)
assert SPEC is not None and SPEC.loader is not None
review_server = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(review_server)


class HqCacheTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.cache = self.root / "cache"

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def _decode(self, name: str, size: tuple[int, int], *, orientation: int | None = None) -> Path:
        source = self.root / name
        image = Image.new("RGB", size, "#275d91")
        exif = Image.Exif()
        if orientation is not None:
            exif[274] = orientation
        image.save(source, exif=exif)
        target = self.root / f"out-{name}.jpg"
        ok, message = hq_cache.decode_to_hq_jpeg(source, target)
        self.assertTrue(ok, message)
        return target

    def test_downscale_preserves_aspect_ratio_and_small_images_are_not_upscaled(self) -> None:
        large = self._decode("large.jpg", (2000, 1000))
        small = self._decode("small.png", (320, 180))
        with Image.open(large) as image:
            self.assertEqual(image.size, (1280, 640))
        with Image.open(small) as image:
            self.assertEqual(image.size, (320, 180))

    def test_exif_transpose_and_atomic_replace(self) -> None:
        source = self.root / "rotated.jpg"
        image = Image.new("RGB", (40, 20), "#aa4422")
        exif = Image.Exif()
        exif[274] = 6
        image.save(source, exif=exif)
        target = self.root / "nested" / "cached.jpg"
        target.parent.mkdir()
        target.write_bytes(b"old")
        with mock.patch.object(hq_cache.os, "replace", wraps=os.replace) as replace:
            ok, message = hq_cache.decode_to_hq_jpeg(source, target)
        self.assertTrue(ok, message)
        replace.assert_called_once()
        self.assertEqual(Path(replace.call_args.args[1]), target)
        self.assertEqual(list(target.parent.glob(f".{target.name}.*.tmp")), [])
        with Image.open(target) as decoded:
            self.assertEqual(decoded.size, (20, 40))
        published = target.read_bytes()
        broken = self.root / "broken.jpg"
        broken.write_bytes(b"not an image")
        ok, _ = hq_cache.decode_to_hq_jpeg(broken, target)
        self.assertFalse(ok)
        self.assertEqual(target.read_bytes(), published)
        self.assertEqual(list(target.parent.glob(f".{target.name}.*.tmp")), [])

    def test_resolve_image_path_priority(self) -> None:
        sha = "a" * 64
        original = self.root / "original.jpg"
        preview_root = self.root / "preview"
        preview = preview_root / "thumbs" / f"{sha}.jpg"
        preview.parent.mkdir(parents=True)
        original.write_bytes(b"original")
        preview.write_bytes(b"preview")
        self.assertEqual(
            hq_cache.resolve_image_path(sha, original, preview_root, cache_root=self.cache),
            original,
        )
        self.assertEqual(
            hq_cache.resolve_image_path(
                sha, original, preview_root, cache_root=self.cache, prefer_preview=True,
            ),
            preview,
        )
        cached = hq_cache.hq_cache_path(sha, self.cache)
        cached.parent.mkdir(parents=True)
        cached.write_bytes(b"cached")
        self.assertEqual(
            hq_cache.resolve_image_path(sha, original, preview_root, cache_root=self.cache),
            cached,
        )

    def test_stats_deduplicates_active_supported_content_and_sums_cache_size(self) -> None:
        connection = sqlite3.connect(":memory:")
        connection.execute(
            """CREATE TABLE assets (
                 source_id INTEGER, sha256 TEXT, extension TEXT,
                 state TEXT, classifier_supported INTEGER
               )"""
        )
        sha_jpg = "1" * 64
        sha_heic = "2" * 64
        sha_pending = "3" * 64
        connection.executemany(
            "INSERT INTO assets VALUES (1, ?, ?, ?, ?)",
            [
                (sha_jpg, ".jpg", "active", 1),
                (sha_jpg, ".jpg", "active", 1),
                (sha_heic, ".HEIC", "active", 1),
                (sha_pending, ".png", "active", 1),
                ("4" * 64, ".heif", "missing", 1),
                ("5" * 64, ".gif", "active", 0),
            ],
        )
        for sha, payload in ((sha_jpg, b"123"), (sha_heic, b"12345"), ("9" * 64, b"xx")):
            path = hq_cache.hq_cache_path(sha, self.cache)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(payload)
        stats = hq_cache.hq_cache_stats(connection, 1, self.cache)
        self.assertEqual(stats["total"], 3)
        self.assertEqual(stats["covered"], 2)
        self.assertEqual(stats["pending"], 1)
        self.assertEqual(stats["heicTotal"], 1)
        self.assertEqual(stats["heicCovered"], 1)
        self.assertEqual(stats["heicPending"], 0)
        self.assertEqual(stats["sizeBytes"], 10)
        self.assertEqual(stats["cacheRoot"], str(self.cache))

    def test_review_task_whitelist_builds_hq_cache_command(self) -> None:
        database = self.root / "catalog.sqlite"
        manager = review_server.TaskManager({
            "windowsEntry": "image-library.ps1",
            "runtimeRoot": str(self.root / "runtime"),
            "database": str(database),
            "sourceIdentity": "fixture",
            "albums": [],
        })
        command = manager._command("hq-cache-build", {
            "limit": 37,
            "extension": "heic,heif",
            "performanceMode": "quiet",
            "force": True,
            "scope": "all",
            "classification": "categorized",
        })
        self.assertIn(str(ROOT / "wsl" / "hq_cache.py"), command)
        self.assertIn("hq-cache-build", manager.TASK_LABELS)
        self.assertEqual(command[command.index("--limit") + 1], "37")
        self.assertEqual(command[command.index("--performance-tier") + 1], "quiet")
        self.assertEqual(command[command.index("--scope") + 1], "all")
        self.assertEqual(command[command.index("--classification") + 1], "categorized")
        self.assertEqual(command.count("--extension"), 2)
        self.assertIn("--force", command)


if __name__ == "__main__":
    unittest.main()
