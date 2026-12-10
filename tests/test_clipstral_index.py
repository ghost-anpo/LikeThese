from __future__ import annotations

import hashlib
import io
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing, nullcontext, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "wsl"))

import catalog
import clipstral_index as clip
import ocr_semantic_index as ocr
import review_server
import semantic_index as semantic
from library_scope import ScopeViolation, worker_connection


def vector(dim, index=0):
    return [float(i == index) for i in range(dim)]


class ClipstralTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        source = self.root / "source"
        source.mkdir()
        self.database = self.root / "catalog.sqlite3"
        self.shas = {}
        for name, contents in {
            "walking.MOV": b"walking", "walking-copy.mov": b"walking", "ride.mp4": b"ride",
            "edit.aae": b"edit metadata", "panorama.jpg": b"panorama", "square.png": b"square",
        }.items():
            (source / name).write_bytes(contents)
            self.shas[name] = hashlib.sha256(contents).hexdigest()
        with redirect_stdout(io.StringIO()):
            catalog.command_scan(SimpleNamespace(
                database=str(self.database), source=str(source), source_identity="clipstral-fixture",
            ))
        self.db = sqlite3.connect(self.database)
        self.addCleanup(self.db.close)
        self.source = catalog.get_source_id(self.db, "clipstral-fixture")
        with self.db:
            self.db.executemany(
                """INSERT INTO asset_metadata
                   (source_id, sha256, status, extractor_version, width, height, extracted_at)
                   VALUES (?, ?, 'ok', 1, ?, ?, 'now')""",
                [(self.source, self.shas[name], width, height) for name, width, height in
                 [("panorama.jpg", 600, 1200), ("square.png", 300, 300)]],
            )
        self.config = {
            "windowsEntry": "image-library.ps1", "runtimeRoot": str(self.root / "runtime"),
            "database": str(self.database), "sourceIdentity": "clipstral-fixture",
            "port": 0, "token": "a" * 32, "assetsRoot": str(self.root),
            "previewRoot": str(self.root / "preview"), "taxonomyPath": str(ROOT / "config/taxonomy.json"),
        }

    def candidates(self, mode="videos", **kwargs):
        return {row["sha256"]: row["is_video"] for row in clip.select_candidates(self.db, self.source, mode, **kwargs)}

    def insert(self, model, items):
        with self.db:
            semantic.upsert_embeddings(self.db, self.source, model, items, catalog.utc_now())

    def test_candidates_deduplicate_videos_and_exclude_edit_metadata(self):
        walking, ride = self.shas["walking.MOV"], self.shas["ride.mp4"]
        panorama, square = self.shas["panorama.jpg"], self.shas["square.png"]
        self.assertEqual(self.candidates(), {walking: True, ride: True})
        self.assertEqual(self.candidates("long_images"), {panorama: False})
        self.assertEqual(self.candidates("all"), {walking: True, ride: True, panorama: False, square: False})
        self.assertEqual(len(self.candidates(limit=1)), 1)
        self.assertEqual(self.candidates(classification="categorized"), {})
        with self.db:
            self.db.execute("UPDATE assets SET state = 'missing' WHERE sha256 = ?", (ride,))
            batch = self.db.execute(
                """INSERT INTO archive_batches(source_id, name, archive_root, created_at, updated_at)
                   VALUES (?, 'batch', ?, 'now', 'now')""", (self.source, str(self.root)),
            ).lastrowid
            self.db.execute(
                """INSERT INTO archive_items(batch_id, source_id, sha256, original_relative_path, state)
                   VALUES (?, ?, ?, 'ride.mp4', 'archived')""", (batch, self.source, ride),
            )
        self.assertEqual(self.candidates(), {walking: True})
        self.assertEqual(self.candidates(scope="archived"), {ride: True})
        self.assertEqual(self.candidates(scope="all"), {walking: True, ride: True})

    def test_status_and_upsert_coexist_with_siglip(self):
        walking, panorama = self.shas["walking.MOV"], self.shas["panorama.jpg"]
        self.insert(semantic.DEFAULT_MODEL_ID, [(panorama, vector(1152))])
        self.assertFalse(clip.clipstral_status(self.db, self.source)["ready"])
        self.assertIn(panorama, self.candidates("long_images"))
        self.insert(clip.MODEL_ID, [(walking, vector(1024)), (panorama, vector(1024))])
        self.assertEqual(clip.clipstral_status(self.db, self.source), {
            "videoIndexed": 1, "videoTotal": 2, "imageIndexed": 1, "imageTotal": 2,
            "totalIndexed": 2, "modelId": clip.MODEL_ID, "ready": True,
        })
        self.assertNotIn(walking, self.candidates())
        self.assertIn(walking, self.candidates(force=True))
        self.assertEqual(self.candidates("long_images"), {})
        self.assertEqual(dict(self.db.execute(
            "SELECT model_id, dim FROM asset_embeddings WHERE source_id = ? AND sha256 = ?",
            (self.source, panorama),
        )), {clip.MODEL_ID: 1024, semantic.DEFAULT_MODEL_ID: 1152})

    def test_cached_search_returns_videos_and_respects_space(self):
        walking, ride, panorama = (self.shas[name] for name in ("walking.MOV", "ride.mp4", "panorama.jpg"))
        self.insert(clip.MODEL_ID, [(walking, vector(1024)), (ride, vector(1024)), (panorama, vector(1024))])
        with self.db:
            self.db.execute("UPDATE assets SET sensitivity = 'adult' WHERE sha256 = ?", (ride,))
        app = review_server.ReviewApplication(self.config)
        with (
            patch.object(ocr, "DEFAULT_INDEX_DB", self.root / "absent.sqlite3"),
            patch.object(app.clipstral_encoder, "encode", return_value=vector(1024)) as encode,
            patch.object(semantic, "_normalized_matrices", wraps=semantic._normalized_matrices) as matrices,
        ):
            self.assertTrue(app.semantic_status()["clipstralStatus"]["ready"])
            self.assertEqual(app.store.queue_overview()["clipstralStatus"]["videoIndexed"], 2)
            encode.assert_not_called()
            safe = app.semantic_search("街头散步", 10, 0.2, space="sfw")
            private = app.semantic_search("街头散步", 10, 0.2, space="nsfw")
            encode.assert_called_with("街头散步", clip.MODEL_ID)
            matrices.assert_called_once()
        self.assertTrue(safe["ready"])
        self.assertEqual({item["sha256"]: item["matchSource"] for item in safe["items"]},
                         {walking: "视频语义", panorama: "高清画面"})
        self.assertEqual({item["sha256"]: item["matchSource"] for item in private["items"]}, {ride: "视频语义"})
        self.assertEqual(next(item["extension"] for item in safe["items"] if item["sha256"] == walking), ".mov")

    def test_visual_similar_prefers_clipstral_and_crosses_media_within_each_space(self):
        pairs = [
            ("sfw", self.shas["panorama.jpg"], self.shas["walking.MOV"]),
            ("nsfw", self.shas["square.png"], self.shas["ride.mp4"]),
        ]
        self.insert(clip.MODEL_ID, [(sha, vector(1024)) for _, photo, video in pairs for sha in (photo, video)])
        self.insert(semantic.DEFAULT_MODEL_ID, [(photo, vector(1152)) for _, photo, _ in pairs])
        with self.db:
            self.db.execute("UPDATE assets SET sensitivity = 'adult' WHERE sha256 IN (?, ?)", pairs[1][1:])
        app = review_server.ReviewApplication(self.config)
        for space, photo, video in pairs:
            for target, expected in ((photo, video), (video, photo)):
                with self.subTest(space=space, target=target):
                    result = app.visual_similar(target, 10, space=space)
                    self.assertTrue(result["ready"])
                    self.assertEqual(result["modelId"], clip.MODEL_ID)
                    self.assertEqual([item["sha256"] for item in result["items"]], [expected])

    def test_visual_similar_falls_back_to_siglip_for_unindexed_target(self):
        photo, similar, video = (self.shas[name] for name in ("panorama.jpg", "square.png", "walking.MOV"))
        self.insert(clip.MODEL_ID, [(video, vector(1024))])
        self.insert(semantic.DEFAULT_MODEL_ID, [(sha, vector(1152)) for sha in (photo, similar, video)])
        app = review_server.ReviewApplication(self.config)
        result = app.visual_similar(photo, 10, space="sfw")
        self.assertTrue(result["ready"])
        self.assertEqual(result["modelId"], semantic.DEFAULT_MODEL_ID)
        self.assertEqual([item["sha256"] for item in result["items"]], [similar])

    def test_clipstral_first_hit_outranks_siglip_first_hit(self):
        matches = ocr.fuse_ocr_and_visual([], [], [("a-siglip", 1.0)], clipstral_rank=["z-clipstral"])
        self.assertEqual([sha for sha, _ in matches], ["z-clipstral", "a-siglip"])

    def test_smart_collection_ranks_clipstral_video_first_and_skips_ocr(self):
        video = self.shas["walking.MOV"]
        self.insert(clip.MODEL_ID, [(video, vector(1024))])
        self.insert(semantic.DEFAULT_MODEL_ID, [(self.shas["square.png"], vector(1152))])
        app = review_server.ReviewApplication(self.config)
        with (
            patch.object(app.clipstral_encoder, "encode", return_value=vector(1024)),
            patch.object(app, "encode_semantic_query", side_effect=[vector(1152), None]),
            patch.object(ocr, "index_status", return_value={"ready": True, "modelId": "synthetic-ocr"}),
            patch.object(app.ocr_encoder, "encode", side_effect=AssertionError) as encode_ocr,
            patch.object(ocr, "search_ocr_index", side_effect=AssertionError) as search_ocr,
        ):
            for _ in range(2):
                result = app.semantic_search("猫咪与宠物", 1, 0.2, collection=True, space="sfw")
                self.assertTrue(result["ready"])
                self.assertEqual([(item["sha256"], item["matchSource"]) for item in result["items"]],
                                 [(video, "视频语义")])
            encode_ocr.assert_not_called()
            search_ocr.assert_not_called()

    def test_fuses_clipstral_with_ocr_and_siglip(self):
        walking, panorama, square = (self.shas[name] for name in ("walking.MOV", "panorama.jpg", "square.png"))
        self.insert(clip.MODEL_ID, [(walking, vector(1024)), (panorama, vector(1024))])
        self.insert(semantic.DEFAULT_MODEL_ID, [(panorama, vector(1152))])
        app = review_server.ReviewApplication(self.config)
        with (
            patch.object(app.clipstral_encoder, "encode", return_value=vector(1024)),
            patch.object(app, "encode_semantic_query", return_value=vector(1152)),
            patch.object(app.ocr_encoder, "encode", return_value=[1]),
            patch.object(ocr, "index_status", return_value={"ready": True, "modelId": "synthetic-ocr"}),
            patch.object(ocr, "search_ocr_index", return_value=(
                [(square, 10.0)], [(square, 1.0)], {square: {"exactId": True}},
            )) as search_ocr,
        ):
            result = app.semantic_search("编号 AX-2025-Z9", 10, 0.2, space="sfw")
        self.assertNotIn(walking, search_ocr.call_args.kwargs["allowed_shas"])
        self.assertEqual(result["items"][0]["sha256"], square)
        self.assertEqual(result["items"][0]["matchSource"], "编号完全相符")
        self.assertEqual({item["sha256"]: item["matchSource"] for item in result["items"][1:]},
                         {walking: "视频语义", panorama: "高清画面"})

    def test_task_generates_whitelisted_command(self):
        manager = review_server.TaskManager(self.config)
        self.assertIn("clipstral-index", {task["name"] for task in manager.specs()})
        self.assertIn("clipstral-index", review_server.TASK_CAPABILITIES)
        with patch.object(clip, "python_executable", return_value="/synthetic/python"):
            command = manager._command("clipstral-index", {
                "mediaMode": "long_images", "limit": 11, "performance": "quiet", "force": True,
                "scope": "archived", "classification": "categorized",
            })
        self.assertEqual(command[command.index("/synthetic/python") + 1:], [
            str(ROOT / "wsl/clipstral_index.py"),
            "--database", str(self.database), "--source-identity", "clipstral-fixture",
            "--preview-root", self.config["previewRoot"], "--media-mode", "long_images",
            "--limit", "11", "--performance-tier", "quiet", "--scope", "archived",
            "--classification", "categorized", "--force",
        ])
        default = manager._command("clipstral-index", {})
        self.assertEqual(default[default.index("--media-mode") + 1], "videos")
        with self.assertRaises(ValueError):
            manager._command("clipstral-index", {"mediaMode": "unknown"})

    def test_default_cli_commits_video_batches_and_reports_progress(self):
        encoder = Mock()
        encoder.encode_video.return_value = vector(1024)
        frame = Image.new("RGB", (8, 4))
        output = io.StringIO()
        with (
            patch.object(clip, "ClipstralEncoder", return_value=encoder),
            patch.object(clip, "extract_video_frames", return_value=[frame]) as extract,
            patch.object(clip.signal, "signal"),
            redirect_stdout(output),
        ):
            self.assertEqual(clip.main([
                "--database", str(self.database), "--source-identity", "clipstral-fixture",
                "--batch-size", "1", "--performance-tier", "full",
            ]), 0)
        self.assertEqual(extract.call_count, 2)
        encoder.encode_images.assert_not_called()
        self.assertEqual(clip.clipstral_status(self.db, self.source)["totalIndexed"], 2)
        prefix = clip.timing_events.EVENT_PREFIX + " "
        events = [json.loads(line.removeprefix(prefix)) for line in output.getvalue().splitlines()
                  if line.startswith(prefix)]
        self.assertEqual([event["index"] for event in events if event["type"] == "item"], [1, 2])
        self.assertTrue(all(event["analysisKind"] == "clipstral_index" and event["task"] == "clipstral-index"
                            for event in events))

    def test_image_index_passes_multiple_decoded_images_to_encoder(self):
        encoder = Mock()
        encoder.encode_images.return_value = [vector(1024), vector(1024)]
        output = io.StringIO()
        clock = SimpleNamespace(monotonic=Mock(side_effect=[0.0, 1.0, 5.0, 6.0]))
        rows = [{"sha256": f"{index:064x}", "is_video": False} for index in (1, 2)]
        with (
            patch.object(clip, "candidate_plan", return_value=(rows, 0)),
            patch.object(clip, "_asset_path", return_value=self.database),
            patch.object(clip, "_read_image", side_effect=[Image.new("RGB", (12, 4)), Image.new("RGB", (4, 12))]),
            patch.object(clip, "ClipstralEncoder", return_value=encoder),
            patch.object(clip.signal, "signal"),
            patch.object(clip, "time", clock),
            redirect_stdout(output),
        ):
            self.assertEqual(clip.main([
                "--database", str(self.database), "--source-identity", "clipstral-fixture",
                "--media-mode", "long_images", "--batch-size", "2", "--performance-tier", "full",
            ]), 0)
        encoder.encode_images.assert_called_once()
        self.assertEqual([image.size for image in encoder.encode_images.call_args.args[0]], [(12, 4), (4, 12)])
        prefix = clip.timing_events.EVENT_PREFIX + " "
        events = [json.loads(line.removeprefix(prefix)) for line in output.getvalue().splitlines()
                  if line.startswith(prefix)]
        self.assertEqual([(e["unit"], e["seconds"]) for e in events if e["type"] == "item"],
                         [(clip.BATCH_TIMING_UNIT, 2.0)] * 2)

    def test_oversized_image_does_not_abort_indexing(self):
        oversized = self.shas["panorama.jpg"]
        valid = self.shas["square.png"]
        rows = [{"sha256": sha, "is_video": False} for sha in (oversized, valid)]
        encoder = Mock()
        encoder.encode_images.return_value = [vector(1024)]
        output = io.StringIO()
        with (
            patch.object(clip, "candidate_plan", return_value=(rows, 0)),
            patch.object(clip, "_asset_path", return_value=self.database),
            patch.object(clip, "_read_image", side_effect=[
                Image.DecompressionBombError("image exceeds pixel limit"), Image.new("RGB", (4, 4)),
            ]),
            patch.object(clip, "ClipstralEncoder", return_value=encoder),
            patch.object(clip.signal, "signal"),
            redirect_stdout(output),
        ):
            self.assertEqual(clip.main([
                "--database", str(self.database), "--source-identity", "clipstral-fixture",
                "--media-mode", "all", "--batch-size", "1", "--performance-tier", "full",
            ]), 0)
        self.assertEqual(self.db.execute("SELECT sha256 FROM asset_embeddings").fetchall(), [(valid,)])
        prefix = clip.timing_events.EVENT_PREFIX + " "
        events = [json.loads(line.removeprefix(prefix)) for line in output.getvalue().splitlines()
                  if line.startswith(prefix)]
        items = [event for event in events if event["type"] == "item"]
        self.assertEqual([item["status"] for item in items], ["failed", "succeeded"])
        self.assertEqual(items[0]["errorCode"], "DecompressionBombError")

    def test_unrelated_database_abort_is_a_batch_failure(self):
        rows = [{"sha256": self.shas[name], "is_video": False} for name in ("panorama.jpg", "square.png")]
        with self.db:
            self.db.execute(f"""
                CREATE TRIGGER reject_embedding BEFORE INSERT ON asset_embeddings
                WHEN NEW.sha256 = '{rows[1]["sha256"]}'
                BEGIN SELECT RAISE(ABORT, 'fixture write failure'); END
            """)
        encoder = Mock()
        encoder.encode_images.return_value = [vector(4), vector(4)]
        args = SimpleNamespace(database=str(self.database), source_identity="clipstral-fixture",
            media_mode="all", performance_tier="full", batch_size=2, force=False, scope="active",
            classification="all", limit=0, preview_root=self.root / "preview")
        with (
            patch.object(clip, "candidate_plan", return_value=(rows, 0)),
            patch.object(clip, "_asset_path", return_value=self.database),
            patch.object(clip, "_read_image", return_value=Image.new("RGB", (4, 4))),
            patch.object(clip, "ClipstralEncoder", return_value=encoder),
            redirect_stdout(io.StringIO()) as output,
        ):
            with self.assertRaisesRegex(sqlite3.IntegrityError, "fixture write failure"):
                clip._index(args, lambda: False)
        self.assertFalse(self.db.execute("SELECT 1 FROM asset_embeddings").fetchone())
        self.assertNotIn('"status":"succeeded"', output.getvalue())

    def test_ipad_resume_keeps_commits_after_new_shared_sha(self):
        source = self.root / "source"
        (source / "iPad/nested").mkdir(parents=True)
        (source / "OPPO").mkdir()
        hashes = {}
        for index, name in enumerate(("normal", "shared", "racing", "later", "oversized", "remaining")):
            path = source / "iPad/nested" / (name + ".png")
            Image.new("RGB", (120, 100) if name == "oversized" else (4, 4), (index, 40, 50)).save(path)
            hashes[name] = catalog.hash_file(path)
        for stem, origin in (("iPad/copy", "normal"), ("OPPO/shared", "shared")):
            (source / (stem + ".png")).write_bytes((source / "iPad/nested" / (origin + ".png")).read_bytes())

        def scan():
            with redirect_stdout(io.StringIO()):
                catalog.command_scan(SimpleNamespace(database=str(self.database), source=str(source),
                    source_identity="clipstral-fixture"))

        scan()
        environment = {
            "IMAGE_LIBRARY_REVIEW_SUB_SCOPE": "iPad",
            "IMAGE_LIBRARY_REVIEW_CATALOG": str(self.database),
            "IMAGE_LIBRARY_REVIEW_IDENTITY": "clipstral-fixture",
            "IMAGE_LIBRARY_REVIEW_SOURCE_ID": str(self.source),
        }
        names = {sha: name for name, sha in hashes.items()}
        encoded = []
        def encode(images):
            encoded.extend(image.getpixel((0, 0))[0] for image in images)
            if not (source / "OPPO/racing.png").exists():
                (source / "OPPO/racing.png").write_bytes((source / "iPad/nested/racing.png").read_bytes())
                # Simulate a catalog update by another connection during inference.
                with self.db:
                    self.db.execute("""
                        INSERT INTO assets (source_id, relative_path, size_bytes, mtime_ns, sha256, extension,
                            media_kind, classifier_supported, state, first_seen_at, last_seen_at,
                            last_seen_run_id, classification_status)
                        SELECT source_id, 'OPPO/racing.png', size_bytes, mtime_ns, sha256, extension, media_kind,
                            classifier_supported, state, first_seen_at, last_seen_at, last_seen_run_id,
                            classification_status FROM assets WHERE relative_path='iPad/nested/racing.png'
                    """)
            return [vector(4)] * len(images)

        encoder = SimpleNamespace(encode_images=encode)
        args = SimpleNamespace(database=str(self.database), source_identity="clipstral-fixture",
            media_mode="all", performance_tier="full", batch_size=3, force=False, scope="active",
            classification="all", limit=0, preview_root=self.root / "preview")
        with (
            patch.dict(os.environ, environment),
            patch.object(clip, "ClipstralEncoder", return_value=encoder),
            patch.object(Image, "MAX_IMAGE_PIXELS", 1000),
            redirect_stdout(io.StringIO()) as output,
        ):
            with closing(worker_connection(self.database, readonly=True)) as db:
                plan, skipped = clip.candidate_plan(db, self.source, "all")
                limited, _ = clip.candidate_plan(db, self.source, "all", 1)
            self.assertEqual(skipped, 1)
            self.assertEqual(limited, plan[:1])
            self.assertEqual({row["sha256"] for row in plan}, set(hashes.values()) - {hashes["shared"]})
            # Stop after the first committed batch, leaving additional work for restart.
            clip._index(args, lambda: bool(encoded))
            saved = {row[0] for row in self.db.execute("SELECT sha256 FROM asset_embeddings")}
            self.assertEqual(saved, {row["sha256"] for row in plan[:3]} - {hashes["racing"], hashes["oversized"]})
            with closing(worker_connection(self.database, readonly=True)) as db:
                rest, skipped = clip.candidate_plan(db, self.source, "all")
            self.assertEqual({row["sha256"] for row in rest},
                             set(hashes.values()) - saved - {hashes["shared"], hashes["racing"]})
            self.assertEqual(skipped, 2)
            clip._index(args, lambda: False)
            with closing(worker_connection(self.database)) as db, db:
                with self.assertRaises(ScopeViolation):
                    semantic.upsert_embeddings(db, self.source, clip.MODEL_ID, [(hashes["racing"], vector(4))], "now")
        self.assertEqual({names[sha] for (sha,) in self.db.execute("SELECT sha256 FROM asset_embeddings")},
                         {"normal", "later", "remaining"})
        self.assertIn("DecompressionBombError", output.getvalue())
        self.assertIn("scope_changed", output.getvalue())



class MediaTests(unittest.TestCase):
    def test_seek_uses_midpoints_and_preserves_aspect_ratio(self):
        stream = SimpleNamespace(time_base=0.01, duration=800, start_time=100, metadata={})
        frame = SimpleNamespace(pts=900, to_image=lambda: Image.new("RGB", (1200, 400)))
        container = MagicMock()
        container.__enter__.return_value = container
        container.streams.video = [stream]
        container.decode.side_effect = lambda _: iter([frame])
        with patch.dict(sys.modules, {"av": SimpleNamespace(open=lambda _: container)}):
            frames = clip.extract_video_frames("synthetic.mov")
        self.assertEqual([call.args[0] for call in container.seek.call_args_list], list(range(150, 900, 100)))
        self.assertEqual([image.size for image in frames], [(768, 256)] * 8)

    def test_video_encoder_uses_native_clip_and_falls_back_to_normalized_mean(self):
        frames = [Image.new("RGB", (8, 4)), Image.new("RGB", (8, 4))]
        encoder = clip.ClipstralEncoder.__new__(clip.ClipstralEncoder)
        encoder.torch = SimpleNamespace(stack=tuple, inference_mode=nullcontext, is_tensor=lambda _: False)
        encoder.model = SimpleNamespace(get_video_features=Mock(return_value="native"))
        encoder.image_processor = Mock(return_value={"pixel_values": [1, 2]})
        encoder._vectors = Mock(return_value=[[1, 0]])
        self.assertEqual(encoder.encode_video(frames), [1, 0])
        encoder.image_processor.assert_called_once_with(frames, size=224)
        encoder.model.get_video_features.assert_called_once_with([(1, 2)])

        encoder.model.get_video_features.side_effect = NotImplementedError
        encoder.encode_images = Mock(return_value=[[1, 0], [0, 1]])
        pooled = encoder.encode_video(frames)
        self.assertAlmostEqual(pooled[0], 2 ** -0.5)
        self.assertAlmostEqual(pooled[1], 2 ** -0.5)

    def test_ffmpeg_fallback_and_persistent_query_protocol(self):
        png = io.BytesIO()
        Image.new("RGB", (8, 4)).save(png, "PNG")
        with (
            patch("video_frames._av_frames", side_effect=OSError),
            patch.object(clip.subprocess, "run", side_effect=[
                SimpleNamespace(stdout=b'{"format": {"duration": "4"}}'),
                SimpleNamespace(stdout=png.getvalue()), SimpleNamespace(stdout=png.getvalue()),
            ]) as run,
        ):
            frames = clip.extract_video_frames("synthetic.mov", num_frames=2)
        self.assertEqual([image.size for image in frames], [(8, 4), (8, 4)])
        self.assertEqual([call.args[0][call.args[0].index("-ss") + 1] for call in run.call_args_list[1:]],
                         ["1.000000", "3.000000"])

        output = io.StringIO()
        with (
            patch.object(clip, "ClipstralEncoder", return_value=SimpleNamespace(encode_text=lambda text: [len(text)])) as encoder,
            patch.object(sys, "stdin", io.StringIO('"abc"\n"de"\n')),
            redirect_stdout(output),
        ):
            self.assertEqual(clip.main(["--query-worker"]), 0)
        encoder.assert_called_once()
        self.assertEqual([json.loads(line) for line in output.getvalue().splitlines()], [{"vector": [3]}, {"vector": [2]}])


if __name__ == "__main__":
    unittest.main()
