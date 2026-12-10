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

    def test_collections_crud_order_and_source_isolation(self):
        self.start_server({})
        with closing(sqlite3.connect(self.database)) as connection, connection:
            other_source = connection.execute(
                "INSERT INTO sources(identity, linux_root, created_at) VALUES ('other', ?, 'now')",
                (str(self.source),),
            ).lastrowid
            other_id = connection.execute(
                """INSERT INTO smart_collections(source_id, name, query_text, created_at, updated_at)
                   VALUES (?, 'Trees', 'other source', 'now', 'now')""",
                (other_source,),
            ).lastrowid
        other_path = f"{self.collections}/{other_id}"
        self.assertEqual(self.api(self.collections), {"collections": []})
        self.api(self.collections, authenticated=False, expected=403)
        self.save({"name": "Trees", "queryText": "forest"}, authenticated=False, expected=403)
        self.assertEqual(self.api(other_path, method="DELETE"), {"deleted": False})
        self.api(f"{other_path}/items", expected=404)
        with patch.object(review_server, "utc_now", side_effect=["created", "second", "updated"]):
            first = self.save({"name": " Trees ", "queryText": " forest "})["collection"]
            second = self.save({"name": "Beach", "queryText": "ocean", "minScore": -1})["collection"]
            updated = self.save({"name": "Trees", "queryText": "pine trees", "minScore": 1.5})["collection"]
        self.assertEqual(first, {
            "id": first["id"], "name": "Trees", "queryText": "forest", "minScore": 0.08,
            "createdAt": "created", "updatedAt": "created",
        })
        self.assertEqual(second["minScore"], 0.0)
        self.assertEqual(updated, dict(first, queryText="pine trees", minScore=0.9, updatedAt="updated"))
        self.assertEqual(self.api(self.collections), {"collections": [updated, second]})
        item_path = f"{self.collections}/{first['id']}"
        self.api(item_path, method="DELETE", authenticated=False, expected=403)
        self.assertEqual(self.api(item_path, method="DELETE"), {"deleted": True})
        self.assertEqual(self.api(item_path, method="DELETE"), {"deleted": False})
        self.api(f"{item_path}/items", expected=404)
        self.assertEqual(self.api(self.collections), {"collections": [second]})

    def test_collection_validation(self):
        self.start_server({})
        valid = {"name": "Trees", "queryText": "forest"}
        for invalid in (
            {"name": " "}, {"name": "n" * 49}, {"name": 1},
            {"queryText": ""}, {"queryText": "q" * 201}, {"queryText": []},
            {"minScore": None}, {"minScore": True}, {"minScore": "0.5"},
            {"minScore": float("nan")}, {"minScore": float("inf")}, {"minScore": -float("inf")},
        ):
            with self.subTest(invalid=invalid):
                self.save(dict(valid, **invalid), expected=400)
        self.assertEqual(self.api(self.collections), {"collections": []})
        self.save({"name": "n" * 48, "queryText": "q" * 200})

    def test_collection_items_use_saved_query_threshold_and_limit(self):
        self.start_server({"forest.jpg": b"forest", "pine.jpg": b"pine", "beach.jpg": b"beach"})
        model = semantic_index.DEFAULT_MODEL_ID
        with closing(sqlite3.connect(self.database)) as connection, connection:
            semantic_index.upsert_embeddings(connection, self.source_id, model, [
                (self.shas["forest.jpg"], [1, 0]), (self.shas["pine.jpg"], [4, 3]),
                (self.shas["beach.jpg"], [0, 1]),
            ], "now")
        collection = self.save({"name": "Trees", "queryText": "forest", "minScore": 0.7})["collection"]
        path = f"{self.collections}/{collection['id']}/items"
        self.api(path, authenticated=False, expected=403)
        self.api(f"{path}?limit=bad", expected=400)
        with patch.object(self.application, "encode_semantic_query", return_value=[1, 0]) as encode:
            result = self.api(path)
            encode.assert_called_once_with("forest", model)
            self.assertEqual(self.api(f"{path}?limit=1"), dict(result, items=result["items"][:1]))
        self.assertTrue(result["ready"])
        self.assertEqual(result["indexedCount"], 3)
        self.assertEqual(result["query"], "forest")
        self.assertEqual(result["collection"], collection)
        self.assertEqual([item["sha256"] for item in result["items"]],
                         [self.shas["forest.jpg"], self.shas["pine.jpg"]])

    def test_category_covers_use_the_newest_safe_active_image(self):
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
        self.assertEqual(by_category["photo"]["coverSha256"], self.shas["newer.jpg"])
        self.assertEqual(by_category["document"]["coverSha256"], "")
        self.assertEqual(by_category["document"]["count"], 1)
        self.assertEqual(by_category["artwork"]["coverSha256"], "")

    def test_original_video_ranges_and_mime_types(self):
        data = b"0123456789abcdefghijklmnopqrstuvwxyz"
        videos = {"one.mp4": "video/mp4", "two.webm": "video/webm",
                  "three.MOV": "video/quicktime", "four.m4v": "video/mp4"}
        self.start_server({name: data + name.encode() for name in videos} | {"empty.mp4": b""})
        for name, mime_type in videos.items():
            with self.subTest(name=name):
                path = f"/original/{self.shas[name]}"
                headers, payload = self.request(path)
                self.assertEqual(payload, data + name.encode())
                self.assertEqual(headers["Content-Type"], mime_type)
                self.assertEqual(headers["Accept-Ranges"], "bytes")
                self.assertIsNone(headers["Content-Range"])
        path = f"/original/{self.shas['one.mp4']}"
        original = data + b"one.mp4"
        size = len(original)
        for value, start, end in (
            ("bytes=0-9", 0, 9), ("bytes=10-", 10, size - 1), ("bytes=-5", size - 5, size - 1),
            ("bytes=-100", 0, size - 1), ("bytes=12-100", 12, size - 1),
        ):
            with self.subTest(value=value):
                headers, payload = self.request(path, headers={"Range": value}, expected=206)
                self.assertEqual(headers["Content-Range"], f"bytes {start}-{end}/{size}")
                self.assertEqual(headers["Content-Length"], str(end - start + 1))
                self.assertEqual(headers["Accept-Ranges"], "bytes")
                self.assertEqual(payload, original[start:end + 1])
        self.request(path, headers={"Range": "bytes=0-9"}, authenticated=False, expected=403)
        for name, length, value in (
            ("one.mp4", size, f"bytes={size}-"),
            ("one.mp4", size, "bytes=5-4"),
            ("one.mp4", size, "bytes=-0"),
            ("one.mp4", size, "bytes=0-1,4-5"),
            ("one.mp4", size, "bytes=-"),
            ("empty.mp4", 0, "bytes=0-0"),
        ):
            with self.subTest(name=name, value=value):
                headers, payload = self.request(
                    f"/original/{self.shas[name]}", headers={"Range": value}, expected=416,
                )
                self.assertEqual(headers["Content-Range"], f"bytes */{length}")
                self.assertEqual(headers["Accept-Ranges"], "bytes")
                self.assertEqual(payload, b"")

    def test_semantic_index_task_command_and_preflight(self):
        self.start_server({})
        manager = self.application.tasks
        command = [
            sys.executable, str(ROOT / "wsl" / "semantic_index.py"), "index",
            "--database", str(self.database), "--source-identity", self.identity,
            "--source-root", str(self.source), "--batch-size", "32", "--preview-root", str(self.root / "runtime" / "preview"),
        ]
        with patch.object(Path, "home", return_value=self.root):
            self.assertEqual(manager._command("semantic-index", {}), command)
            self.assertEqual(manager._command("semantic-index", {"limit": 0}), command)
            with self.assertRaises(ValueError):
                manager._command("semantic-index", {"limit": -1})
            python = self.root / ".local/share/image-library/venvs/joycaption/bin/python3"
            python.parent.mkdir(parents=True)
            python.touch(mode=0o755)
            self.assertEqual(manager._command("semantic-index", {"limit": 42}),
                             [str(python), *command[1:], "--limit", "42"])
        self.assertIn("semantic-index", {task["name"] for task in manager.specs()})
        with patch.object(self.application.preflight, "_probe_gpu", return_value={}):
            self.assertTrue(self.api("/api/preflight?task=semantic-index")["canStart"])


if __name__ == "__main__":
    unittest.main()
