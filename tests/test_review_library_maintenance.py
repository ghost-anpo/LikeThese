"""Exercise the v2 library, maintenance and tool APIs against disposable data."""

from contextlib import closing, redirect_stdout
import errno
from io import StringIO
import json
from pathlib import Path
import shutil
import sqlite3
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "wsl"))

import catalog
import color_spectrum
import face_scanner
import input_provenance
import ocr_semantic_index
from ai_tool_registry import TOOLS
from library_registry import local_path, windows_path
from review_server import ReviewApplication


class ReviewLibraryMaintenanceTests(unittest.TestCase):
    def setUp(self):
        sandbox = tempfile.TemporaryDirectory(prefix="image-library-milestones-")
        self.addCleanup(sandbox.cleanup)
        self.root = Path(sandbox.name)
        self.photos = self.root / "first"
        self.second = self.root / "second"
        self.photos.mkdir()
        self.second.mkdir()
        self.file_a = self.photos / "flower.png"
        self.file_b = self.second / "sky.png"
        Image.new("RGB", (200, 120), "firebrick").save(self.file_a)
        Image.new("RGB", (240, 120), "skyblue").save(self.file_b)
        self.sha_a = catalog.hash_file(self.file_a)
        self.sha_b = catalog.hash_file(self.file_b)
        self.db_path = self.root / "catalog.sqlite3"
        self.index_path = self.root / "ocr-semantic-index.sqlite3"
        self.preview = self.root / "previews"
        self.hq = self.root / "hq"
        self.trash = self.root / "trash"
        self.token = "synthetic-token-" * 3
        self.scan(self.photos, "first")
        self.app = ReviewApplication({
            "port": 0, "token": self.token, "database": str(self.db_path),
            "sourceIdentity": "first", "runtimeRoot": str(self.root / "runtime"),
            "previewRoot": str(self.preview), "ocrIndexPath": str(self.index_path),
            "hqCacheRoot": str(self.hq), "trashRoot": str(self.trash), "windowsEntry": "unused.ps1",
            "taxonomyPath": str(ROOT / "config/taxonomy.json"),
        })
        thread = threading.Thread(target=self.app.run, daemon=True)
        thread.start()
        for _ in range(200):
            if self.app.server:
                break
            time.sleep(.01)
        self.assertIsNotNone(self.app.server)
        self.addCleanup(thread.join, 3)
        self.addCleanup(self.app.server.shutdown)
        self.origin = f"http://127.0.0.1:{self.app.server.server_port}"

    def scan(self, path, identity):
        catalog.command_scan(SimpleNamespace(
            database=str(self.db_path), source=str(path), source_identity=identity, limit=0,
        ))

    def request(self, route, body=None, status=200, **query):
        url = self.origin + route + ("?" + urlencode(query) if query else "")
        request = Request(url, headers={"X-Review-Token": self.token, "Content-Type": "application/json"},
                          data=None if body is None else json.dumps(body).encode())
        try:
            response = urlopen(request, timeout=10)
        except HTTPError as error:
            response = error
        with response:
            payload = json.loads(response.read())
            self.assertEqual(response.status, status, payload)
            return payload

    def add_second(self, *, activate=True, scan=True):
        second_id = self.request("/api/libraries", {"name": "第二图库", "path": str(self.second),
                                                    "activate": activate}, status=201)["id"]
        if scan:
            self.run_job("scan", second_id, limit=0)
        return second_id

    def run_job(self, name, source_id, **parameters):
        self.request("/api/jobs", {"name": name, "parameters": parameters}, status=202, sourceId=source_id)
        for _ in range(150):
            result = self.request("/api/jobs/current", sourceId=source_id)
            if result.get("status") != "running":
                self.assertEqual(result.get("status"), "succeeded", result.get("log"))
                return result
            time.sleep(.05)
        self.fail(f"{name} did not finish")

    def gallery(self, source_id=None):
        params = {"rating": "all"}
        if source_id:
            params["sourceId"] = source_id
        return {item["sha256"] for item in self.request("/api/gallery", **params)["items"]}

    def test_tool_contract_preflight_resume_and_upgrade(self):
        spec = TOOLS["color-spectrum"]
        self.assertTrue(spec.allow_full)
        self.assertEqual(spec.default_classification, "all")
        tools = self.request("/api/config", rating="all")["tasks"]
        self.assertEqual(sum(entry["name"] == spec.id for entry in tools), 1)
        preflight = self.request("/api/preflight", task=spec.id, limit=0, plan=1)
        self.assertTrue(preflight["canStart"])
        self.assertEqual(preflight["pendingCount"], 1)
        job = self.run_job(spec.id, 1, limit=0)
        self.assertEqual(job["progress"]["current"], 1)
        self.assertEqual(self.request("/api/preflight", task=spec.id, plan=1)["pendingCount"], 0)
        detail = self.request(f"/api/items/{self.sha_a}", rating="all", detail=1)
        stored = detail["toolDetails"][0]["input_provenance"]
        self.assertEqual(stored, {
            "v": 1, "input_kind": "image", "source_tier": "original", "source_width": 200,
            "source_height": 120, "processed_width": 96, "processed_height": 58, "format": "PNG",
            "jpeg_quality": None, "max_side": 96, "is_lossy_reencoded": False,
        })
        with closing(self.app.store.connect()) as db, db:
            self.assertEqual(input_provenance.get_provenance(db, 1, self.sha_a, spec.id), stored)
            db.execute("DELETE FROM ai_input_provenance")
            self.assertEqual(spec.pending(db, 1), [])
            self.assertEqual(spec.pending(db, 1, source_tier="original"), [self.sha_a])
            self.assertEqual(spec.pending(db, 1, processed_width=80), [self.sha_a])
        self.assertEqual(self.request("/api/preflight", task=spec.id, plan=1,
                                      sourceTier="original")["pendingCount"], 1)
        with redirect_stdout(StringIO()):
            result = color_spectrum.index_colors(
                self.db_path, "first", self.photos, self.preview, source_tier="original", processed_width=80,
            )
        self.assertEqual(result["indexed"], 1)

    def test_tool_records_cache_pixels_and_upgrades_to_original(self):
        cache = self.hq / self.sha_a[:2] / f"{self.sha_a}.jpg"
        cache.parent.mkdir(parents=True)
        Image.new("RGB", (1280, 960), "red").save(cache, quality=89)
        self.run_job("color-spectrum", 1, limit=1)
        path = f"/api/items/{self.sha_a}"
        provenance = self.request(path, detail=1)["toolDetails"][0]["input_provenance"]
        self.assertEqual(provenance["source_tier"], "hq_cache")
        self.assertEqual((provenance["source_width"], provenance["source_height"]), (1280, 960))
        self.assertEqual((provenance["processed_width"], provenance["processed_height"]), (96, 72))
        self.assertEqual(provenance["format"], "JPEG")
        self.assertTrue(provenance["is_lossy_reencoded"])
        self.assertIsNone(provenance["jpeg_quality"])
        self.run_job("color-spectrum", 1, limit=0, sourceTier="original")
        upgraded = self.request(path, detail=1)["toolDetails"][0]["input_provenance"]
        self.assertEqual(upgraded["source_tier"], "original")

    def test_register_scan_switch_and_scope(self):
        second = self.add_second()
        result = self.request("/api/libraries")
        self.assertEqual(result["activeId"], second)
        self.assertEqual([(row["name"], row["activeImageCount"]) for row in result["libraries"]],
                         [("first", 1), ("第二图库", 1)])
        self.assertTrue(result["libraries"][1]["lastScanAt"])
        self.assertEqual(self.gallery(), {self.sha_b})
        self.assertEqual(self.gallery(1), {self.sha_a})
        self.request(f"/api/items/{self.sha_a}", status=404, rating="all", sourceId=second)
        self.request(f"/thumb/{self.sha_a}.jpg", status=400, sourceId=second)
        self.request("/api/libraries/active", {"sourceId": 1})
        self.assertEqual(self.gallery(), {self.sha_a})
        self.assertEqual(self.gallery(second), {self.sha_b})
        self.assertEqual(self.request("/api/jobs/history")["entries"], [])
        self.assertTrue(self.request("/api/jobs/history", sourceId=second)["entries"])
        manager = self.app.for_library(second).tasks
        command = manager._command("classify", {"limit": 1})
        self.assertEqual(command[command.index("-ReviewSourceRoot") + 1], str(self.second))
        self.assertEqual(command[command.index("-ReviewSourceIdentity") + 1], str(self.second))
        self.assertEqual(local_path(r"E:\Documents\iPad-Photos"), Path("/mnt/e/Documents/iPad-Photos"))
        self.assertEqual(windows_path(Path("/mnt/e/Documents/iPad-Photos"), "Ubuntu"), r"E:\Documents\iPad-Photos")

    def test_trash_move_rescan_restore_and_empty(self):
        second = self.add_second(activate=False)
        duplicate = self.photos / "copy.png"
        shutil.copy2(self.file_a, duplicate)
        self.scan(self.photos, "first")
        self.assertEqual(self.request("/api/trash/move", {"sha256": self.sha_a})["updated"], 2)
        self.assertFalse(duplicate.exists())
        self.assertFalse(self.file_a.exists())
        self.assertTrue(self.file_b.exists())
        self.assertEqual(self.gallery(), set())
        self.scan(self.photos, "first")
        with closing(self.app.store.connect_readonly()) as db:
            self.assertEqual([row[0] for row in db.execute(
                "SELECT state FROM assets WHERE sha256=?", (self.sha_a,))], ["trashed", "trashed"])
            trashed_paths = [Path(row[0]) for row in db.execute("SELECT trash_path FROM trash_items")]
        self.assertTrue(all(path.is_file() and path.is_relative_to(self.trash) for path in trashed_paths))
        listing = self.request("/api/trash")
        self.assertGreater(listing["totalBytes"], 0)
        ids = [item["id"] for item in listing["items"]]
        self.assertEqual(self.request("/api/trash", sourceId=second)["items"], [])
        self.request("/api/trash/restore", {"ids": ids}, sourceId=second, status=400)
        self.file_a.write_bytes(b"new file")
        self.request("/api/trash/restore", {"ids": ids}, status=400)
        self.assertEqual(self.file_a.read_bytes(), b"new file")
        self.file_a.unlink()
        self.assertEqual(self.request("/api/trash/restore", {"ids": ids})["updated"], 2)
        self.assertEqual(catalog.hash_file(self.file_a), self.sha_a)
        self.assertEqual(catalog.hash_file(duplicate), self.sha_a)
        self.assertEqual(self.gallery(), {self.sha_a})
        self.request("/api/trash/move", {"sha256s": [self.sha_a]})
        self.request("/api/trash/empty", {"all": True}, status=400)
        self.assertEqual(self.request("/api/trash/empty", {"all": True, "confirm": True})["updated"], 2)
        self.assertEqual(self.request("/api/trash")["items"], [])
        self.assertEqual(list(self.trash.rglob("*.png")), [])
        self.assertTrue(self.file_b.exists())

    def test_trash_cross_device_fallback_copies_and_restores_real_bytes(self):
        path = self.root / "new-trash"
        self.assertEqual(self.request("/api/settings/trash", {"path": str(path)})["path"], str(path))
        self.request("/api/settings/trash", {"path": str(self.photos)}, status=400)
        with patch("project_trash._rename_noreplace", side_effect=OSError(errno.EXDEV, "Cross-device link")):
            self.assertEqual(self.request("/api/trash/move", {"sha256": self.sha_a})["updated"], 1)
            self.assertFalse(self.file_a.exists())
            self.assertEqual([catalog.hash_file(file) for file in path.rglob("*.png")], [self.sha_a])
            row = self.request("/api/trash")["items"][0]
            self.assertEqual(self.request("/api/trash/restore", {"ids": [row["id"]]})["updated"], 1)
        self.assertEqual(catalog.hash_file(self.file_a), self.sha_a)
        self.assertFalse(list(path.rglob(".image-library-transfer-*")))

    def test_ocr_failure_rolls_back_catalog_purge(self):
        with closing(sqlite3.connect(self.index_path)) as index, index:
            index.executescript(ocr_semantic_index._INDEX_SCHEMA)
            ocr_semantic_index._write_asset(index, 1, self.sha_a, 1, "fixture", [
                {"lineStart": 0, "lineEnd": 0, "bbox": None, "text": "test words"},
            ], [[1.0]])
            index.execute("""
                CREATE TRIGGER reject_ocr_delete BEFORE DELETE ON ocr_chunks
                BEGIN SELECT RAISE(ABORT, 'fixture'); END
            """)
        self.request("/api/assets/purge-db", {"sha256": self.sha_a, "confirm": True}, status=500)
        self.assertEqual(self.gallery(), {self.sha_a})
        self.assertEqual(catalog.hash_file(self.file_a), self.sha_a)
        with closing(sqlite3.connect(self.index_path)) as index:
            self.assertEqual(index.execute("SELECT count(*) FROM ocr_lexical").fetchone()[0], 1)
            self.assertEqual(index.execute("SELECT count(*) FROM ocr_chunks").fetchone()[0], 1)

    def test_purge_all_evidence_and_caches_keeps_original(self):
        self.run_job("color-spectrum", 1, limit=1)
        self.add_second(activate=False)
        write_statements = {
            "asset_metadata": "INSERT INTO asset_metadata(source_id,sha256,status,extractor_version,extracted_at) VALUES (?,?,'ok',1,'now')",
            "specialized_analysis": """INSERT INTO specialized_analysis(source_id,sha256,analysis_kind,model_id,
                model_revision,preprocessing_version,provider,status,analyzed_at,result_json)
                VALUES (?,?,'text_safety_ocr','fixture','1',1,'fixture','succeeded','now',
                '{"ocrSidecar":{"relativePath":"flower.png.ocr.json"}}')""",
            "asset_embeddings": "INSERT INTO asset_embeddings VALUES (?,?,'fixture',1,X'003c','now')",
            "perceptual_hashes": "INSERT INTO perceptual_hashes VALUES (?,?,'fixture',64,'0','now')",
            "asset_colors": "INSERT INTO asset_colors VALUES (?,?,'red','[]','now')",
            "face_detections": """INSERT INTO face_detections(source_id,sha256,face_index,bbox_json,
                 det_score,embedding,updated_at) VALUES (?,?,0,'[]',0,X'0000','now')""",
            "manual_privacy_state": "INSERT INTO manual_privacy_state(source_id,sha256,tag,basis,updated_at) VALUES (?,?,'normal','manual','now')",
            "organization_state": "INSERT INTO organization_state(source_id,sha256,status,updated_at) VALUES (?,?,'pending','now')",
            "review_state": "INSERT INTO review_state(source_id,sha256,status,updated_at) VALUES (?,?,'approved','now')",
            "asset_ocr_text": "INSERT INTO asset_ocr_text VALUES (?,?,'phrase',6,'fixture','now')",
            "memory_notes": """INSERT INTO memory_notes(source_id,sha256,note,created_at,updated_at)
                 VALUES (?,?,'note','now','now')""",
        }
        with closing(self.app.store.connect()) as db, db:
            face_scanner.ensure_face_tables(db)
            for insert in write_statements.values():
                db.execute(insert, (1, self.sha_a))
                db.execute(insert, (2, self.sha_b))
            # Identical content can have independent evidence in another library.
            db.execute(write_statements["asset_embeddings"], (2, self.sha_a))
            db.execute("INSERT INTO live_photo_pairs VALUES (1, ?, ?, 'now')", (self.sha_b, self.sha_a))
        with closing(sqlite3.connect(self.index_path)) as index, index:
            index.executescript(ocr_semantic_index._INDEX_SCHEMA)
            for source_id, sha in ((1, self.sha_a), (2, self.sha_b), (2, self.sha_a)):
                ocr_semantic_index._write_asset(index, source_id, sha, 1, "fixture", [
                    {"lineStart": 0, "lineEnd": 0, "bbox": None, "text": "test words"},
                ], [[1.0]])
        sidecar = Path(str(self.photos) + ".ocr") / "flower.png.ocr.json"
        cache_paths = [self.preview / "thumbs" / f"{self.sha_a}.jpg",
                       self.hq / self.sha_a[:2] / f"{self.sha_a}.jpg", sidecar]
        for path in cache_paths:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps({"sha256": self.sha_a}), encoding="utf-8")
        self.request("/api/assets/purge-db", {"sha256": self.sha_a}, status=400)
        result = self.request("/api/assets/purge-db", {
            "sha256": self.sha_a, "confirm": True, "cleanCache": True,
        })
        self.assertEqual(result["removedCacheFiles"], 3)
        self.assertEqual(result["cacheErrors"], [])
        self.assertEqual(catalog.hash_file(self.file_a), self.sha_a)
        self.assertTrue(all(not path.exists() for path in cache_paths))
        with closing(self.app.store.connect_readonly()) as db:
            for table in {*write_statements, "assets", "asset_color_spectrum", "ai_input_provenance"}:
                with self.subTest(table=table):
                    self.assertEqual(db.execute(f"SELECT count(*) FROM {table} WHERE source_id=1").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT count(*) FROM live_photo_pairs").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT count(*) FROM asset_embeddings WHERE source_id=2").fetchone()[0], 2)
        with closing(sqlite3.connect(self.index_path)) as index:
            for table in ("ocr_chunks", "ocr_indexed_assets", "ocr_lexical"):
                self.assertEqual(index.execute(f"SELECT count(*) FROM {table}").fetchone()[0], 2)

    def test_purge_with_move_can_restore_file_as_new_asset(self):
        self.request("/api/assets/purge-db", {"sha256s": [self.sha_a], "confirm": True, "moveOriginal": True})
        self.assertFalse(self.file_a.exists())
        self.assertEqual(self.gallery(), set())
        entry = self.request("/api/trash")["items"][0]
        self.assertEqual(self.request("/api/trash/restore", {"ids": [entry["id"]]})["updated"], 1)
        self.assertEqual(catalog.hash_file(self.file_a), self.sha_a)
        self.assertEqual(self.gallery(), {self.sha_a})


if __name__ == "__main__":
    unittest.main()
