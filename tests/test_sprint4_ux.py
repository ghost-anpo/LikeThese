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
