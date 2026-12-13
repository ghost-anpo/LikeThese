from __future__ import annotations

import hashlib
import io
import json
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from contextlib import closing, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "wsl"))

import catalog
import review_server
import semantic_index


class BackendApiTests(unittest.TestCase):
    token = "smart-collections-test-token-012345"
    collections = "/api/smart-collections"

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = self.root / "source"
        self.source.mkdir()
        self.database = self.root / "catalog.sqlite3"
        self.identity = "smart-collections-test"

    def start_server(self, files):
        self.shas = {}
        for name, data in files.items():
            (self.source / name).write_bytes(data)
            self.shas[name] = hashlib.sha256(data).hexdigest()
        with redirect_stdout(io.StringIO()):
            catalog.command_scan(SimpleNamespace(
                database=str(self.database), source=str(self.source), source_identity=self.identity,
            ))
        self.application = review_server.ReviewApplication({
            "host": "127.0.0.1", "port": 0, "token": self.token,
            "assetsRoot": str(self.root), "previewRoot": str(self.root / "preview"),
            "database": str(self.database), "sourceIdentity": self.identity,
            "taxonomyPath": str(ROOT / "config" / "taxonomy.json"),
            "windowsEntry": str(ROOT / "image-library.ps1"), "runtimeRoot": str(self.root / "runtime"),
        })
        thread = threading.Thread(target=self.application.run, daemon=True)
        thread.start()
        deadline = time.monotonic() + 5
        while self.application.server is None and time.monotonic() < deadline:
            time.sleep(0.01)
        server = self.application.server
        self.assertIsNotNone(server)
        self.addCleanup(thread.join, 5)
        self.addCleanup(server.shutdown)
        self.base = f"http://127.0.0.1:{server.server_port}"
        self.opener = build_opener(ProxyHandler({}))
        with closing(sqlite3.connect(self.database)) as connection:
            self.source_id = catalog.get_source_id(connection, self.identity)

    def request(self, path, *, method="GET", body=None, headers=None, authenticated=True, expected=200):
        request_headers = dict(headers or {})
        if authenticated:
            request_headers["X-Review-Token"] = self.token
        data = json.dumps(body).encode() if body is not None else None
        request = Request(self.base + path, data=data, headers=request_headers, method=method)
        try:
            response = self.opener.open(request, timeout=5)
        except HTTPError as error:
            response = error
        with response:
            payload = response.read()
            self.assertEqual(response.code, expected, payload)
            return response.headers, payload

    def api(self, path, **kwargs):
        return json.loads(self.request(path, **kwargs)[1])

    def save(self, body, **kwargs):
        return self.api(self.collections, method="POST", body=body, **kwargs)

    def test_category_covers_use_only_safe_active_images(self):
        names = (
            "older.jpg", "newer.jpg", "private.jpg", "adult.jpg", "conflict.jpg",
            "private-only.jpg", "ocr-adult.jpg", "missing.jpg", "video.mp4",
        )
        self.start_server({name: name.encode() for name in names})
        with closing(sqlite3.connect(self.database)) as connection, connection:
            for index, name in enumerate(names):
                category = "document" if name == "private-only.jpg" else "photo"
                timestamp = f"2026-01-{index + 1:02d}T01:00:00Z"
                connection.execute(
                    "UPDATE assets SET sensitivity = ?, state = ? WHERE source_id = ? AND sha256 = ?",
                    ("adult" if name == "adult.jpg" else "normal",
                     "missing" if name == "missing.jpg" else "active", self.source_id, self.shas[name]),
                )
                connection.execute(
                    """INSERT INTO organization_state(source_id, sha256, category, status, updated_at)
                       VALUES (?, ?, ?, 'done', ?)""",
                    (self.source_id, self.shas[name], category, timestamp),
                )
            for name in ("private.jpg", "private-only.jpg"):
                connection.execute(
                    """INSERT INTO manual_privacy_state(source_id, sha256, tag, basis, updated_at)
                       VALUES (?, ?, 'private_self', 'manual', 'now')""",
                    (self.source_id, self.shas[name]),
                )
            for name, kind, evidence in (
                ("conflict.jpg", "nsfw_image_classifier", {"label": "NSFW"}),
                ("ocr-adult.jpg", "text_safety_ocr", {"adultTags": ["explicit_text"]}),
            ):
                connection.execute(
                    """INSERT INTO specialized_analysis(
                           source_id, sha256, model_id, model_revision, preprocessing_version, provider,
                           status, analyzed_at, analysis_kind, result_json)
                       VALUES (?, ?, 'synthetic', '1', 1, 'test', 'succeeded', 'now', ?, ?)""",
                    (self.source_id, self.shas[name], kind, json.dumps(evidence)),
                )
        cards = self.api("/api/organization")["cards"]
        self.assertEqual(cards, self.api("/api/organization/counts")["categories"])
        by_category = {card["key"]: card for card in cards}
        self.assertIn(by_category["photo"]["coverSha256"], {self.shas["older.jpg"], self.shas["newer.jpg"]})
        self.assertEqual(by_category["document"]["coverSha256"], self.shas["private-only.jpg"])
        self.assertTrue(by_category["document"]["coverSensitive"])
        self.assertEqual(by_category["document"]["count"], 1)
        self.assertEqual(by_category["artwork"]["coverSha256"], "")

        # A privacy edit made by another connection must invalidate a warm album.
        def safe_cover():
            cards = self.api("/api/albums?rating=safe")["categories"]
            return next(card["coverSha256"] for card in cards if card["key"] == "photo")

        cover = safe_cover()
        self.assertTrue(cover)
        with closing(sqlite3.connect(self.database)) as connection, connection:
            connection.execute(
                """INSERT OR REPLACE INTO manual_privacy_state(source_id, sha256, tag, basis, updated_at)
                   VALUES (?, ?, 'private_self', 'manual', 'now')""", (self.source_id, cover),
            )
        self.assertNotEqual(safe_cover(), cover)


if __name__ == "__main__":
    unittest.main()
