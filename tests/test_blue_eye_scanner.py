from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "wsl"))

import blue_eye_scanner
import catalog
import multimodel_insights
import review_server


class BlueEyePayloadTests(unittest.TestCase):
    def test_payload_maps_all_labels_and_scores(self) -> None:
        payload = blue_eye_scanner.build_payload([0.05, 0.25, 0.70])
        self.assertEqual(payload["label"], "explicit")
        self.assertEqual(payload["scores"], {
            "safe": 0.05, "suggestive": 0.25, "explicit": 0.7,
        })
        self.assertEqual(payload["explicitScore"], 0.7)
        self.assertEqual(payload["suggestiveScore"], 0.25)
        self.assertEqual(payload["nsfwScore"], 0.95)
        self.assertEqual(payload["tags"], ["blue_eye:explicit"])

    def test_payload_uses_model_label_order(self) -> None:
        payload = blue_eye_scanner.build_payload(
            [0.6, 0.1, 0.3], ["suggestive", "explicit", "safe"],
        )
        self.assertEqual(payload["label"], "suggestive")
        self.assertEqual(payload["scores"], {
            "safe": 0.3, "suggestive": 0.6, "explicit": 0.1,
        })

    def test_payload_rejects_unknown_label_mapping(self) -> None:
        with self.assertRaisesRegex(ValueError, "unexpected"):
            blue_eye_scanner.build_payload([0.1, 0.2, 0.7], ["safe", "medium", "explicit"])

    def test_video_uses_highest_sensitivity_then_combined_score(self) -> None:
        safe = blue_eye_scanner.build_payload([0.34, 0.33, 0.33])
        explicit = blue_eye_scanner.build_payload([0.32, 0.31, 0.37])
        result = blue_eye_scanner.aggregate_video_frames([safe] * 5 + [explicit])
        self.assertEqual(result, {
            **explicit, "mediaKind": "video", "framesSampled": 6,
            "tags": ["blue_eye:explicit", "blue_eye:video"],
        })
        suggestive = blue_eye_scanner.build_payload([0.02, 0.53, 0.45])
        more_sensitive = blue_eye_scanner.build_payload([0.1, 0.4, 0.5])
        result = blue_eye_scanner.aggregate_video_frames([suggestive, more_sensitive, explicit])
        self.assertEqual(result["scores"], more_sensitive["scores"])


class BlueEyeVideoTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.database = str(self.root / "catalog.sqlite3")
        self.token = "blue-eye-video-test-token-012345"
        self.app = review_server.ReviewApplication({
            "host": "127.0.0.1", "port": 0, "token": self.token,
            "legacyAssetsRoot": str(ROOT / "archive" / "review-ui-v1"), "previewRoot": str(self.root / "preview"),
            "database": self.database, "sourceIdentity": "test",
            "taxonomyPath": str(ROOT / "config" / "taxonomy.json"),
            "windowsEntry": str(ROOT / "image-library.ps1"), "runtimeRoot": str(self.root / "runtime"),
        })
        self.db = self.app.store.connect()
        self.addCleanup(self.db.close)
        self.db.execute("INSERT INTO sources VALUES (1, 'test', ?, 'now', NULL)", (str(self.root),))
        self.db.execute("INSERT INTO scan_runs(id, source_id, started_at, status) VALUES (1, 1, 'now', 'complete')")
        self.shas = {}
        for index, (name, kind) in enumerate((
            ("a.MOV", "other"), ("b.mp4", "other"), ("c.aae", "other"), ("d.jpg", "image"),
        ), 1):
            sha = self.shas[name] = f"{index:064x}"
            self.db.execute(
                """INSERT INTO assets(source_id, relative_path, sha256, size_bytes, mtime_ns,
                       extension, media_kind, classifier_supported, state, first_seen_at,
                       last_seen_at, last_seen_run_id, classification_status)
                   VALUES (1, ?, ?, 1, 0, ?, ?, ?, 'active', 'now', 'now', 1, ?)""",
                (name, sha, Path(name).suffix.lower(), kind, int(kind == "image"),
                 "pending" if kind == "image" else "unsupported"),
            )
        self.db.commit()

    def arguments(self, *flags):
        return blue_eye_scanner.build_parser().parse_args([
            "--database", self.database, "--source-identity", "test", "--classification", "all", *flags,
        ])

    def test_media_selection_respects_mode_and_limit(self) -> None:
        for flags, expected in (
            ((), ["d.jpg"]),
            (("--videos-only",), ["a.MOV", "b.mp4"]),
            (("--include-videos",), ["a.MOV", "b.mp4", "d.jpg"]),
            (("--videos-only", "--extension", "mp4", "--limit", "1"), ["b.mp4"]),
        ):
            with self.subTest(flags=flags):
                candidates = blue_eye_scanner.select_candidates(self.db, 1, self.arguments(*flags))
                self.assertEqual([row["relative_path"] for row in candidates], expected)

    def test_video_scan_and_space_isolation(self) -> None:
        sha = self.shas["a.MOV"]
        safe = blue_eye_scanner.build_payload([0.9, 0.08, 0.02])
        explicit = blue_eye_scanner.build_payload([0.05, 0.25, 0.7])
        engine = Mock(model_revision="main", provider="test")
        engine.preprocess.side_effect = lambda frame: frame
        engine.analyze_batch.side_effect = lambda frames: [
            explicit if frame == 5 else safe for frame in frames
        ]
        path = self.root / "a.MOV"
        with (
            patch.object(blue_eye_scanner, "BlueEyeEngine", return_value=engine),
            patch.object(catalog, "resolve_content_file", return_value=path),
            patch.object(blue_eye_scanner, "extract_video_frames", return_value=list(range(6))) as extract,
            patch.object(blue_eye_scanner.hq_cache, "hq_cache_path", side_effect=AssertionError),
            redirect_stdout(StringIO()),
        ):
            self.assertEqual(blue_eye_scanner.command_analyze(self.arguments("--videos-only", "--limit", "1")), 0)
        extract.assert_called_once_with(path, num_frames=6, max_side=640, sha256=sha)
        row = self.db.execute("SELECT * FROM specialized_analysis WHERE sha256 = ?", (sha,)).fetchone()
        self.assertEqual(row["rating"], "explicit")
        self.assertEqual(json.loads(row["result_json"])["framesSampled"], 6)
        self.assertEqual(self.db.execute(
            f"SELECT {catalog.cover_risk_sql()} FROM assets a WHERE a.sha256 = ?", (sha,),
        ).fetchone()[0], 1)

        self.db.execute("INSERT INTO live_photo_pairs VALUES (1, ?, ?, 'now')", (self.shas["d.jpg"], sha))
        self.db.execute("INSERT INTO review_state VALUES (1, ?, 'deferred', NULL, '', 'now')", (sha,))
        self.db.commit()
        with patch.object(review_server, "ThreadingHTTPServer") as server, redirect_stdout(StringIO()):
            self.app.run(start_background_warmup=False)
        handler_class = server.call_args.args[1]

        def request(path, status=200):
            handler = handler_class.__new__(handler_class)
            handler.path = path
            handler.client_address = ("127.0.0.1", 0)
            handler.headers = {"Host": "127.0.0.1", "X-Review-Token": self.token}
            handler._json = Mock()
            handler.do_GET()
            handler._json.assert_called_once()
            actual_status, payload = handler._json.call_args.args
            self.assertEqual(actual_status, status, payload)
            return payload

        for space, current, pending in (("sfw", 0, 1), ("nsfw", 1, 0), ("all", 1, 1)):
            with self.subTest(space=space):
                condition = multimodel_insights.space_filter_sql(space)
                present = self.db.execute(
                    f"SELECT 1 FROM assets a WHERE a.sha256 = ? AND {condition}", (sha,),
                ).fetchone() is not None
                self.assertEqual(present, bool(current))
                for endpoint, params in (("gallery", "classification=all"), ("items", "queue=catalog")):
                    items = request(f"/api/{endpoint}?{params}&space={space}")["items"]
                    video = next((item for item in items if item["sha256"] == sha), None)
                    self.assertEqual(video is not None, bool(current))
                    if video is not None:
                        analysis = next(entry for entry in video["analyses"]
                                        if entry["analysisKind"] == blue_eye_scanner.ANALYSIS_KIND)
                        self.assertEqual(analysis["result"]["label"], "explicit")
                self.assertEqual(request(f"/api/stats?space={space}")["deferred"], current)
                queue = next(model["counts"] for model in request(f"/api/queues?space={space}")["models"]
                             if model["analysisKind"] == blue_eye_scanner.ANALYSIS_KIND)
                self.assertEqual((queue["videoCurrent"], queue["videoPending"]), (current, pending))
        request(f"/api/items/{sha}?space=sfw", 404)
        photo = request(f"/api/items/{self.shas['d.jpg']}?space=sfw")
        self.assertEqual(photo["liveVideoSha256"], "")

    def test_whitelisted_video_flags(self) -> None:
        with patch.object(Path, "is_file", return_value=True):
            command = self.app.tasks._command("blue-eye-nsfw", {"videosOnly": True})
            self.assertIn("--videos-only", command)
            self.assertNotIn("--include-videos", command)
            command = self.app.tasks._command("blue-eye-nsfw", {"includeVideos": True})
            self.assertIn("--include-videos", command)
            self.assertNotIn("--videos-only", command)
            with self.assertRaises(ValueError):
                self.app.tasks._command("blue-eye-nsfw", {"videosOnly": "true"})


class BlueEyeDatabaseTests(unittest.TestCase):
    def setUp(self) -> None:
        self.db = sqlite3.connect(":memory:")
        self.db.row_factory = sqlite3.Row
        self.db.executescript(
            """
            CREATE TABLE specialized_analysis (
              id INTEGER PRIMARY KEY, source_id INTEGER NOT NULL, sha256 TEXT NOT NULL,
              model_id TEXT NOT NULL, model_revision TEXT NOT NULL,
              preprocessing_version INTEGER NOT NULL, provider TEXT, status TEXT,
              analyzed_at TEXT, error TEXT, analysis_kind TEXT,
              result_schema_version INTEGER, rating TEXT, result_json TEXT,
              artifact_versions_json TEXT,
              UNIQUE(source_id, sha256, model_id, model_revision, preprocessing_version)
            );
            """
        )

    def tearDown(self) -> None:
        self.db.close()

    def test_success_and_error_upsert(self) -> None:
        sha256 = "a" * 64
        result = blue_eye_scanner.build_payload([0.1, 0.7, 0.2])
        blue_eye_scanner.save_result(
            self.db, 1, sha256, result=result, error=None, provider="测试运行环境",
        )
        row = self.db.execute("SELECT * FROM specialized_analysis").fetchone()
        self.assertEqual(row["analysis_kind"], "nsfw_blue_eye_classifier")
        self.assertEqual(row["model_id"], "pp1618/Blue-Eye")
        self.assertEqual(row["status"], "succeeded")
        self.assertEqual(row["rating"], "suggestive")
        self.assertEqual(json.loads(row["result_json"]), result)

        blue_eye_scanner.save_result(
            self.db, 1, sha256, result=None, error="decode failed", provider="测试运行环境",
        )
        rows = self.db.execute("SELECT * FROM specialized_analysis").fetchall()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["status"], "error")
        self.assertIsNone(rows[0]["rating"])
        self.assertIsNone(rows[0]["result_json"])


class BlueEyeCrossModelTests(unittest.TestCase):
    def setUp(self) -> None:
        self.db = sqlite3.connect(":memory:")
        self.db.row_factory = sqlite3.Row
        self.db.executescript(
            """
            CREATE TABLE assets (
              id INTEGER PRIMARY KEY, source_id INTEGER, relative_path TEXT,
              sha256 TEXT, state TEXT, classification_status TEXT, content_type TEXT
            );
            CREATE TABLE specialized_analysis (
              id INTEGER PRIMARY KEY, source_id INTEGER, sha256 TEXT,
              analysis_kind TEXT, status TEXT, rating TEXT, result_json TEXT,
              analyzed_at TEXT
            );
            CREATE TABLE face_detections (id INTEGER PRIMARY KEY, source_id INTEGER, sha256 TEXT);
            CREATE TABLE asset_ocr_text (source_id INTEGER, sha256 TEXT, full_text TEXT);
            """
        )
        for number in range(1, 7):
            self.db.execute(
                "INSERT INTO assets VALUES (?, 1, ?, ?, 'active', 'classified', 'photo')",
                (number, f"{number}.jpg", self.sha(number)),
            )
        marqo = {1: 0.2, 2: 0.3, 3: 0.4, 4: 0.8, 5: 0.7, 6: 0.9}
        blue_eye = {
            1: "explicit", 2: "suggestive", 3: "safe",
            4: "explicit", 5: "suggestive", 6: "safe",
        }
        for number, score in marqo.items():
            self.analysis(number, "nsfw_image_classifier", {"nsfwScore": score})
        for number, label in blue_eye.items():
            self.analysis(number, "nsfw_blue_eye_classifier", {"label": label}, rating=label)

    def tearDown(self) -> None:
        self.db.close()

    @staticmethod
    def sha(number: int) -> str:
        return f"{number:064x}"

    def analysis(self, number: int, kind: str, result: dict, rating: str | None = None) -> None:
        self.db.execute(
            """INSERT INTO specialized_analysis(
                 source_id, sha256, analysis_kind, status, rating, result_json, analyzed_at
               ) VALUES (1, ?, ?, 'succeeded', ?, ?, '2026-12-07')""",
            (self.sha(number), kind, rating, json.dumps(result)),
        )

    def test_cross_counts_and_filters(self) -> None:
        insights = multimodel_insights.build_multimodel_insights(self.db, 1)
        self.assertEqual(insights["blueEyeSafety"], {
            "covered": 6,
            "marqoSfwBlueEyeExplicit": 1,
            "marqoSfwBlueEyeSuggestive": 1,
            "marqoSfwBlueEyeNsfw": 2,
            "bothNsfw": 2,
            "marqoOnlyBlueEyeSafe": 1,
        })
        expected = {
            "marqo_sfw_blue_eye_explicit": {1},
            "marqo_sfw_blue_eye_suggestive": {2},
            "marqo_sfw_blue_eye_nsfw": {1, 2},
            "both_marqo_blue_eye_nsfw": {4, 5},
            "marqo_only_blue_eye_safe": {6},
        }
        for key, numbers in expected.items():
            with self.subTest(key=key):
                predicate, parameters = multimodel_insights.cross_filter_sql(key, 1)
                rows = self.db.execute(
                    f"SELECT a.sha256 FROM assets a WHERE a.source_id = 1 AND ({predicate})",
                    parameters,
                ).fetchall()
                self.assertEqual({int(row[0], 16) for row in rows}, numbers)


if __name__ == "__main__":
    unittest.main()
