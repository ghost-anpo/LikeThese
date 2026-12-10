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
            db.executescript("""
                CREATE TABLE face_clusters (
                    id INTEGER PRIMARY KEY, source_id INTEGER NOT NULL REFERENCES sources(id),
                    name TEXT NOT NULL, is_named INTEGER NOT NULL DEFAULT 0,
                    face_count INTEGER NOT NULL DEFAULT 0, cover_face_id INTEGER, centroid BLOB, updated_at TEXT NOT NULL
                );
                CREATE TABLE face_detections (
                    id INTEGER PRIMARY KEY, source_id INTEGER NOT NULL REFERENCES sources(id),
                    sha256 TEXT NOT NULL, face_index INTEGER NOT NULL, bbox_json TEXT NOT NULL,
                    det_score REAL NOT NULL, embedding BLOB NOT NULL, crop_relpath TEXT NOT NULL DEFAULT '',
                    cluster_id INTEGER REFERENCES face_clusters(id), updated_at TEXT NOT NULL
                );
            """)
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

    def test_migrates_legacy_clusters_once_without_changing_version(self):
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

    def test_pin_and_hide_are_source_scoped_and_order_by_distinct_photos(self):
        def clusters():
            return self.request("/api/people")["clusters"]

        self.assertEqual([(row["id"], row["photoCount"]) for row in clusters()], [(2, 2), (1, 1)])
        self.request("/api/people/1/pin", {"pinned": True}, expected=403, authenticated=False)
        self.request("/api/people/1/pin", {"pinned": 1}, expected=400)
        self.request("/api/people/3/pin", {"pinned": True}, expected=404)
        self.request("/api/people/3/hide", {"hidden": True}, expected=404)
        self.assertEqual(self.request("/api/people/1/pin", {"pinned": True}), {"id": 1, "isPinned": True})
        self.assertEqual([row["id"] for row in clusters()], [1, 2])
        self.assertEqual(self.request("/api/people/1/hide", {"hidden": True}), {"id": 1, "isHidden": True})
        self.assertIs(clusters()[0]["isHidden"], True)
        self.request("/api/people/1/hide", {"hidden": False})
        self.assertIs(clusters()[0]["isHidden"], False)
        self.request("/api/people/1/pin", {"pinned": False})
        self.assertEqual([row["id"] for row in clusters()], [2, 1])

    def test_v2_people_hides_illustrated_only_clusters_and_keeps_mixed(self):
        with closing(catalog.connect_database(self.database)[0]) as db, db:
            db.execute("INSERT INTO scan_runs(id, source_id, started_at, status) VALUES (1, 1, 'now', 'complete')")
            db.executemany("""
                INSERT INTO assets(source_id, relative_path, size_bytes, mtime_ns, sha256,
                                   extension, media_kind, classifier_supported, state, first_seen_at,
                                   last_seen_at, last_seen_run_id, classification_status, content_type)
                VALUES(1, ?, 100, 1, ?, '.jpg', 'image', 1, 'active', 'now', 'now', 1, 'classified', ?)
            """, [(letter + ".jpg", letter * 64, category)
                  for letter, category in (("a", "other"), ("b", "game"), ("c", "photo"))])
            db.execute("""
                INSERT INTO specialized_analysis(source_id, sha256, model_id, model_revision,
                    preprocessing_version, provider, status, analysis_kind, analyzed_at, general_tags_json)
                VALUES(1, ?, 'fixture', '1', 1, 'test', 'succeeded', 'wd_tagger', 'now', ?)
            """, ("a" * 64, json.dumps([{"name": "anime_style", "score": 0.92}])))
        default = self.request("/api/people?rating=all")
        self.assertEqual([row["id"] for row in default["clusters"]], [2])
        self.assertEqual(default["illustratedClusterCount"], 1)
        toggled = self.request("/api/people?rating=all&includeIllustrated=1")
        self.assertEqual({row["id"]: row["isIllustrated"] for row in toggled["clusters"]}, {1: True, 2: False})

    def test_smart_collection_honors_saved_visual_threshold(self):
        source = self.root / "source"
        source.mkdir()
        for name in ("above.jpg", "below.jpg"):
            (source / name).write_bytes(name.encode())
        with redirect_stdout(io.StringIO()):
            catalog.command_scan(SimpleNamespace(
                database=str(self.database), source=str(source), source_identity="test",
            ))
        with closing(self.app.store.connect()) as db, db:
            shas = dict(db.execute("SELECT relative_path, sha256 FROM assets WHERE source_id = 1"))
            semantic_index.upsert_embeddings(db, 1, semantic_index.DEFAULT_MODEL_ID, [
                (shas["above.jpg"], [0.12, 0.99]), (shas["below.jpg"], [0.07, 0.99]),
            ], "now")
            db.execute("UPDATE face_detections SET sha256 = ? WHERE cluster_id = 1", (shas["above.jpg"],))
        self.assertEqual(self.request("/api/gallery?personId=1&classification=all")["total"], 1)
        detail = self.request(f"/api/items/{shas['above.jpg']}?detail=1")
        self.assertEqual([person["id"] for person in detail["people"]], [1])
        self.assertNotIn("people", self.request(f"/api/items/{shas['above.jpg']}"))
        self.assertEqual(
            self.request("/api/gallery?personId=1&shaOnly=1&classification=all")["sha256s"],
            [shas["above.jpg"]],
        )
        saved = self.request("/api/smart-collections", {"name": "树林", "queryText": "forest", "minScore": 0.095})
        with (
            patch.object(self.app, "encode_semantic_query", return_value=[1, 0]),
            patch.object(review_server.ocr_semantic_index, "index_status", return_value={"ready": False}),
        ):
            result = self.request(f"/api/smart-collections/{saved['collection']['id']}/items")
            self.assertEqual([row["sha256"] for row in result["items"]], [shas["above.jpg"]])
            self.assertEqual(self.request("/api/semantic-search?q=forest")["items"], [])
            cover_path = f"/api/smart-collections/{saved['collection']['id']}/cover"
            self.assertEqual(self.request(cover_path)["coverSha256"], shas["above.jpg"])
            self.app.store.save_privacy_decisions([shas["above.jpg"]], "nsfw")
            self.assertEqual(self.request(cover_path)["coverSha256"], "")
            self.request(cover_path, expected=403, authenticated=False)

    def test_visual_worker_can_warm_up_without_encoding(self):
        with (
            patch.object(semantic_index, "Siglip2Encoder") as encoder,
            patch.object(sys, "stdin", io.StringIO('null\n')),
            redirect_stdout(io.StringIO()) as output,
        ):
            semantic_index._text_worker(semantic_index.DEFAULT_MODEL_ID)
        encoder.assert_called_once_with(semantic_index.DEFAULT_MODEL_ID)
        encoder.return_value.encode_text.assert_not_called()
        self.assertEqual(json.loads(output.getvalue()), {"ready": True})
