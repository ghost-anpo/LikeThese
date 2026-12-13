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
from worker_handoff import ResultBatches, WorkerHandoff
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
            semantic.ensure_prompt_cache(self.db)
            self.db.execute("INSERT INTO zero_shot_prompt_cache VALUES (?, ?, '{}')", (clip.MODEL_ID, semantic.prompt_key()))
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
        self.insert("google/siglip2-so400m-patch14-384", [(photo, vector(1152)) for _, photo, _ in pairs])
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

    def run_index(self, flags):
        handoff = WorkerHandoff(self.database, self.root / "worker-run")
        command, _ = handoff.prepare(["--database", str(self.database), *flags], {})
        result = clip.main(command)
        handoff.finish()
        return result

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
        handoff = WorkerHandoff(self.database, self.root / "worker-run")
        handoff.prepare(["--database", str(self.database)], {})
        args = SimpleNamespace(database=handoff.directory / "catalog.sqlite3", worker_run=handoff.directory, source_identity="clipstral-fixture",
            media_mode="all", performance_tier="full", batch_size=2, force=False, scope="active",
            classification="all", limit=0, preview_root=self.root / "preview")
        with (
            patch.object(clip, "candidate_plan", return_value=(rows, 0)),
            patch.object(clip, "_asset_path", return_value=self.database),
            patch.object(clip, "_read_image", return_value=Image.new("RGB", (4, 4))),
            patch.object(clip, "ClipstralEncoder", return_value=encoder),
            redirect_stdout(io.StringIO()) as output,
        ):
            clip._index(args, lambda: False)
            with self.assertRaisesRegex(sqlite3.IntegrityError, "fixture write failure"):
                handoff.finish()
        self.assertFalse(self.db.execute("SELECT 1 FROM asset_embeddings").fetchone())
        self.assertEqual(len(list(handoff.directory.glob("*.done"))), 1)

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
            def run_scoped(name, stopped):
                handoff = WorkerHandoff(self.database, self.root / name, source_id=self.source, scope="iPad")
                command, env = handoff.prepare(["--database", str(self.database)], environment)
                args.database, args.worker_run = command[1], handoff.directory
                with patch.dict(os.environ, env):
                    clip._index(args, stopped)
                handoff.finish()

            # Make the first batch ready before stopping, as in a longer run.
            def publish_item(batch, count=1):
                batch.close(publish=True)

            with patch.object(ResultBatches, "item", publish_item):
                run_scoped("first", lambda: bool(encoded))
            saved = {row[0] for row in self.db.execute("SELECT sha256 FROM asset_embeddings")}
            self.assertEqual(saved, {row["sha256"] for row in plan[:3]} - {hashes["racing"], hashes["oversized"]})
            with closing(worker_connection(self.database, readonly=True)) as db:
                rest, skipped = clip.candidate_plan(db, self.source, "all")
            self.assertEqual({row["sha256"] for row in rest},
                             set(hashes.values()) - saved - {hashes["shared"], hashes["racing"]})
            self.assertEqual(skipped, 2)
            run_scoped("resume", lambda: False)
            with closing(worker_connection(self.database)) as db, db:
                with self.assertRaises(ScopeViolation):
                    semantic.upsert_embeddings(db, self.source, clip.MODEL_ID, [(hashes["racing"], vector(4))], "now")
        self.assertEqual({names[sha] for (sha,) in self.db.execute("SELECT sha256 FROM asset_embeddings")},
                         {"normal", "later", "remaining"})
        self.assertIn("DecompressionBombError", output.getvalue())


if __name__ == "__main__":
    unittest.main()
