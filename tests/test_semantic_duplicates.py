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

    def test_hidden_identical_images_do_not_fill_search_or_duplicate_slots(self):
        hidden, first, second, third = [self.asset(i, [1, 0], hashed=True) for i in range(4)]
        self.db.execute("UPDATE assets SET sensitivity='adult' WHERE sha256=?", (hidden,))
        self.db.commit()
        hits = semantic_index.rank_cached_embeddings(
            self.db, 1, clipstral_index.MODEL_ID, [1, 0],
            allowed_shas={first, second, third}, exclude_sha=first, limit=1,
        )
        self.assertEqual(hits, [(second, 1.0)])
        groups = self.app.store.list_duplicates(space="sfw")["groups"]
        self.assertEqual([[item["sha256"] for item in group["items"]] for group in groups],
                         [[first, second, third]])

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


if __name__ == "__main__":
    unittest.main()
