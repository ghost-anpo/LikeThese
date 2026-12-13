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

from worker_handoff import WorkerHandoff
import blue_eye_scanner
import catalog
import multimodel_insights
import review_server


class BlueEyePayloadTests(unittest.TestCase):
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
            "wslHome": "/home/test",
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
            "--database", self.database, "--worker-run", str(self.root / "worker"), "--source-identity", "test", "--classification", "all", *flags,
        ])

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
            args = self.arguments("--videos-only", "--limit", "1")
            handoff = WorkerHandoff(self.database, args.worker_run)
            command, _ = handoff.prepare(["--database", self.database], {})
            args.database = command[1]
            self.assertEqual(blue_eye_scanner.command_analyze(args), 0)
            handoff.finish()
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


if __name__ == "__main__":
    unittest.main()
