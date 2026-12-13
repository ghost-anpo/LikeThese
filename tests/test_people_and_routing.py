from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
from contextlib import closing, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "wsl"))

import catalog
import review_server
import semantic_index


class PeopleAndRoutingTests(unittest.TestCase):
    token = "people-and-routing-test-token-012345"

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.database = self.root / "catalog.sqlite3"
        with closing(catalog.connect_database(str(self.database))[0]) as db, db:
            db.executemany(
                "INSERT INTO sources(id, identity, linux_root, created_at) VALUES (?, ?, ?, 'now')",
                [(1, "test", str(self.root)), (2, "other", str(self.root))],
            )
            db.executemany(
                "INSERT INTO face_clusters(id, source_id, name, face_count, updated_at) VALUES (?, ?, ?, ?, 'now')",
                [(1, 1, "人物 1", 3), (2, 1, "人物 2", 2), (3, 2, "人物 3", 1)],
            )
            db.executemany(
                """INSERT INTO face_detections
                   (source_id, sha256, face_index, bbox_json, det_score, embedding, cluster_id, updated_at)
                   VALUES (1, ?, ?, '{}', 1, X'', ?, 'now')""",
                [("a" * 64, 0, 1), ("a" * 64, 1, 1), ("a" * 64, 2, 1),
                 ("b" * 64, 0, 2), ("c" * 64, 0, 2)],
            )
        self.app = review_server.ReviewApplication({
            "host": "127.0.0.1", "port": 0, "token": self.token,
            "legacyAssetsRoot": str(ROOT / "archive" / "review-ui-v1"), "previewRoot": str(self.root / "preview"),
            "database": str(self.database), "sourceIdentity": "test",
            "taxonomyPath": str(ROOT / "config" / "taxonomy.json"),
            "windowsEntry": str(ROOT / "image-library.ps1"), "runtimeRoot": str(self.root / "runtime"),
        })
        # Capture the actual HTTP handler so these route tests can run without sockets.
        with patch.object(review_server, "ThreadingHTTPServer") as server:
            self.app.run(start_background_warmup=False)
        self.handler = server.call_args.args[1]

    def request(self, path, body=None, *, expected=200, authenticated=True):
        handler = self.handler.__new__(self.handler)
        handler.path = path
        handler.client_address = ("127.0.0.1", 0)
        data = json.dumps(body).encode() if body is not None else b""
        handler.headers = {"Host": "127.0.0.1", "Content-Length": str(len(data))}
        if authenticated:
            handler.headers["X-Review-Token"] = self.token
        handler.rfile = io.BytesIO(data)
        handler._json = Mock()
        if body is None:
            handler.do_GET()
        else:
            handler.do_POST()
        handler._json.assert_called_once()
        status, payload = handler._json.call_args.args
        self.assertEqual(status, expected, payload)
        return payload

    def test_reopen_preserves_pinned_people(self):
        self.request("/api/people/1/pin", {"pinned": True})
        with closing(catalog.connect_database(str(self.database))[0]) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], catalog.SCHEMA_VERSION)
            columns = {row["name"]: row for row in db.execute("PRAGMA table_info(face_clusters)")}
            for name in ("is_pinned", "is_hidden"):
                self.assertEqual((columns[name]["type"], columns[name]["notnull"], columns[name]["dflt_value"]),
                                 ("INTEGER", 1, "0"))
            self.assertEqual(
                [tuple(row) for row in db.execute("SELECT id, is_pinned, is_hidden FROM face_clusters ORDER BY id")],
                [(1, 1, 0), (2, 0, 0), (3, 0, 0)],
            )
