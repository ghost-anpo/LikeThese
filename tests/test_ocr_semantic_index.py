import json
import io
import hashlib
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from contextlib import closing, redirect_stdout
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "wsl"))

import ocr_semantic_index as osi
import catalog
import review_server
import semantic_index


def line(text, x1, y1, x2, y2, confidence=0.9):
    return {
        "text": text,
        "confidence": confidence,
        "bbox": [[x1, y1], [x2, y1], [x2, y2], [x1, y2]],
    }


class SidecarAndChunkTests(unittest.TestCase):
    def test_loads_real_sidecar_shape_without_losing_polygon(self):
        payload = {
            "schemaVersion": 1,
            "lines": [{"text": "  hello  ", "confidence": 0.875, "box": [[1, 2], [8, 2], [8, 5], [1, 5]]}],
        }
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "one.ocr.json"
            path.write_text(json.dumps(payload), encoding="utf-8")
            loaded = osi.load_sidecar_lines(path)
        self.assertEqual(loaded[0]["text"], "hello")
        self.assertEqual(loaded[0]["bbox"], [[1.0, 2.0], [8.0, 2.0], [8.0, 5.0], [1.0, 5.0]])

    def test_short_image_is_one_chunk_with_merged_coordinates(self):
        chunks = osi.build_ocr_chunks([line("甲乙", 2, 3, 9, 7), line("hello", 0, 10, 20, 14)])
        self.assertEqual(len(chunks), 1)
        self.assertEqual((chunks[0]["lineStart"], chunks[0]["lineEnd"]), (0, 2))
        self.assertEqual(chunks[0]["bbox"], [0.0, 3.0, 20.0, 14.0])

    def test_long_image_slides_by_lines_and_preserves_overlap(self):
        lines = [line(f"line-{index}-" + "x" * 12, index, index * 10, index + 10, index * 10 + 5) for index in range(7)]
        chunks = osi.build_ocr_chunks(lines, short_char_limit=20, chunk_chars=50, overlap_lines=2)
        self.assertGreater(len(chunks), 2)
        for previous, current in zip(chunks, chunks[1:]):
            self.assertLess(current["lineStart"], previous["lineEnd"])
            self.assertGreater(current["lineStart"], previous["lineStart"])
        self.assertEqual(chunks[0]["bbox"][:2], [0.0, 0.0])
        self.assertEqual(chunks[-1]["lineEnd"], len(lines))


class RetrievalTests(unittest.TestCase):
    def test_exact_code_lexical_retrieval_beats_partial_noise(self):
        index = osi.OcrLexicalIndex()
        index.add("target", [{"text": "领取编号 AB-91X-774，请妥善保存"}])
        index.add("noise", [{"text": "AB 系列产品，编号 91，库存 774 件"}])
        self.assertEqual(index.search("AB-91X-774", limit=2)[0][0], "target")

        numeric = osi.OcrLexicalIndex()
        numeric.add("pickup", [{"text": "取件码 804271"}])
        numeric.add("other", [{"text": "库存 804 件，订单 271 件"}])
        self.assertEqual(numeric.search("804271", limit=2)[0][0], "pickup")

    def test_cross_chunk_dense_ranking_uses_image_max_similarity(self):
        records = [
            {"image_id": "one", "vector": [0.0, 1.0]},
            {"image_id": "one", "vector": [1.0, 0.0]},
            {"image_id": "two", "vector": [0.7, 0.7]},
        ]
        ranked = osi.dense_max_sim_ranking([1.0, 0.0], records)
        self.assertEqual(ranked[0][0], "one")
        self.assertAlmostEqual(ranked[0][1], 1.0)

    def test_rrf_combines_independent_lists_and_exact_code_boost(self):
        fused = osi.fuse_ocr_and_visual(
            [("code", 10.0), ("both", 2.0)],
            [("both", 0.9), ("dense", 0.8)],
            [("visual", 0.8), ("both", 0.7)],
            query="find ZX-8842", limit=4, exact_matches={"code"},
        )
        self.assertEqual(fused[0][0], "code")
        self.assertEqual({item[0] for item in fused}, {"code", "both", "dense", "visual"})

    def test_cross_lingual_dense_hit_wins_when_other_channels_are_noisy(self):
        for lexical in ([], [("noise", 0.02), ("also-noise", 0.001)]):
            with self.subTest(lexical=lexical):
                badges = {}
                fused = osi.fuse_ocr_and_visual(
                    lexical, [("japanese-screenshot", 0.55), ("noise", 0.48), ("also-noise", 0.19)],
                    [("strong-visual", 0.31), ("noise", 0.22), ("also-noise", 0.02)],
                    query="parcel collection instructions", match_sources=badges,
                )
                self.assertEqual(fused[0][0], "japanese-screenshot")
                self.assertEqual(badges["japanese-screenshot"], "文字意思相近")
                self.assertEqual(badges["noise"], "文字意思相近")
                self.assertNotIn("also-noise", badges)
                self.assertEqual(badges["strong-visual"], "画面相符")

    def test_unverified_code_overlap_does_not_get_exact_boost(self):
        fused = osi.fuse_ocr_and_visual(
            [("partial", 10), ("exact", 8)], [], [("partial", 0.45)],
            query="ZX-8842", exact_matches={"exact"},
        )
        self.assertEqual(fused[0][0], "exact")


class PersistentIndexTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        source = self.root / "images"
        source.mkdir()
        self.ocr_root = self.root / "images.ocr"
        self.ocr_root.mkdir()
        self.database = self.root / "catalog.sqlite3"
        self.index = self.root / "ocr-index.sqlite3"
        self.target = hashlib.sha256(b"target image").hexdigest()
        self.noise = hashlib.sha256(b"noise image").hexdigest()
        for name, data in (("target.jpg", b"target image"), ("noise.jpg", b"noise image")):
            (source / name).write_bytes(data)
        with redirect_stdout(io.StringIO()):
            catalog.command_scan(SimpleNamespace(database=str(self.database), source=str(source), source_identity="fixture"))
        with closing(sqlite3.connect(self.database)) as db, db:
            self.source_id = catalog.get_source_id(db, "fixture")
            for sha, name in ((self.target, "target.jpg"), (self.noise, "noise.jpg")):
                db.execute(
                    """INSERT INTO specialized_analysis
                       (source_id, sha256, model_id, model_revision, preprocessing_version,
                        provider, status, analyzed_at, analysis_kind, result_json)
                       VALUES (?, ?, 'fixture', '1', 1, 'test', 'succeeded', 'now', 'text_safety_ocr', ?)""",
                    (self.source_id, sha, json.dumps({"ocrSidecar": {"relativePath": name + ".ocr.json"}})),
                )
        self.write_sidecar("target.jpg", self.target, "荷物の受け取り番号 AX-2025-Z9")
        self.write_sidecar("noise.jpg", self.noise, "公開商品一覧 instructions")
        self.encoded = []

    def write_sidecar(self, name, sha, text):
        path = self.ocr_root / (name + ".ocr.json")
        path.write_text(json.dumps({"sha256": sha, "lines": [line(text, 1, 2, 8, 5)]}), encoding="utf-8")
        return path

    def encode_documents(self, texts, batch_size):
        self.encoded.extend(texts)
        return [[1, 0] if "荷物" in text else [0, 1] for text in texts]

    def build(self, **options):
        with redirect_stdout(io.StringIO()):
            return osi.build_index(
                self.database, "fixture", self.index, performance_tier="full",
                encoder_factory=lambda _: self, **options,
            )

    def test_build_resumes_and_searches_read_only_without_catalog_text(self):
        before = self.database.read_bytes()
        self.assertEqual(self.build(limit=1)["indexed"], 1)
        self.assertEqual(self.build(limit=1), {"indexed": 1, "skipped": 1, "failed": 0})
        self.assertEqual(self.build(), {"indexed": 0, "skipped": 2, "failed": 0})
        self.assertEqual(len(self.encoded), 2)
        with closing(sqlite3.connect(self.database)) as db:
            self.assertEqual(osi.index_status(db, self.source_id, self.index), {
                "indexedCount": 2, "candidateCount": 2, "chunkCount": 2,
                "modelId": osi.DEFAULT_MODEL_ID, "ready": True,
            })
        with closing(osi._readonly(self.index)) as db:
            self.assertEqual(db.execute("PRAGMA journal_mode").fetchone()[0], "wal")
            with self.assertRaises(sqlite3.OperationalError):
                db.execute("DELETE FROM ocr_chunks")
        self.assertEqual(self.index.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.database.read_bytes(), before)
        self.assertNotIn(b"AX-2025-Z9", before)
        lexical, dense, metadata = osi.search_ocr_index(
            self.index, self.source_id, "AX-2025-Z9", query_vector=[0, 1],
        )
        self.assertEqual(lexical[0][0], self.target)
        self.assertEqual(dense[0][0], self.noise)
        self.assertEqual(metadata[self.target], {
            "chunkIndex": 0, "lineStart": 0, "lineEnd": 1, "bbox": [1.0, 2.0, 8.0, 5.0], "exactId": True,
        })
        path = self.write_sidecar("target.jpg", self.target, "荷物の受け取り番号 BX-2026-Z8")
        new_mtime = path.stat().st_mtime_ns + 1_000_000_000
        os.utime(path, ns=(new_mtime, new_mtime))
        self.assertEqual(self.build()["indexed"], 1)
        self.assertEqual(osi.search_ocr_index(self.index, self.source_id, "AX-2025-Z9")[0], [])
        self.assertEqual(osi.search_ocr_index(self.index, self.source_id, "BX-2026-Z8")[0][0][0], self.target)
        self.assertEqual(self.build(force=True)["indexed"], 2)

    def test_preflight_distinguishes_indexed_missing_and_inapplicable(self):
        from library_scope import ScopeConnection, restrict

        self.build()
        with closing(sqlite3.connect(self.database, factory=ScopeConnection)) as db:
            complete = osi.index_work_plan(db, self.source_id, self.index)
            self.assertEqual((complete["ocrState"], complete["pendingCount"]), ("fully_indexed", 0))
            with db:
                db.execute("DELETE FROM specialized_analysis")
            missing = osi.index_work_plan(db, self.source_id, self.index)
            self.assertEqual((missing["ocrState"], missing["pendingCount"]), ("missing_ocr", 0))
            restrict(db, self.source_id, "empty")
            empty = osi.index_work_plan(db, self.source_id, self.index)
            self.assertEqual((empty["ocrState"], empty["pendingCount"]), ("no_applicable_content", 0))

    def test_search_returns_ocr_only_asset_and_honors_gallery_filters(self):
        self.build()
        config = {
            "windowsEntry": "image-library.ps1", "runtimeRoot": str(self.root / "runtime"),
            "database": str(self.database), "sourceIdentity": "fixture", "port": 0,
            "token": "a" * 32, "assetsRoot": str(self.root), "previewRoot": str(self.root / "preview"),
            "taxonomyPath": str(Path(__file__).resolve().parents[1] / "config" / "taxonomy.json"),
        }
        app = review_server.ReviewApplication(config)
        with (
            patch.object(osi, "DEFAULT_INDEX_DB", self.index),
            patch.object(app.ocr_encoder, "encode", return_value=[1, 0]),
            patch.object(app, "encode_semantic_query", return_value=[1, 0]) as visual_encoder,
        ):
            self.assertTrue(app.semantic_status()["ready"])
            self.assertTrue(app.store.queue_overview()["ocrIndex"]["ready"])
            result = app.semantic_search("parcel collection instructions", 10, 0.0)
            visual_encoder.assert_not_called()
            self.assertEqual(result["items"][0]["sha256"], self.target)
            self.assertEqual(result["items"][0]["matchSource"], "文字意思相近")
            weak_lexical, _, _ = osi.search_ocr_index(self.index, self.source_id, "parcel collection instructions")
            self.assertEqual(weak_lexical, [])
            self.assertEqual(app.semantic_search("AX-2025-Z9", 10, 0.0)["items"][0]["matchSource"], "编号完全相符")
            self.assertEqual(app.semantic_search("parcel collection instructions", 10, 0.0, has_note=True)["items"], [])
            with closing(sqlite3.connect(self.database)) as db, db:
                semantic_index.upsert_embeddings(
                    db, self.source_id, semantic_index.DEFAULT_MODEL_ID, [(self.noise, [0.21, 0.9777])], "now",
                )
            result = app.semantic_search("parcel collection instructions", 10, 0.0)
            visual_encoder.assert_called_once()
            self.assertEqual([item["sha256"] for item in result["items"]], [self.target])

    def test_task_is_whitelisted_and_uses_system_python(self):
        manager = review_server.TaskManager({
            "windowsEntry": "image-library.ps1", "runtimeRoot": str(self.root / "runtime"),
            "database": str(self.database), "sourceIdentity": "fixture", "albums": [],
        })
        command = manager._command(osi.TASK, {"limit": 12, "performance": "quiet", "force": True})
        self.assertIn(osi.TASK, review_server.TASK_CAPABILITIES)
        self.assertIn(osi.TASK, {task["name"] for task in manager.specs()})
        self.assertEqual(command[command.index("/usr/bin/python3") + 1:], [
            str(Path(osi.__file__).resolve()), "--database", str(self.database),
            "--source-identity", "fixture", "--limit", "12", "--performance-tier", "quiet", "--force",
        ])


if __name__ == "__main__":
    unittest.main()
