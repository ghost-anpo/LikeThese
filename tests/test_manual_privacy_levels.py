from __future__ import annotations

from contextlib import closing, redirect_stdout
from io import BytesIO, StringIO
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "wsl"))

import catalog
import copier
import multimodel_insights
import review_server


class ManualPrivacyLevelsTests(unittest.TestCase):
    token = "manual-privacy-levels-test-token-012345"

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        self.database = str(root / "catalog.sqlite3")
        self.app = review_server.ReviewApplication({
            "host": "127.0.0.1", "port": 0, "token": self.token,
            "legacyAssetsRoot": str(ROOT / "archive" / "review-ui-v1"), "previewRoot": str(root / "preview"),
            "database": self.database, "sourceIdentity": "test",
            "taxonomyPath": str(ROOT / "config" / "taxonomy.json"),
            "windowsEntry": str(ROOT / "image-library.ps1"), "runtimeRoot": str(root / "runtime"),
        })
        self.db = self.app.store.connect()
        self.addCleanup(self.db.close)
        self.db.execute("INSERT INTO sources VALUES (1, 'test', ?, 'now', NULL)", (str(root),))
        self.db.execute("INSERT INTO scan_runs(id, source_id, started_at, status) VALUES (1, 1, 'now', 'complete')")
        self.db.commit()
        with patch.object(review_server, "ThreadingHTTPServer") as server, redirect_stdout(StringIO()):
            self.app.run(start_background_warmup=False)
        self.handler = server.call_args.args[1]

    def request(self, path, body=None, *, expected=200):
        handler = self.handler.__new__(self.handler)
        handler.path = path
        handler.client_address = ("127.0.0.1", 0)
        data = json.dumps(body).encode() if body is not None else b""
        handler.headers = {
            "Host": "127.0.0.1", "X-Review-Token": self.token, "Content-Length": str(len(data)),
        }
        handler.rfile = BytesIO(data)
        handler._json = Mock()
        if body is None:
            handler.do_GET()
        else:
            handler.do_POST()
        handler._json.assert_called_once()
        status, payload = handler._json.call_args.args
        self.assertEqual(status, expected, payload)
        return payload

    def asset(self, number, sensitivity="normal"):
        sha = f"{number:064x}"
        self.db.execute(
            """INSERT INTO assets(source_id, relative_path, size_bytes, mtime_ns, sha256,
                   extension, media_kind, classifier_supported, state, first_seen_at, last_seen_at,
                   last_seen_run_id, classification_status, content_type, sensitivity, review_required,
                   classification_schema_version, preprocessing_version)
               VALUES (1, ?, 1, 0, ?, '.jpg', 'image', 1, 'active', 'now', 'now', 1,
                       'classified', 'photo', ?, 1, ?, ?)""",
            (f"{number}.jpg", sha, sensitivity, catalog.CLASSIFICATION_SCHEMA_VERSION, catalog.DEFAULT_PREPROCESSING_VERSION),
        )
        self.db.commit()
        return sha

    def analysis(self, sha, kind, *, rating=None, result=None):
        self.db.execute(
            """INSERT INTO specialized_analysis(source_id, sha256, analysis_kind, model_id,
                   model_revision, preprocessing_version, provider, status, rating, analyzed_at, result_json)
               VALUES (1, ?, ?, ?, '1', 1, 'test', 'succeeded', ?, 'now', ?)""",
            (sha, kind, kind, rating, json.dumps(result or {})),
        )
        self.db.commit()

    def mark(self, sha, tag):
        return self.request(f"/api/items/{sha}/privacy", {"tag": tag})

    def test_migrates_legacy_constraints_and_preserves_rows_and_indexes(self):
        sha = self.asset(1)
        self.db.executescript("DROP TABLE manual_privacy_state; DROP TABLE manual_privacy_history;")
        catalog.migrate_schema_v16_to_v17(self.db)
        self.db.execute(f"PRAGMA user_version = {catalog.SCHEMA_VERSION}")
        self.db.execute("CREATE INDEX custom_privacy_tag_idx ON manual_privacy_state(tag)")
        self.db.execute("INSERT INTO manual_privacy_state VALUES (1, ?, 'private_self', 'manual', 'old')", (sha,))
        self.db.execute(
            "INSERT INTO manual_privacy_history VALUES (42, 1, ?, 'set_private_self', NULL, ?, 'old')",
            (sha, '{"tag":"private_self"}'),
        )
        self.db.commit()

        for _ in range(2):
            with closing(catalog.connect_database(self.database)[0]) as db:
                self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], catalog.SCHEMA_VERSION)
                self.assertEqual(tuple(db.execute("SELECT * FROM manual_privacy_state").fetchone()),
                                 (1, sha, "private_self", "manual", "old"))
                self.assertEqual(tuple(db.execute("SELECT * FROM manual_privacy_history").fetchone()),
                                 (42, 1, sha, "set_private_self", None, '{"tag":"private_self"}', "old"))
                indexes = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type = 'index'")}
                self.assertTrue({"custom_privacy_tag_idx", "manual_privacy_history_source_sha_idx"} <= indexes)
                self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])
        self.assertGreater(self.mark(sha, "nsfw")["historyIds"][sha], 42)
        self.assertEqual(self.request(f"/api/items/{sha}")["manualPrivacy"], "nsfw")

    def test_single_and_batch_set_switch_clear_and_undo(self):
        first, second = self.asset(1), self.asset(2)
        singular = f"/api/items/{first}/privacy"
        batch = "/api/privacy-decisions"
        shas = [first, second]

        def assert_tags(expected):
            self.assertEqual([self.request(f"/api/items/{sha}")["manualPrivacy"] for sha in shas], expected)

        self.request(singular, {"privateSelf": True})
        assert_tags(["private_self", ""])
        self.mark(first, "normal")
        assert_tags(["normal", ""])
        self.mark(first, "nsfw")
        assert_tags(["nsfw", ""])
        self.mark(first, "")
        assert_tags(["", ""])
        for tag in ("nsfw", "normal", "private_self"):
            result = self.request(batch, {"sha256s": shas, "tag": tag})
            self.assertEqual(set(result["historyIds"]), set(shas))
            assert_tags([tag, tag])
        self.request(singular, {"privateSelf": False})
        assert_tags(["", "private_self"])
        saved = self.request(batch, {"sha256s": shas, "tag": "normal"})
        self.request(batch, {"sha256s": shas, "tag": "typo"}, expected=400)
        self.request(batch, {"sha256s": [first, "f" * 64], "tag": "nsfw"}, expected=400)
        self.request(batch, {"sha256s": shas, "tag": ""})
        assert_tags(["", ""])
        self.request(batch, {"sha256s": shas, "action": "normal"})
        cleared = self.request(batch, {"sha256s": shas, "tag": None})
        assert_tags(["", ""])
        for action, reverted in ((saved, 0), (cleared, 2)):
            entries = [{"sha256": sha, "historyId": action["historyIds"][sha]} for sha in shas]
            self.assertEqual(self.request("/api/undo", {"entries": entries, "scope": "privacy"})["reverted"], reverted)
        assert_tags(["normal", "normal"])
        actions = {row[0] for row in self.db.execute("SELECT action FROM manual_privacy_history")}
        self.assertEqual(actions, {"set_normal", "set_nsfw", "set_private_self", "cleared"})

    def test_privacy_can_be_set_and_cleared_before_classification(self):
        sha = self.asset(1)
        self.db.execute("UPDATE assets SET classification_status = 'pending' WHERE sha256 = ?", (sha,))
        self.db.commit()
        self.mark(sha, "nsfw")
        result = self.request("/api/gallery?classification=all&space=nsfw")
        self.assertEqual([(item["sha256"], item["status"]) for item in result["items"]], [(sha, "pending")])
        self.mark(sha, None)
        self.assertEqual(self.request("/api/gallery?classification=all&space=nsfw")["total"], 0)

    def test_manual_levels_override_space_cascade_and_filter_independently(self):
        false_positive = self.asset(1, "adult")
        nsfw, personal = self.asset(2), self.asset(3)
        for kind, rating in (("vlm_safety_arbiter", "explicit"), ("nsfw_blue_eye_classifier", "explicit"),
                             ("nsfw_image_classifier", None)):
            self.analysis(false_positive, kind, rating=rating, result={"nsfwScore": 0.95})
        self.analysis(nsfw, "vlm_safety_arbiter", rating="safe")
        self.mark(false_positive, "normal")
        self.mark(nsfw, "nsfw")
        self.mark(personal, "private_self")

        def shas_in(space):
            condition = multimodel_insights.space_filter_sql(space)
            return {row[0] for row in self.db.execute(f"SELECT a.sha256 FROM assets a WHERE {condition}")}

        self.assertEqual(shas_in("sfw"), {false_positive})
        self.assertEqual(shas_in("nsfw"), {nsfw, personal})
        for endpoint in ("/api/gallery?classification=all", "/api/items?queue=catalog"):
            for tag, sha, space in (("normal", false_positive, "sfw"),
                                    ("nsfw", nsfw, "nsfw"), ("private_self", personal, "nsfw")):
                with self.subTest(endpoint=endpoint, tag=tag):
                    result = self.request(f"{endpoint}&privacy={tag}&space={space}")
                    self.assertEqual(result["total"], 1)
                    self.assertEqual([(i["sha256"], i["manualPrivacy"]) for i in result["items"]], [(sha, tag)])
            self.assertEqual(self.request(f"{endpoint}&privacy=")["total"], 3)
            self.request(f"{endpoint}&privacy=typo", expected=400)
        self.assertEqual(self.request("/api/gallery?classification=all&manualPrivacy=private_self")["total"], 1)
        self.assertEqual(self.request(f"/api/items/{nsfw}")["projection"]["projectedSensitivity"], "adult")
        self.mark(false_positive, None)
        self.mark(nsfw, "")
        self.assertEqual(shas_in("sfw"), {nsfw})
        self.assertEqual(shas_in("nsfw"), {false_positive, personal})

    def test_cover_and_filtered_output_respect_manual_privacy(self):
        confirmed = self.asset(1, "adult")
        nsfw, personal, safe = self.asset(2), self.asset(3), self.asset(4)
        self.analysis(confirmed, "nsfw_image_classifier", result={"nsfwScore": 0.95, "label": "NSFW"})
        self.analysis(safe, "nsfw_image_classifier", result={"nsfwScore": 0.05})
        for sha, score in ((confirmed, 3), (nsfw, 5), (personal, 4), (safe, 1)):
            self.analysis(sha, "aesthetic_quality", result={"aestheticScore": score})
        self.mark(confirmed, "normal")
        self.mark(nsfw, "nsfw")
        self.mark(personal, "private_self")
        group = (confirmed, nsfw, personal, safe)

        ranks = catalog.cover_candidate_ranks(self.db, 1, group)
        self.assertEqual({sha for sha, rank in ranks.items() if rank[0]}, {nsfw, personal})
        self.assertEqual(catalog.best_cover_ranks(self.db, 1, {"all": group})["all"][-1], confirmed)
        self.assertEqual(self.app.store.organization_counts()["allCover"],
                         {"coverSha256": confirmed, "coverSensitive": False})
        for level, expected in (("nsfw", {nsfw, personal}), ("sfw", {confirmed, safe})):
            rows = copier._projection_selection(self.db, 1, "all", "", None, "all", level)
            self.assertEqual({row["sha256"] for row in rows}, expected)
        self.mark(confirmed, None)
        self.assertEqual(catalog.best_cover_ranks(self.db, 1, {"all": group})["all"][-1], safe)


if __name__ == "__main__":
    unittest.main()
