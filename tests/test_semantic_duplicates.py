from __future__ import annotations

import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import Mock, patch


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "wsl"))

import clipstral_index
import review_server
import semantic_index


class SemanticDuplicatesTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        self.token = "semantic-duplicates-test-token-012345"
        self.app = review_server.ReviewApplication({
            "host": "127.0.0.1", "port": 0, "token": self.token,
            "legacyAssetsRoot": str(ROOT / "archive" / "review-ui-v1"), "previewRoot": str(root / "preview"),
            "database": str(root / "catalog.sqlite3"), "sourceIdentity": "test",
            "taxonomyPath": str(ROOT / "config/taxonomy.json"),
            "windowsEntry": str(ROOT / "image-library.ps1"), "runtimeRoot": str(root / "runtime"),
        })
        self.db = self.app.store.connect()
        self.addCleanup(self.db.close)
        self.db.execute("INSERT INTO sources VALUES (1, 'test', ?, 'now', NULL)", (str(root),))
        self.db.execute("INSERT INTO scan_runs(id, source_id, started_at, status) VALUES (1, 1, 'now', 'complete')")
        with patch.object(review_server, "ThreadingHTTPServer") as server, redirect_stdout(StringIO()):
            self.app.run(start_background_warmup=False)
        self.handler = server.call_args.args[1]

    def asset(self, number, vector, *, video=False, resolution=100, size=10, hashed=False):
        sha = f"{number:064x}"
        extension, kind = (".mp4", "other") if video else (".jpg", "image")
        self.db.execute(
            """INSERT INTO assets(source_id, relative_path, size_bytes, mtime_ns, sha256,
                   extension, media_kind, classifier_supported, state, first_seen_at, last_seen_at,
                   last_seen_run_id, classification_status, content_type, sensitivity)
               VALUES (1, ?, ?, 0, ?, ?, ?, ?, 'active', 'now', 'now', 1, ?, ?, 'normal')""",
            (f"{number}{extension}", size, sha, extension, kind, int(not video),
             "unsupported" if video else "classified", None if video else "photo"),
        )
        self.db.execute(
            """INSERT INTO asset_metadata(source_id, sha256, status, extractor_version,
                   width, height, extracted_at) VALUES (1, ?, 'ok', 1, ?, ?, 'now')""",
            (sha, resolution, resolution),
        )
        semantic_index.upsert_embeddings(self.db, 1, clipstral_index.MODEL_ID, [(sha, vector)], "now")
        if hashed:
            self.db.execute(
                "INSERT INTO perceptual_hashes VALUES (1, ?, ?, 64, '0000000000000000', 'now')",
                (sha, review_server.perceptual_hash.ALGORITHM),
            )
        return sha

    def request(self, query="", status=200):
        self.db.commit()
        handler = self.handler.__new__(self.handler)
        handler.path = "/api/duplicates" + query
        handler.client_address = ("127.0.0.1", 0)
        handler.headers = {"Host": "127.0.0.1", "X-Review-Token": self.token}
        handler._json = Mock()
        handler.do_GET()
        handler._json.assert_called_once()
        actual_status, payload = handler._json.call_args.args
        self.assertEqual(actual_status, status, payload)
        return payload

    def test_blocked_grouping_joins_matching_links_and_reuses_cached_vectors(self):
        original = self.asset(1, [1, 0, 0])
        unrelated = self.asset(2, [0, 0, 1])
        crop = self.asset(3, [0.96, 0.28, 0])
        second_crop = self.asset(4, [0.86, 0.51, 0])
        self.db.commit()
        allowed = {original, unrelated, crop, second_crop}

        statements = []
        self.db.set_trace_callback(statements.append)
        group, = semantic_index.find_semantic_duplicate_groups(
            self.db, 1, clipstral_index.MODEL_ID, allowed_shas=allowed, block_size=2,
        )
        self.assertEqual(group["shas"], [original, crop, second_crop])
        self.assertAlmostEqual(group["minSimilarity"], 0.96, places=3)
        self.assertAlmostEqual(group["maxSimilarity"], 0.969, places=3)
        self.assertEqual(semantic_index.find_semantic_duplicate_groups(
            self.db, 1, clipstral_index.MODEL_ID, allowed_shas=allowed, min_similarity=0.97, block_size=1,
        ), [])
        self.assertEqual(semantic_index.find_semantic_duplicate_groups(
            self.db, 1, clipstral_index.MODEL_ID, allowed_shas=allowed - {crop}, block_size=1,
        ), [])
        self.assertEqual(sum("vector_f16" in statement for statement in statements), 1)

    def test_spaces_partition_groups_and_mark_sensitive_cards(self):
        safe = {self.asset(i, [1, 0]) for i in (1, 2)}
        private = {self.asset(i, [0, 1]) for i in (3, 4)}
        for sha in private:
            self.db.execute(
                """INSERT INTO specialized_analysis(source_id, sha256, analysis_kind, model_id,
                       model_revision, preprocessing_version, provider, status, rating, analyzed_at, result_json)
                   VALUES (1, ?, 'nsfw_blue_eye_classifier', 'test', '1', 1,
                           'test', 'succeeded', 'explicit', 'now', '{}')""",
                (sha,),
            )
        for space, expected in (("sfw", safe), ("nsfw", private), ("all", safe | private)):
            with self.subTest(space=space):
                result = self.request(f"?mode=semantic&space={space}")
                self.assertEqual(result["totalGroups"], len(expected) // 2)
                items = [item for group in result["groups"] for item in group["items"]]
                self.assertEqual({item["sha256"] for item in items}, expected)
                self.assertEqual({item["sha256"] for item in items if item["isSensitive"]}, private & expected)
        self.assertEqual(self.request("?mode=semantic"), self.request("?mode=semantic&space=sfw"))

    def test_api_groups_a_photo_and_video_and_preserves_pixel_mode(self):
        photo = self.asset(1, [1, 0, 0], resolution=400, size=10, hashed=True)
        video = self.asset(2, [0.96, 0.28, 0], video=True, resolution=200, size=90)
        other = self.asset(3, [0, 0, 1], hashed=True)
        self.db.execute(
            "INSERT INTO manual_privacy_state VALUES (1, ?, 'private_self', 'manual', 'now')", (other,),
        )

        result = self.request("?mode=semantic")
        self.assertEqual((result["mode"], result["minSimilarity"], result["indexedAssets"]), ("semantic", 0.94, 2))
        self.assertEqual((result["totalGroups"], result["totalItems"]), (1, 2))
        group, = result["groups"]
        self.assertTrue(group["groupId"])
        self.assertEqual(group["count"], 2)
        self.assertAlmostEqual(group["maxSimilarity"], 0.96, places=3)
        self.assertEqual(group["maxSimilarity"], group["minSimilarity"])
        self.assertEqual(group["recommendedSha"], photo)
        self.assertEqual(
            [(item["sha256"], item["extension"], item["paths"], item["isRecommended"]) for item in group["items"]],
            [(photo, ".jpg", ["1.jpg"], True), (video, ".mp4", ["2.mp4"], False)],
        )
        self.assertEqual(self.request("?mode=semantic&minSimilarity=1")["minSimilarity"], 0.995)
        self.assertEqual(self.request("?mode=semantic&minSimilarity=0")["minSimilarity"], 0.85)
        self.assertEqual(self.request("?mode=semantic&minSimilarity=nan", 400)["error"], "相似度必须是数字")
        self.assertEqual(self.request("?mode=semantic&offset=1")["groups"], [])
        self.assertEqual(self.request("?mode=semantic&space=unknown", 400)["error"], "未知空间范围")

        pixels = self.request()
        self.assertEqual(pixels, self.request("?mode=phash&space=all"))
        self.assertEqual(set(pixels), {"groups", "totalGroups", "totalItems", "hashedAssets", "maxDistance"})
        pixel_group, = pixels["groups"]
        self.assertEqual(pixel_group["maxDistance"], 0)
        self.assertEqual({item["sha256"] for item in pixel_group["items"]}, {photo, other})
        self.assertEqual(self.request("?space=sfw")["groups"], [])

    def test_recommendation_uses_existing_sharpness_for_equal_size_and_resolution(self):
        first = self.asset(1, [1, 0])
        sharper = self.asset(2, [1, 0])
        for sha, sharpness in ((first, 70), (sharper, 120)):
            self.db.execute(
                """INSERT INTO specialized_analysis(source_id, sha256, analysis_kind, model_id,
                       model_revision, preprocessing_version, provider, status, analyzed_at, result_json)
                   VALUES (1, ?, 'aesthetic_quality', 'test', '1', 1, 'test', 'succeeded', 'now', ?)""",
                (sha, json.dumps({"sharpnessScore": sharpness})),
            )
        group, = self.request("?mode=semantic")["groups"]
        self.assertEqual(group["recommendedSha"], sharper)


if __name__ == "__main__":
    unittest.main()
