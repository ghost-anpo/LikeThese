from __future__ import annotations

import json
import os
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from contextlib import closing
from http.client import HTTPConnection
from pathlib import Path
from unittest import mock


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "wsl"))

import review_server


class ReviewAnalyticsTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        self.database = root / "catalog.sqlite3"
        self.token = "analytics-test-token-0123456789abcdef"
        self.app = review_server.ReviewApplication({
            "port": 0, "token": self.token, "assetsRoot": str(root),
            "previewRoot": str(root / "preview"), "runtimeRoot": str(root / "runtime"),
            "database": str(self.database), "sourceIdentity": "current",
            "taxonomyPath": str(ROOT / "config" / "taxonomy.json"),
            "windowsEntry": "unused.ps1",
        })
        self.db = sqlite3.connect(self.database)
        self.addCleanup(self.db.close)
        self.db.executescript("""
            INSERT INTO sources (id, identity, linux_root, created_at)
            VALUES (1, 'current', '/current', ''), (2, 'other', '/other', '');
            INSERT INTO scan_runs (id, source_id, started_at, status)
            VALUES (1, 1, '', 'complete'), (2, 2, '', 'complete');
        """)
        thread = threading.Thread(target=self.app.run, daemon=True)
        thread.start()
        deadline = time.monotonic() + 5
        while self.app.server is None and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertIsNotNone(self.app.server)
        self.addCleanup(thread.join, 5)
        self.addCleanup(self.app.server.shutdown)

    def get(self, path: str, *, authenticated: bool = True) -> tuple[int, dict]:
        self.db.commit()
        host, port = self.app.server.server_address
        with closing(HTTPConnection(host, port, timeout=5)) as connection:
            headers = {"X-Review-Token": self.token} if authenticated else {}
            connection.request("GET", path, headers=headers)
            response = connection.getresponse()
            return response.status, json.load(response)

    def asset(
        self, number: int, path: str, *, size: int = 10, state: str = "active",
        content_type: str | None = None, source: int = 1,
    ) -> str:
        sha = f"{number:064x}"
        self.db.execute(
            """INSERT INTO assets (
                source_id, relative_path, size_bytes, mtime_ns, sha256, extension, media_kind,
                classifier_supported, state, first_seen_at, last_seen_at, last_seen_run_id,
                classification_status, content_type
            ) VALUES (?, ?, ?, 0, ?, ?, 'image', 1, ?, '', '', ?, ?, ?)""",
            (source, path, size, sha, Path(path).suffix, state, source,
             "classified" if content_type else "pending", content_type),
        )
        return sha

    def metadata(self, sha: str, width: int, height: int, taken_at: str | None = None) -> None:
        self.db.execute(
            """INSERT INTO asset_metadata (
                source_id, sha256, status, extractor_version, width, height, taken_at, extracted_at
            ) VALUES (1, ?, 'ok', 1, ?, ?, ?, '')""",
            (sha, width, height, taken_at),
        )

    def save_hash(self, sha: str, value: int, source: int = 1) -> None:
        self.db.execute(
            "INSERT INTO perceptual_hashes VALUES (?, ?, ?, 64, ?, '')",
            (source, sha, review_server.perceptual_hash.ALGORITHM, f"{value:016x}"),
        )

    def archive(self, sha: str, path: str) -> None:
        self.db.execute("""
            INSERT INTO archive_batches (id, source_id, name, category, archive_root, status, created_at, updated_at)
            VALUES (1, 1, 'batch', 'document', '/archive', 'completed', '', '')
        """)
        self.db.execute(
            """INSERT INTO archive_items (batch_id, source_id, sha256, original_relative_path, state)
               VALUES (1, 1, ?, ?, 'archived')""",
            (sha, path),
        )

    def test_routes_require_authentication(self) -> None:
        for path in ("/api/duplicates", "/api/insights"):
            with self.subTest(path=path):
                self.assertEqual(self.get(path, authenticated=False)[0], 403)

    def test_duplicates_without_hashes(self) -> None:
        self.asset(1, "unhashed.jpg")
        self.assertEqual(self.get("/api/duplicates"), (200, {
            "totalGroups": 0, "totalItems": 0, "hashedAssets": 0, "maxDistance": 6, "groups": [],
        }))

    def test_duplicates_scores_and_pagination(self) -> None:
        first = self.asset(1, "first.jpg", size=200, content_type="photo")
        self.asset(1, "second-path.jpg", size=200)
        small_file = self.asset(2, "small-file.jpg", size=30)
        recommended = self.asset(3, "archived.jpg", size=40, state="missing")
        same_score = self.asset(4, "same-score.jpg", size=40)
        self.archive(recommended, "archived.jpg")
        self.metadata(first, 10, 10)
        for sha in (small_file, recommended, same_score):
            self.metadata(sha, 20, 20, "2023-01-01T00:00:00")
        for sha, value in zip((first, small_file, recommended, same_score), (0, 1, 3, 7)):
            self.save_hash(sha, value)
        for number in (5, 6):
            self.save_hash(self.asset(number, f"{number}.jpg"), (1 << 64) - 1)
        self.save_hash(self.asset(7, "missing.jpg", state="missing"), 0)
        self.save_hash(self.asset(8, "other.jpg", source=2), 0, source=2)

        status, data = self.get("/api/duplicates?limit=0&offset=-1")
        self.assertEqual(status, 200)
        self.assertEqual((data["totalGroups"], data["totalItems"], data["hashedAssets"]), (2, 6, 6))
        self.assertEqual(len(data["groups"]), 1)
        group = data["groups"][0]
        self.assertEqual(
            (group["groupId"], group["count"], group["maxDistance"], group["recommendedSha"]),
            ("dup-1", 4, 3, recommended),
        )
        items = {item["sha256"]: item for item in group["items"]}
        self.assertEqual(items[first]["paths"], ["first.jpg", "second-path.jpg"])
        self.assertEqual([item["sha256"] for item in items.values() if item["isRecommended"]], [recommended])
        self.assertEqual(items[recommended], {
            "sha256": recommended, "relativePath": "archived.jpg", "paths": ["archived.jpg"],
            "width": 20, "height": 20, "sizeBytes": 40, "extension": ".jpg",
            "takenAt": "2023-01-01T00:00:00", "category": "document", "categoryLabel": "文档",
            "archived": True, "sensitivity": "normal", "manualPrivacy": "", "isRecommended": True, "distanceFromFirst": 2,
        })
        status, next_page = self.get("/api/duplicates?limit=1&offset=1")
        self.assertEqual(status, 200)
        self.assertEqual([group["groupId"] for group in next_page["groups"]], ["dup-2"])

    def test_duplicates_distance_filter_above_legacy_band_limit(self) -> None:
        for number, value in enumerate((0, 0x0101010101010101, 0x0303030303030303), start=1):
            self.save_hash(self.asset(number, f"{number}.jpg"), value)
        for threshold, effective, total in ((-1, 0, 0), (7, 7, 0), (8, 8, 3), (99, 16, 3)):
            with self.subTest(threshold=threshold):
                status, data = self.get(f"/api/duplicates?maxDistance={threshold}")
                self.assertEqual(status, 200)
                self.assertEqual((data["maxDistance"], data["totalItems"]), (effective, total))
                if total:
                    self.assertEqual(data["groups"][0]["maxDistance"], 16)

        self.db.execute("DELETE FROM perceptual_hashes WHERE sha256 = ?", (f"{2:064x}",))
        self.assertEqual(self.get("/api/duplicates?maxDistance=15")[1]["totalItems"], 0)
        self.assertEqual(self.get("/api/duplicates?maxDistance=16")[1]["totalItems"], 2)

    def test_insights_counts_breakdowns_and_query_budget(self) -> None:
        photo = self.asset(1, "photo.JPG", content_type="photo", size=20)
        self.asset(1, "photo-copy.jpg", size=20)
        self.metadata(photo, 10, 10, "2024-06-01T00:00:00")
        self.save_hash(photo, 0)
        self.db.execute("INSERT INTO memory_notes VALUES (1, ?, 'note', 1, '', '')", (photo,))
        self.db.execute(
            "INSERT INTO organization_state (source_id, sha256, category, status, updated_at) "
            "VALUES (1, ?, 'artwork', 'done', '')", (photo,),
        )
        archived = self.asset(2, "archive.png", size=30, state="missing")
        self.archive(archived, "archive.png")
        self.metadata(archived, 10, 10, "2010-01-01T00:00:00")
        self.asset(3, "clip.MP4", size=40)
        for number, extension in enumerate(("avif", "bmp", "gif", "heic", "jpeg", "tif", "webp"), start=4):
            self.asset(number, f"asset.{extension}")
        self.asset(11, "gone.jpg", state="missing")
        self.asset(12, "out-of-scope.jpg", source=2)
        statements: list[str] = []
        connect = self.app.store.connect_readonly

        def traced_connection() -> sqlite3.Connection:
            connection = connect()
            connection.set_trace_callback(statements.append)
            return connection

        with mock.patch.object(self.app.store, "connect_readonly", side_effect=traced_connection):
            status, data = self.get("/api/insights")
        self.assertEqual(status, 200)
        self.assertGreater(len(statements), 0)
        self.assertLessEqual(len(statements), 8)
        self.assertEqual(
            {key: value for key, value in data.items() if isinstance(value, int)},
            {"totalAssets": 10, "activeAssets": 9, "archivedAssets": 1, "analyzedAssets": 1,
             "categorizedAssets": 2, "uncategorizedAssets": 8, "notedAssets": 1, "hashedAssets": 1,
             "videoAssets": 1, "totalSizeBytes": 160, "unknownDateCount": 8},
        )
        self.assertEqual(data["byYear"], [{"year": "2010", "count": 1}, {"year": "2024", "count": 1}])
        self.assertEqual(data["byCategory"], [
            {"category": "artwork", "label": "绘画", "count": 1},
            {"category": "document", "label": "文档", "count": 1},
            {"category": "other", "label": "其他", "count": 8},
        ])
        self.assertEqual(data["byFormat"], [
            {"extension": extension, "count": 1, "sizeBytes": size}
            for extension, size in (
                (".avif", 10), (".bmp", 10), (".gif", 10), (".heic", 10),
                (".jpeg", 10), (".jpg", 20), (".mp4", 40), (".png", 30),
            )
        ] + [{"extension": "其他", "count": 2, "sizeBytes": 20}])


class RuntimePathTests(unittest.TestCase):
    @unittest.skipUnless(os.name == "posix", "WSL drive mounting uses POSIX paths")
    def test_normalizes_windows_drive_paths_for_wsl(self) -> None:
        normalize = review_server._normalize_linux_runtime_path
        self.assertEqual(
            normalize(r"E:\Developer\image-library\.runtime"),
            "/mnt/e/Developer/image-library/.runtime",
        )
        self.assertEqual(normalize("e:/Developer/.runtime"), "/mnt/e/Developer/.runtime")
        self.assertEqual(normalize("/home/user/.runtime"), "/home/user/.runtime")


if __name__ == "__main__":
    unittest.main()
