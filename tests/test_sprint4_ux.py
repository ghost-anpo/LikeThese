from __future__ import annotations

import contextlib
import io
import json
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "wsl"))

import catalog
import review_server
import thumb_prewarm


class Sprint4UXTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.source = self.root / "source"
        self.source.mkdir()
        self.db = self.root / "catalog.sqlite3"
        self.preview = self.root / "preview"
        self.token = "sprint4-ux-token-with-at-least-32-characters"

    def scan(self):
        catalog.command_scan(SimpleNamespace(database=str(self.db), source=str(self.source), source_identity="sprint4"))
        db = self.enterContext(contextlib.closing(sqlite3.connect(self.db)))
        db.row_factory = sqlite3.Row
        return db, catalog.get_source_id(db, "sprint4")

    def archive(self, db, source_id, path, sha):
        batch = self.root / "batch"
        batch.mkdir()
        dest = batch / path.name
        path.rename(dest)
        with db:
            cursor = db.execute(
                """INSERT INTO archive_batches(source_id, name, archive_root, created_at, updated_at)
                   VALUES (?, 'batch', ?, 'now', 'now')""", (source_id, str(self.root)),
            )
            db.execute(
                """INSERT INTO archive_items(batch_id, source_id, sha256, original_relative_path, state)
                   VALUES (?, ?, ?, ?, 'archived')""", (cursor.lastrowid, source_id, sha, path.name),
            )
        return dest

    def start_server(self, launcher=None):
        app = review_server.ReviewApplication({
            "port": 0, "token": self.token, "legacyAssetsRoot": str(ROOT / "archive" / "review-ui-v1"),
            "previewRoot": str(self.preview), "database": str(self.db),
            "sourceIdentity": "sprint4", "taxonomyPath": str(ROOT / "config" / "taxonomy.json"),
            "windowsEntry": str(ROOT / "image-library.ps1"), "runtimeRoot": str(self.root / "runtime"),
        }, explorer_launcher=launcher)
        thread = threading.Thread(target=app.run, daemon=True)
        thread.start()
        for _ in range(100):
            if app.server is not None:
                break
            time.sleep(0.01)
        self.assertIsNotNone(app.server)
        self.addCleanup(thread.join, 1)
        self.addCleanup(app.server.shutdown)
        self.url = f"http://127.0.0.1:{app.server.server_port}"
        return app

    def request(self, path, method="GET", authorized=True):
        headers = {"X-Review-Token": self.token} if authorized else {}
        request = urllib.request.Request(self.url + path, headers=headers, method=method)
        return urllib.request.urlopen(request, timeout=1)

    def test_migration_preserves_state_and_expands_categories(self):
        db, source_id = self.scan()
        db.execute("DROP TABLE organization_state")
        catalog.migrate_schema_v17_to_v18(db)
        db.execute("PRAGMA user_version = 19")
        with db:
            db.execute(
                "INSERT INTO organization_state VALUES (?, 'old', 'artwork', 'done', 'manual', 'note', 'then')",
                (source_id,),
            )
        catalog.initialize_schema(db)
        self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], catalog.SCHEMA_VERSION)
        row = db.execute("SELECT * FROM organization_state").fetchone()
        self.assertEqual(tuple(row), (source_id, "old", "artwork", "done", "manual", "note", "then"))
        with db:
            db.executemany(
                "INSERT INTO organization_state VALUES (?, ?, ?, 'pending', NULL, NULL, 'now')",
                [(source_id, category, category) for category in ("game", "meme")],
            )
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("UPDATE organization_state SET category = 'invalid'")

    def test_organization_privacy_and_meme_evidence(self):
        for name in ("nsfw", "explicit", "private", "wd", "ocr", "adult", "normal", "flag", "tag"):
            (self.source / f"{name}.png").write_text(name)
        db, source_id = self.scan()
        with db:
            db.execute("UPDATE assets SET content_type = 'artwork', classification_status = 'classified', sensitivity = 'normal'")
            db.execute("UPDATE assets SET sensitivity = 'adult' WHERE relative_path = 'adult.png'")
            db.execute("UPDATE assets SET is_meme = 1 WHERE relative_path = 'flag.png'")
            db.execute("UPDATE assets SET purpose_tags_json = ? WHERE relative_path = 'tag.png'", ('["meme"]',))
            db.execute("""
                INSERT INTO manual_privacy_state
                SELECT source_id, sha256, 'private_self', 'manual', 'now'
                FROM assets WHERE relative_path = 'private.png'
            """)
            db.executemany(
                """INSERT INTO specialized_analysis(
                       source_id, sha256, analysis_kind, model_id, model_revision,
                       preprocessing_version, provider, status, analyzed_at, result_json)
                   SELECT source_id, sha256, ?, 'test', '1', 1, 'cpu', 'succeeded', 'now', ?
                   FROM assets WHERE relative_path = ?""",
                [
                    ("nsfw_image_classifier", '{"label":"nsfw"}', "nsfw.png"),
                    ("explicit_region_detector", '{"explicitCandidate":true}', "explicit.png"),
                    ("wd_tagger", '{"rating":"questionable"}', "wd.png"),
                    ("text_safety_ocr", '{"privacyTags":["address"]}', "ocr.png"),
                ],
            )
        items = {item["relativePath"]: item for item in catalog.query_organization(db, source_id)["items"]}
        cards = catalog.organization_counts(db, source_id)["categories"]
        artwork = next(card for card in cards if card["key"] == "artwork")
        self.assertEqual(artwork["coverSha256"], items["normal.png"]["sha256"])
        self.assertEqual(
            {name for name, item in items.items() if item["isSensitive"]},
            {"nsfw.png", "explicit.png", "private.png", "wd.png", "ocr.png", "adult.png"},
        )
        self.assertEqual(items["private.png"]["manualPrivacy"], "private_self")
        self.assertEqual(items["adult.png"]["sensitivity"], "adult")
        self.assertEqual(items["normal.png"]["sensitivity"], "normal")
        for name in ("flag.png", "tag.png"):
            self.assertEqual((items[name]["category"], items[name]["suggestedCategory"]), ("meme", "meme"))

    def test_reveal_authentication_active_path_and_archive_fallback(self):
        path = self.source / "with space.png"
        path.write_bytes(b"test image")
        sha = catalog.hash_file(path)
        db, source_id = self.scan()
        launched = []
        self.start_server(launched.append)
        endpoint = f"/api/items/{sha}/reveal-in-explorer"
        with self.assertRaises(urllib.error.HTTPError) as denied:
            self.request(endpoint, "POST", authorized=False)
        self.assertEqual(denied.exception.code, 403)
        self.assertEqual(launched, [])
        windows_path = r"C:\example\with space.png"
        self.assertEqual(review_server._linux_to_windows_path(Path("/mnt/c/example/with space.png")), windows_path)
        with patch.object(review_server.subprocess, "check_output", return_value=windows_path + "\r\n") as convert:
            for archived in (False, True):
                if archived:
                    path = self.archive(db, source_id, path, sha)
                with self.request(endpoint, "POST") as response:
                    self.assertEqual(json.load(response), {"opened": True, "windowsPath": windows_path})
                convert.assert_called_with(["wslpath", "-w", str(path)], text=True)
        self.assertEqual(launched, [["explorer.exe", f"/select,{windows_path}"]] * 2)
        path.unlink()
        with self.assertRaises(urllib.error.HTTPError) as missing:
            self.request(endpoint, "POST")
        self.assertEqual(missing.exception.code, 404)

    def test_thumbnail_cache_headers(self):
        source = self.source / "photo.png"
        Image.new("RGB", (8, 8)).save(source)
        self.scan()
        app = self.start_server()
        sha = catalog.hash_file(source)
        target = app.thumbnail_root / f"{sha}.jpg"
        Image.new("RGB", (4, 4)).save(target)
        with self.request(f"/thumb/{sha}.jpg") as response:
            self.assertEqual(response.headers.get_all("Cache-Control"), ["private, max-age=86400"])
            self.assertEqual(response.read(), target.read_bytes())
        with patch.object(app, "ensure_thumbnail", return_value=target) as thumbnail:
            with self.request(f"/thumb/{sha}.jpg?refresh=1") as response:
                self.assertEqual(response.headers.get_all("Cache-Control"), ["no-store"])
            thumbnail.assert_called_once_with(sha, True)

    def test_prewarm_generates_active_and_archived_and_skips_existing(self):
        images = {}
        for name, color in (("active.png", "red"), ("archived.png", "blue"), ("cached.png", "green")):
            path = self.source / name
            Image.new("RGB", (64, 32), color).save(path)
            images[name] = catalog.hash_file(path)
        db, source_id = self.scan()
        self.archive(db, source_id, self.source / "archived.png", images["archived.png"])
        thumbs = self.preview / "thumbs"
        thumbs.mkdir(parents=True)
        cached = thumbs / f"{images['cached.png']}.jpg"
        cached.write_bytes(b"already cached")
        argv = [
            "thumb_prewarm.py", "--database", str(self.db), "--source-identity", "sprint4",
            "--source-root", str(self.source), "--preview-root", str(self.preview),
            "--max-side", "16", "--workers", "2",
        ]
        with patch.object(sys, "argv", argv), contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(thumb_prewarm.main(), 0)
        self.assertEqual(json.loads(output.getvalue()), {"generated": 2, "skipped": 1, "failed": 0})
        self.assertEqual(cached.read_bytes(), b"already cached")
        for name in ("active.png", "archived.png"):
            with Image.open(thumbs / f"{images[name]}.jpg") as thumbnail:
                self.assertEqual((thumbnail.format, thumbnail.size), ("JPEG", (16, 8)))
