from __future__ import annotations

import json
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from contextlib import closing
from http.client import HTTPConnection
from pathlib import Path
from unittest.mock import patch

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "wsl"))

import color_index
import review_server
import semantic_index


class FoundationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.database = self.root / "catalog.sqlite3"
        self.preview = self.root / "preview"
        self.token = "foundation-token-0123456789abcdef"
        self.app = review_server.ReviewApplication({
            "port": 0, "token": self.token, "assetsRoot": str(self.root),
            "previewRoot": str(self.preview), "runtimeRoot": str(self.root / "runtime"),
            "database": str(self.database), "sourceIdentity": "fixture",
            "taxonomyPath": str(ROOT / "config" / "taxonomy.json"), "windowsEntry": "unused.ps1",
        })
        self.db = sqlite3.connect(self.database)
        self.addCleanup(self.db.close)
        self.db.execute("INSERT INTO sources (id, identity, linux_root, created_at) VALUES (1, 'fixture', ?, '')",
                        (str(self.root),))
        self.db.execute("INSERT INTO scan_runs (id, source_id, started_at, status) VALUES (1, 1, '', 'complete')")
        self.db.commit()

    def get(self, path, expected=200, authenticated=True):
        self.db.commit()
        if self.app.server is None:
            thread = threading.Thread(target=self.app.run, daemon=True)
            thread.start()
            deadline = time.monotonic() + 2
            while self.app.server is None and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertIsNotNone(self.app.server)
            self.addCleanup(thread.join, 2)
            self.addCleanup(self.app.server.shutdown)
        with closing(HTTPConnection(*self.app.server.server_address, timeout=2)) as client:
            headers = {"X-Review-Token": self.token} if authenticated else {}
            client.request("GET", path, headers=headers)
            response = client.getresponse()
            payload = json.load(response)
            self.assertEqual(response.status, expected, payload)
        return payload

    def asset(self, number, category="photo", *, width=100, year="2024", phash=None, text=""):
        sha = f"{number:064x}"
        self.db.execute(
            """INSERT INTO assets (source_id, sha256, relative_path, size_bytes, mtime_ns, extension,
                media_kind, classifier_supported, state, first_seen_at, last_seen_at, last_seen_run_id,
                classification_status, content_type)
                VALUES (1, ?, ?, 10, 0, '.png', 'image', 1, 'active', '', '', 1, 'classified', ?)""",
            (sha, f"image-{number}.png", category),
        )
        self.db.execute(
            """INSERT INTO asset_metadata (source_id, sha256, status, extractor_version,
                   width, height, taken_at, extracted_at)
               VALUES (1, ?, 'ok', 1, ?, 100, ?, '')""",
            (sha, width, f"{year}-01-02T00:00:00"),
        )
        if phash is not None:
            self.db.execute(
                "INSERT INTO perceptual_hashes VALUES (1, ?, ?, 64, ?, '')",
                (sha, review_server.perceptual_hash.ALGORITHM, f"{phash:016x}"),
            )
        if text:
            self.db.execute("INSERT INTO asset_ocr_text VALUES (1, ?, ?, ?, 'PP-OCRv6-medium', '')",
                            (sha, text, len(text)))
        return sha

    def embed(self, *items):
        semantic_index.upsert_embeddings(self.db, 1, semantic_index.DEFAULT_MODEL_ID, items, "")

    def test_duplicates_check_ocr_ratio_cosine_and_group_diameter(self):
        text = "Invoice 12345 支払金額 確認してください"
        other = "Weather forecast on a sunny Thursday"
        self.assertLess(review_server.text_bigram_jaccard(text, other), 0.72)
        first = self.asset(1, "screenshot", phash=0, text=text)
        second = self.asset(2, "screenshot", phash=1, text=text.lower().replace(" ", "\n"))
        self.asset(3, "screenshot", phash=0, text=other)
        self.asset(4, "screenshot", phash=0, text=text, width=160)
        high_bits = 0xffff000000000000
        chain_start = self.asset(5, phash=high_bits)
        chain_middle = self.asset(6, phash=high_bits | 3)
        self.asset(7, phash=high_bits | 15)
        no_ocr = self.asset(8, "document", phash=0x0000ffff00000000)
        no_ocr_other = self.asset(9, "document", phash=0x0000ffff00000000)
        self.embed((first, [1, 0]), (second, [1, 0.4]), (no_ocr, [1, 0]), (no_ocr_other, [1, 0.4]))

        groups = self.get("/api/duplicates?maxDistance=2")["groups"]
        self.assertEqual(
            [[item["sha256"] for item in group["items"]] for group in groups],
            [[first, second], [chain_start, chain_middle]],
        )
        self.assertEqual([group["maxDistance"] for group in groups], [1, 2])

    def test_gallery_matches_ocr_tokens_and_primary_color(self):
        red = self.asset(1, "document", text="会議資料 invoice 12345")
        blue = self.asset(2, "document", text="会議資料 invoice 67890")
        self.asset(3, "document", text="invoice only")
        self.db.executemany("INSERT INTO asset_colors VALUES (1, ?, ?, '[]', '')",
                            [(red, "red"), (blue, "blue")])
        base = "/api/gallery?classification=all&search=invoice+%E4%BC%9A%E8%AD%B0"
        self.assertCountEqual([card["sha256"] for card in self.get(base)["items"]], [red, blue])
        self.assertEqual([card["sha256"] for card in self.get(base + "&color=blue")["items"]], [blue])

    def test_semantic_hybrid_filters_apply_before_limit(self):
        wrong_category = self.asset(1)
        wrong_year = self.asset(2, "document", year="2023")
        matching = self.asset(3, "document")
        unmarked = self.asset(4, "document")
        self.embed((wrong_category, [1, 0]), (wrong_year, [1, 0]), (matching, [1, 1]), (unmarked, [3, 1]))
        self.db.execute("INSERT INTO memory_notes VALUES (1, ?, 'Remember', 1, '', '')", (matching,))
        self.db.execute("INSERT INTO manual_privacy_state VALUES (1, ?, 'private_self', 'manual', '')", (matching,))
        with patch.object(self.app, "encode_semantic_query", return_value=[1, 0]):
            base = "/api/semantic-search?q=receipt&year=2024&limit=1"
            result = self.get(base + "&category=document")
            self.assertTrue(result["ready"])
            self.assertEqual([card["sha256"] for card in result["items"]], [unmarked])
            result = self.get(base + "&contentType=document&hasNote=true&privacy=private_self")
            self.assertEqual([card["sha256"] for card in result["items"]], [matching])

    def test_visual_similar_ranks_cards_excludes_self_and_requires_auth(self):
        target, near, far, absent = [self.asset(number) for number in range(1, 5)]
        self.embed((target, [1, 0]), (near, [4, 1]), (far, [1, 1]))
        path = f"/api/items/{target}/visual-similar"
        self.get(path, expected=403, authenticated=False)
        result = self.get(path)
        self.assertEqual((result["ready"], result["sha256"]), (True, target))
        self.assertEqual([card["sha256"] for card in result["items"]], [near, far])
        self.assertGreater(result["items"][0]["semanticScore"], result["items"][1]["semanticScore"])
        self.assertEqual(result["items"][0]["paths"], ["image-2.png"])
        alternate_path = f"/api/items/{absent}/visual-similar"
        self.assertEqual(self.get(alternate_path), {"ready": False, "items": []})
        semantic_index.upsert_embeddings(self.db, 1, "alternate-model", [(absent, [1]), (far, [1])], "")
        self.assertEqual([card["sha256"] for card in self.get(alternate_path)["items"]], [far])

    def test_color_buckets_and_solid_png_palettes(self):
        for expected, hex_color in {
            "red": "#ff0000", "orange": "#ffa500", "yellow": "#ffff00", "green": "#00ff00",
            "cyan": "#00ffff", "blue": "#0000ff", "purple": "#800080", "pink": "#ffc0cb",
            "bw": "#a0a0a0",
        }.items():
            with self.subTest(expected=expected):
                path = self.root / f"{expected}.png"
                image = Image.new("RGB", (16, 16), hex_color)
                image.save(path)
                self.assertEqual(color_index.classify_rgb_bucket(*image.getpixel((0, 0))), expected)
                self.assertEqual(color_index.extract_dominant_colors(path), (expected, [hex_color]))

    def test_task_manager_builds_ingest_command(self):
        self.assertEqual(self.app.tasks.TASK_LABELS["ingest"], "一键增量入库")
        self.assertEqual(self.app.tasks._command("ingest", {}), [
            sys.executable, str(ROOT / "wsl" / "ingest.py"), "--database", str(self.database),
            "--source-identity", "fixture", "--source-root", str(self.root),
            "--preview-root", str(self.preview),
        ])
