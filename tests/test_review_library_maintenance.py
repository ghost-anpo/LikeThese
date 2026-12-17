"""Exercise the v2 library, maintenance and tool APIs against disposable data."""

from contextlib import closing, redirect_stdout
import errno
import os
from io import BytesIO, StringIO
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
        self.root = Path(sandbox.name).resolve()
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

    def test_automatic_analysis_stays_with_added_folder_and_respects_pause(self):
        source = self.add_second(activate=False, scan=False)
        view = self.app.for_library(source)
        organizer = self.app.organizer
        with patch.object(organizer, "_schedule"):
            self.run_job("scan", source, limit=0, organize=True)
            self.assertTrue(self.request("/api/organize", sourceId=source, watch=1)["watch"])
            self.assertFalse(self.request("/api/organize", sourceId=1, watch=1)["watch"])
            self.assertNotIn(("faces", "face-scan"), organizer.plans[view.tasks].work)
            self.request("/api/libraries/active", {"sourceId": 1}, sourceId=1)
            self.request("/api/organize", {"key": "enabled", "enabled": False})
            with (patch("auto_organize.plugins.active", return_value=["wd-tagger"]),
                  patch("auto_organize.plugins.installed", return_value=True),
                  patch("auto_organize.plugins.all_plugins", return_value={"wd-tagger": {"tasks": {"ids": ["wd-tagger"]}}}),
                  patch("auto_organize.cpu_busy", return_value=False),
                  patch.object(view.preflight, "_probe_gpu", return_value={}),
                  patch.object(view.preflight, "check", return_value={"supported": True, "blocking": False, "pendingCount": 1}),
                  patch.object(view.tasks, "start") as start,
                  patch.object(self.app.tasks, "cancel") as cancel):
                organizer._step()
                start.assert_not_called()
                self.request("/api/organize", {"key": "enabled", "enabled": True})
                organizer._step()
                start.assert_called_once()
                self.assertEqual(start.call_args.args[0], "wd-tagger")
                self.assertIs(organizer.running[0], view.tasks)
                with patch.object(view.tasks, "cancel") as stop:
                    manual = self.app.tasks.start("scan", {"limit": 0})
                    self.assertEqual(manual["status"], "queued")
                    self.assertEqual(manual["target"]["sourceId"], 1)
                    stop.assert_called_once()
                    self.app.tasks.remove_queued(manual["id"])
                    organizer._step()
                    self.assertIs(organizer.running[0], view.tasks)
                    stop.reset_mock()
                    self.request("/api/organize", {"key": "rating", "enabled": False})
                    stop.assert_called_once()
                cancel.assert_not_called()

    def test_folder_move_scoped_preview_conflict_and_restore(self):
        child = self.photos / "phone"
        child.mkdir()
        duplicate = child / "same.png"
        shutil.copy2(self.file_a, duplicate)
        self.scan(self.photos, "first")
        target = self.root / "exports" / "outside"
        body = {"target": str(target), "rating": "all", "sha256s": [self.sha_a]}
        before = self.request("/api/libraries")["libraries"]
        def move(step, status=200):
            return self.request("/api/folder-move/" + step, body, status=status, subScope="phone")
        plan = move("preview")
        self.assertEqual(plan["ready"], 1)
        self.assertFalse(target.exists())
        body.update(planId=plan["planId"], confirm=True)
        target.mkdir(parents=True)
        output = target / duplicate.name
        output.write_bytes(b"unrelated")
        move("execute", 400)
        self.assertEqual(output.read_bytes(), b"unrelated")
        self.assertTrue(duplicate.exists())
        output.unlink()
        result = move("execute")
        self.assertFalse(duplicate.exists())
        self.assertTrue(self.file_a.exists())
        self.assertEqual(catalog.hash_file(output), self.sha_a)
        self.assertEqual(len(self.request("/api/libraries")["libraries"]), len(before))
        self.request("/api/trash/restore", {"ids": result["trashIds"]}, subScope="phone")
        self.assertEqual(catalog.hash_file(duplicate), self.sha_a)
        self.assertEqual(catalog.hash_file(output), self.sha_a)

    def test_single_file_trash_undo_and_duplicate_confirmation(self):
        moved = self.request("/api/trash/move-single", {"sha256": self.sha_a})
        self.assertFalse(self.file_a.exists())
        self.assertEqual(len(moved["trashIds"]), 1)
        self.request("/api/trash/restore", {"ids": moved["trashIds"]})
        self.assertEqual(catalog.hash_file(self.file_a), self.sha_a)
        duplicate = self.photos / "copy.png"
        shutil.copy2(self.file_a, duplicate)
        self.scan(self.photos, "first")
        self.assertEqual(self.request("/api/trash/move-single", {"sha256": self.sha_a}), {"confirmFiles": 2})
        self.assertTrue(duplicate.exists() and self.file_a.exists())
        moved = self.request("/api/trash/move-single", {"sha256": self.sha_a, "confirmFiles": 2})
        self.assertEqual(len(moved["trashIds"]), 2)
        self.request("/api/trash/restore", {"ids": moved["trashIds"]})
        self.assertTrue(duplicate.exists() and self.file_a.exists())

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
        snapshot = self.request("/api/trash")["emptySnapshot"]
        self.request("/api/trash/empty", {"emptySnapshot": snapshot}, status=400)
        self.assertEqual(self.request("/api/trash/empty", {"emptySnapshot": snapshot, "confirm": True})["updated"], 2)
        self.assertEqual(self.request("/api/trash")["items"], [])
        self.assertEqual(list(self.trash.rglob("*.png")), [])
        self.assertTrue(self.file_b.exists())

    def test_empty_trash_cannot_expand_after_confirmation_opens(self):
        other = self.photos / "other.png"
        shutil.copy2(self.file_b, other)
        self.scan(self.photos, "first")
        first = self.request("/api/trash/move", {"sha256": self.sha_a})
        snapshot = self.request("/api/trash")["emptySnapshot"]
        second = self.request("/api/trash/move", {"sha256": self.sha_b})
        self.request("/api/trash/empty", {"all": True, "confirm": True}, status=400)
        self.request("/api/trash/empty", {"emptySnapshot": snapshot, "confirm": True}, status=400)
        self.request("/api/trash/restore", {"ids": first["trashIds"]})
        # Same count, different content.
        self.request("/api/trash/empty", {"emptySnapshot": snapshot, "confirm": True}, status=400)
        self.request("/api/trash/restore", {"ids": second["trashIds"]})
        self.assertEqual(other.read_bytes(), self.file_b.read_bytes())
        self.assertEqual(catalog.hash_file(self.file_a), self.sha_a)

    def test_verify_content_catches_same_size_and_time(self):
        stamp = self.file_a.stat()
        self.file_a.write_bytes(b"x" * stamp.st_size)
        os.utime(self.file_a, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
        self.run_job("scan", 1, verifyContent=1)
        with closing(self.app.store.connect_readonly()) as db:
            self.assertEqual(db.execute("SELECT sha256 FROM assets WHERE source_id=1").fetchone()[0],
                             catalog.hash_file(self.file_a))

    def test_transparent_pixels_stay_private_in_thumbnail_and_download(self):
        from thumb_prewarm import render_thumbnail

        photo = self.photos / "transparent.png"
        Image.new("RGBA", (32, 32), (229, 10, 13, 0)).save(photo)
        sha = catalog.hash_file(photo)
        self.scan(self.photos, "first")
        thumbnail = self.root / "preview.jpg"
        render_thumbnail(photo, thumbnail, 32, 90)
        with Image.open(thumbnail) as image:
            self.assertEqual(image.getpixel((0, 0)), (255, 255, 255))
        data, _, _ = self.app.sanitized_image(sha, clipboard=True)
        with Image.open(BytesIO(data)) as image:
            self.assertEqual(image.getpixel((0, 0)), (0, 0, 0, 0))
        self.assertEqual(catalog.hash_file(photo), sha)
        self.app.store.save_privacy_decisions([sha], "nsfw")
        with self.assertRaises(FileNotFoundError):
            self.app.sanitized_image(sha, clipboard=True)
        photo.write_bytes(b"x" * photo.stat().st_size)
        with self.assertRaises(FileNotFoundError):
            self.app.store.source_path(sha)

    def test_cross_device_copy_preserves_new_version(self):
        import project_trash

        copy = shutil.copyfileobj
        def edit_after_copy(source, output):
            copy(source, output)
            self.file_a.write_bytes(b"new edit")

        with patch("project_trash._rename_noreplace", side_effect=OSError(errno.EXDEV, "cross device")), \
                patch("project_trash.shutil.copyfileobj", side_effect=edit_after_copy):
            with self.assertRaises(ValueError):
                project_trash._transfer(self.file_a, self.trash / "copy.png", self.sha_a, "test")
        self.assertEqual(self.file_a.read_bytes(), b"new edit")
        self.assertEqual(catalog.hash_file(self.trash / "copy.png"), self.sha_a)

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

    def test_detail_cleanup_preserves_original_and_other_caches(self):
        directory = self.app.full_resolution_root
        stale = directory / f"{self.sha_a}.jpg"
        recent = directory / f"{self.sha_b}.jpg"
        thumb = self.app.thumbnail_root / stale.name
        hq = self.hq / stale.name
        hq.parent.mkdir(exist_ok=True)
        for path in (stale, recent, thumb, hq):
            Image.new("RGB", (40, 30), "navy").save(path)
            if path != recent:
                os.utime(path, (1, 1))
        unrelated = directory / "keep.jpg"
        unrelated.write_bytes(b"keep")
        os.utime(unrelated, (1, 1))
        size = stale.stat().st_size
        self.assertEqual(self.request("/api/storage-usage")["detailCache"]["coldBytes"], size)
        self.assertEqual(self.request("/api/detail-cache")["coldBytes"], size)
        result = self.request("/api/detail-cache", {"action": "cold"})
        self.assertEqual(result["freedBytes"], size)
        self.assertFalse(stale.exists())
        self.assertTrue(all(path.is_file() for path in (recent, thumb, hq, unrelated)))
        self.assertEqual(catalog.hash_file(self.file_a), self.sha_a)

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
        sheet = self.preview / "overview" / "square-s" / "1-safe-0.jpg"
        sheet.parent.mkdir(parents=True, exist_ok=True)
        sheet.write_bytes(b"sheet")
        with closing(sqlite3.connect(self.app.overview_store.path)) as db, db:
            db.execute("INSERT OR REPLACE INTO tiles VALUES (?, 'square', 'm', ?)", (self.sha_a, b"tile"))
        self.request("/api/assets/purge-db", {"sha256": self.sha_a}, status=400)
        result = self.request("/api/assets/purge-db", {
            "sha256": self.sha_a, "confirm": True, "cleanCache": True,
        })
        self.assertEqual(result["removedCacheFiles"], 4)
        self.assertFalse(sheet.exists())
        self.assertFalse(self.app.overview_store.cached([self.sha_a], "square", "m"))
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
