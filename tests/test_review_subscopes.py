"""Isolated catalog, library and template tests using local synthetic media."""

from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
import json
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "wsl"))

import catalog
import clipstral_index
import color_spectrum
import face_scanner
from pattern_templates import extract_anchors, ocr_terms, ridge_scores
from review_server import ReviewApplication
import semantic_index


class ReviewSubScopes(unittest.TestCase):
    def setUp(self):
        sandbox = tempfile.TemporaryDirectory()
        self.addCleanup(sandbox.cleanup)
        self.root = Path(sandbox.name)
        self.source = self.root / "Main"
        self.source.mkdir()
        self.paths = {}
        self.shas = {}
        for index, key in enumerate(["iPad/old.png", "iPad/new.png", "iPad/neighbor.png",
                                     "Cap_%/desktop.png", "CapXX/other.png", "root.png"]):
            path = self.source / key
            path.parent.mkdir(exist_ok=True)
            Image.new("RGB", (30, 20), (100 + index, 100, 100)).save(path)
            self.paths[key] = path
            self.shas[key] = catalog.hash_file(path)
        (self.source / ".hidden").mkdir()
        (self.source / "OPPO").mkdir()
        self.database = self.root / "catalog.sqlite3"
        self.scan()
        self.token = "disposable-review-token" * 2
        self.app = ReviewApplication({
            "port": 0, "token": self.token, "database": str(self.database), "sourceIdentity": "main",
            "taxonomyPath": str(ROOT / "config/taxonomy.json"), "runtimeRoot": str(self.root / "runtime"),
            "previewRoot": str(self.root / "preview"), "trashRoot": str(self.root / "trash"),
            "ocrIndexPath": str(self.root / "ocr.sqlite3"), "windowsEntry": "unused.ps1", "wslHome": "/home/test",
        })
        thread = threading.Thread(target=self.app.run, daemon=True)
        thread.start()
        for _ in range(150):
            if self.app.server:
                break
            time.sleep(.01)
        self.assertIsNotNone(self.app.server)
        self.addCleanup(thread.join, 3)
        self.addCleanup(self.app.server.shutdown)
        self.origin = f"http://127.0.0.1:{self.app.server.server_port}"

    def scan(self, scope=""):
        return catalog.command_scan(SimpleNamespace(database=str(self.database), source=str(self.source),
                                                    source_identity="main", sub_scope=scope))

    def request(self, path, *, sub_scope="", method="GET", body=None, status=200, source_id=1, **params):
        query = urlencode(dict(sourceId=source_id, rating="all", **params,
                               **({"subScope": sub_scope} if sub_scope is not None else {})))
        request = Request(self.origin + path + "?" + query, method=method, headers={
            "X-Review-Token": self.token, "Content-Type": "application/json",
        }, data=None if body is None else json.dumps(body).encode())
        try:
            response = urlopen(request, timeout=15)
        except HTTPError as error:
            response = error
        with response:
            raw = response.read()
            self.assertEqual(response.status, status, (path, raw[:1200]))
            return json.loads(raw) if response.headers.get_content_type() == "application/json" else raw

    def test_folder_overview_respects_current_privacy_and_sibling_boundary(self):
        inside = self.shas["Cap_%/desktop.png"]
        outside = self.shas["CapXX/other.png"]
        other = self.shas["root.png"]
        self.app.store.save_privacy_decisions([inside, outside, other], "normal")
        with closing(self.app.store.connect()) as db, db:
            db.executemany("""INSERT INTO asset_metadata
                (source_id,sha256,status,extractor_version,source_app,extracted_at)
                VALUES(1,?,'ok',1,?,'now')""", [(inside, "Camera"), (outside, "Camera"), (other, "Other")])
        folder = self.app.for_library(1, "Cap_%")
        def apps():
            return folder.store.list_places("safe", visual_rating=True, filters_only=True)["sourceApps"]
        self.assertEqual(apps(), [{"sourceApp": "Camera", "count": 1}])
        query = {"classification": ["all"], "rating": ["safe"]}
        self.assertEqual(folder.gallery_overview(query, space="safe")["shas"], [inside])
        self.app.store.save_privacy_decisions([inside], "nsfw")
        self.assertEqual(folder.gallery_overview(query, space="safe")["shas"], [])
        self.assertEqual(apps(), [])

    def test_library_rebind_and_delete_index_only(self):
        renamed = self.root / "Main-new"
        self.source.rename(renamed)
        payload = self.request("/api/libraries/1", method="POST", body={"path": str(renamed)})
        self.assertEqual(payload["linuxPath"], str(renamed))
        self.assertEqual(len(self.request("/api/gallery", classification="all")["items"]), 6)
        self.request("/api/libraries/1", method="DELETE", body={"confirm": False}, status=400)
        self.request("/api/libraries/1", method="DELETE", body={"confirm": True})
        self.assertEqual(self.request("/api/libraries", source_id="")["libraries"], [])
        for key, sha in self.shas.items():
            self.assertEqual(catalog.hash_file(renamed / key), sha)
        with closing(sqlite3.connect(self.database)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM assets").fetchone()[0], 0)
            self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])


if __name__ == "__main__":
    unittest.main()
