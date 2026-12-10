import argparse
from contextlib import closing
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "wsl"))
import catalog
import face_scanner
import hq_cache
import text_scanner
import video_frames


class Stage1PipelineTests(unittest.TestCase):
    def test_empty_face_scan_does_not_load_or_recluster(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            database = root / "catalog.sqlite3"
            with closing(catalog.connect_database(database)[0]) as db, db:
                catalog.ensure_source(db, "fixture", root)
            args = argparse.Namespace(database=database, source_identity="fixture", cluster_only=False,
                                      limit=0, force=False, scope="active", classification="all", photos_only=False)
            with patch.object(face_scanner, "run_clustering") as cluster:
                self.assertEqual(face_scanner.run_analyze(args), 0)
                cluster.assert_not_called()

    def test_png_uses_hq_cache_and_small_type_falls_back(self):
        import numpy as np

        with tempfile.TemporaryDirectory() as folder:
            original = Path(folder) / "screen.png"
            cache = original.with_suffix(".jpg")
            Image.new("RGB", (1600, 800)).save(original)
            Image.new("RGB", (1280, 640)).save(cache)
            with patch.object(hq_cache, "hq_cache_path", return_value=cache), patch.object(
                text_scanner, "load_image_bgr", return_value=np.empty((640, 1280, 3)),
            ) as load:
                _, auto_size = text_scanner.load_ocr_input(original, "a" * 64, "auto")
            load.assert_called_once_with(original)
            self.assertIsNone(auto_size)
            with patch.object(hq_cache, "hq_cache_path", return_value=cache), patch.object(
                text_scanner, "load_image_bgr", return_value=np.empty((640, 1280, 3)),
            ) as load_hq:
                _, size = text_scanner.load_ocr_input(original, "a" * 64, "hq_cache")
            load_hq.assert_called_once_with(cache)
            self.assertEqual(size, (1600, 800))
        line = dict(text="test result", score=0.99, box=[[1, 1], [100, 1], [100, 9], [1, 9]])
        self.assertTrue(text_scanner.needs_original_resolution([line], {}, {"denseTextCharacterThreshold": 90}))

    def test_combined_caches_decode_once_and_preserve_dimensions(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            original = root / "source.png"
            Image.new("RGB", (1440, 720)).save(original)
            with patch.object(hq_cache.Image, "open", wraps=hq_cache.Image.open) as open_image:
                self.assertTrue(hq_cache.decode_to_hq_jpeg(original, root / "hq.jpg",
                                                          thumbnail=root / "thumb.jpg")[0])
                open_image.assert_called_once_with(original)
            with Image.open(root / "hq.jpg") as hq, Image.open(root / "thumb.jpg") as thumb:
                self.assertEqual(hq.size, (1280, 640))
                self.assertEqual(thumb.size, (480, 240))

    def test_default_video_profiles_share_frames_across_calls(self):
        def sample(path, count, side, *, fractions, sizes):
            self.assertEqual(len(fractions), 14)
            return [Image.new("RGB", (size, size // 2)) for size in sizes]

        with tempfile.TemporaryDirectory() as folder, patch.object(
            video_frames, "CACHE_ROOT", Path(folder),
        ), patch.object(video_frames, "_av_frames", side_effect=sample) as decode:
            self.assertEqual(len(video_frames.extract_video_frames("sample.mov", sha256="a" * 64)), 8)
            frames = video_frames.extract_video_frames("sample.mov", num_frames=6, max_side=640, sha256="a" * 64)
            self.assertEqual([frame.size for frame in frames], [(640, 320)] * 6)
            decode.assert_called_once()
