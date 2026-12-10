"""Apple metadata imports and analysis reuse exercised only in temporary libraries."""

from contextlib import closing, redirect_stdout
from io import StringIO
import json
from pathlib import Path
import shutil
import sqlite3
import sys
import tempfile
from types import SimpleNamespace
import unittest

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "wsl"))

import apple_metadata_importer as apple
from ai_tool_registry import TOOLS
import catalog
import color_spectrum
import input_provenance
import metadata_scanner
from review_server import PreflightChecker, ReviewStore, TaskManager


class AppleMetadataImporterTests(unittest.TestCase):
    def setUp(self):
        temporary = self.enterContext(tempfile.TemporaryDirectory(prefix="apple-import-test-"))
        self.base = Path(temporary)
        self.root = self.base / "Photos"
        self.root.mkdir()
        self.database = self.base / "catalog.sqlite3"

    def image(self, relative, color="red"):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (32, 18), color).save(path)
        return path

    def scan(self, root=None, identity="first"):
        catalog.command_scan(SimpleNamespace(database=str(self.database), source=str(root or self.root),
                                             source_identity=identity, limit=0))

    def connect(self):
        db = sqlite3.connect(self.database)
        db.row_factory = sqlite3.Row
        return closing(db)

    def manifest(self, path, payload):
        path = self.base / path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        return path

    @staticmethod
    def mac(path, **values):
        return {
            "uuid": "exported-mac-uuid", "filename": "apple-internal-name.png",
            "original_filename": path.name, "original_filesize": path.stat().st_size,
            "date": "2024-02-16T09:10:11.123456+09:00",
            "imported_by_name": "('カメラ', 'com.apple.camera')",
            "favorite": True, "hidden": False, "screenshot": False,
            "albums": ["旅行"], "persons": ["人物甲"], "place": "东京",
            "location": [35.6, 139.7], **values,
        }

    @staticmethod
    def phone(path, **values):
        return {
            "uuid": "original-phone-uuid", "existing_export_uuid": "exported-mac-uuid",
            "original_filename": path.name, "original_filesize": path.stat().st_size,
            "taken_utc": "2024-02-16T00:10:11.123456+00:00",
            "added_utc": "2024-02-17T00:00:00+00:00",
            "timezone_name": "Asia/Shanghai", "timezone_offset": 28800,
            "imported_by_bundle": "com.tencent.xin", "albums": ["手机收藏"],
            "location": [31.2, 121.6], "hidden": True, **values,
        }

    def apply(self, manifests, **options):
        with redirect_stdout(StringIO()):
            return apple.run(self.database, "first", manifests, apply=True, **options)

    def test_mac_ipad_iphone_parsing(self):
        sample = self.image("fixture.png")
        mac = apple._normalize(self.mac(sample))
        ipad = apple._normalize({
            **self.mac(sample), "photo_subtype": 10,
            "saved_relative_path": r"100APPLE\IMG_0001.PNG", "sha256": catalog.hash_file(sample),
            "imported_by_name": "SpringBoard", "location": {"latitude": 31.22, "longitude": 121.48},
        })
        phone = apple._normalize(self.phone(sample))
        self.assertEqual([mac.kind, ipad.kind, phone.kind], ["Mac", "iPad", "iPhone"])
        self.assertEqual(mac.values["source_app"], "相机")
        self.assertEqual(mac.values["source_app_bundle"], "com.apple.camera")
        self.assertEqual(ipad.path, ("100APPLE", "IMG_0001.PNG"))
        self.assertEqual(ipad.values["source_app_bundle"], "com.apple.springboard")
        self.assertIs(ipad.values["apple_screenshot"], True)
        self.assertEqual(ipad.values["gps_lon"], 121.48)
        self.assertEqual(phone.values["taken_at"], "2024-02-16T08:10:11.123456+08:00")
        self.assertEqual(phone.values["added_date"], "2024-02-17T00:00:00+00:00")
        self.assertEqual(phone.values["source_app"], "微信")
        for name, bundle in (("QQ", "com.tencent.mqq"), ("X", "com.atebits.tweetie2"),
                             ("AirDrop", "com.apple.sharingd")):
            self.assertEqual(apple._app({"imported_by_name": name}, None), (name, bundle))

    def test_auto_discovery_distinguishes_manifests_and_merges_without_losing_fields(self):
        path = self.image("IMG_0001.png")
        digest = catalog.hash_file(path)
        self.scan()
        mac = self.manifest("Photos-apple-metadata/apple_photos_metadata.json", [self.mac(path)])
        phone = self.manifest("iPhone-Photos-apple-metadata/iphone_matched_metadata.json",
                              {"summary": {}, "records": [self.phone(path)]})
        self.manifest("Photos-apple-metadata/report.json", {"matched": 1})
        before = {item: (item.read_bytes(), item.stat().st_mtime_ns) for item in (path, mac, phone)}
        with self.connect() as db, db:
            db.execute("INSERT INTO organization_state VALUES (1,?,'artwork','done','manual',NULL,'now')",
                       (digest,))
            db.execute("""INSERT INTO manual_privacy_state VALUES (1,?,'private_self','manual','now')""",
                       (digest,))

        report = apple.run(self.database, "first", [], immutable=True)
        self.assertEqual((report["manifests"], report["matched"], report["backfillImageTakenAt"]), (2, 1, 1))
        with self.connect() as db:
            self.assertNotIn("apple_asset_metadata", apple._tables(db))
            self.assertEqual(db.execute("SELECT count(*) FROM asset_metadata").fetchone()[0], 0)
        self.assertEqual(self.apply([])["updated"], 1)
        self.assertEqual(self.apply([mac, phone])["updated"], 0)
        store = ReviewStore(str(self.database), "first", str(ROOT / "config/taxonomy.json"))
        meta = store.get_gallery_item(digest, v2_detail=True)["metadata"]
        self.assertEqual(meta["taken_at"], "2024-02-16T09:10:11.123456+09:00")
        self.assertEqual(meta["added_date"], "2024-02-17T00:00:00+00:00")
        self.assertEqual(meta["apple_timezone_name"], "Asia/Shanghai")
        self.assertEqual(meta["source_app"], "相机")
        self.assertEqual(meta["apple_hidden"], 0)
        self.assertEqual(meta["apple_favorite"], 1)
        self.assertEqual(meta["apple_place"], "东京")
        self.assertEqual(meta["gps_lon"], 139.7)
        self.assertEqual(json.loads(meta["apple_albums_json"]), ["旅行", "手机收藏"])
        self.assertEqual(json.loads(meta["apple_persons_json"]), ["人物甲"])
        with self.connect() as db, db:
            self.assertEqual(db.execute("SELECT category FROM organization_state").fetchone()[0], "artwork")
            self.assertEqual(db.execute("SELECT tag FROM manual_privacy_state").fetchone()[0], "private_self")
            metadata_scanner.save_metadata(db, 1, digest, "ok", {}, None)
            self.assertEqual(db.execute("SELECT taken_at FROM asset_metadata").fetchone()[0], meta["taken_at"])
            metadata_scanner.save_metadata(db, 1, digest, "ok", {"taken_at": "2024-02-16T09:10:10"}, None)
            self.assertEqual(db.execute("SELECT taken_at FROM asset_metadata").fetchone()[0], "2024-02-16T09:10:10")
        self.assertEqual(self.apply([mac, phone])["backfillTakenAt"], 0)
        for item, original in before.items():
            self.assertEqual((item.read_bytes(), item.stat().st_mtime_ns), original)

    def test_merged_subfolder_suffix_crc_and_flattened_filename_match(self):
        nested = self.image("iPad/100APPLE/IMG_0001.PNG")
        flat = self.image("IMG_0002.PNG", "blue")
        self.scan()
        manifest = self.manifest("Photos/iPad/iPad-apple-metadata/ipad.json", [
            self.mac(nested, uuid="first", photo_subtype=10, saved_relative_path="100APPLE/IMG_0001.PNG"),
            self.mac(flat, uuid="second", photo_subtype=10, saved_relative_path="100APPLE/IMG_0002.PNG"),
        ])
        self.assertIn(manifest, apple.discover_manifests(self.root))
        report = self.apply([])
        self.assertEqual(report["byMatch"], {"suffix": 1, "name_size": 1})
        with self.connect() as db:
            hints = dict(db.execute("SELECT sha256, apple_device_hint FROM apple_asset_metadata"))
        self.assertEqual(hints[catalog.hash_file(nested)], "iPad")

    def test_hash_has_precedence_and_never_falls_back_after_mismatch(self):
        actual = self.image("renamed.png")
        unrelated = self.image("original.png", "blue")
        self.scan()
        apple_path = self.manifest("ipad.json", [
            self.mac(unrelated, uuid="good", sha256=catalog.hash_file(actual), saved_relative_path="original.png"),
            self.mac(unrelated, uuid="conflict", sha256="b" * 64, saved_relative_path="original.png"),
        ])
        report = self.apply([apple_path])
        self.assertEqual(report["byMatch"], {"sha256": 1, "unmatched": 1})
        with self.connect() as db:
            self.assertEqual(db.execute("SELECT sha256 FROM apple_asset_metadata").fetchone()[0],
                             catalog.hash_file(actual))

    def test_equal_name_and_size_collisions_require_independent_time(self):
        files = [self.image("A/IMG_0001.png"), self.image("B/IMG_0001.png", "purple")]
        size = max(path.stat().st_size for path in files)
        for path in files:
            path.write_bytes(path.read_bytes().ljust(size, b"\0"))
        self.assertNotEqual(catalog.hash_file(files[0]), catalog.hash_file(files[1]))
        self.scan()
        manifest = self.manifest("mac.json", [self.mac(files[0])])
        report = self.apply([manifest])
        self.assertEqual(report["byMatch"], {"ambiguous": 1})
        with self.connect() as db, db:
            metadata_scanner.save_metadata(db, 1, catalog.hash_file(files[1]), "ok",
                                             {"taken_at": "2024-02-16T09:10:11+09:00"}, None)
        self.assertEqual(self.apply([manifest])["matched"], 1)
        with self.connect() as db:
            self.assertEqual(db.execute("SELECT sha256 FROM apple_asset_metadata").fetchone()[0],
                             catalog.hash_file(files[1]))

    def test_reverse_name_size_collision_and_unverified_phone_link(self):
        path = self.image("IMG_0001.png")
        self.scan()
        manifest = self.manifest("mac.json", [self.mac(path), self.mac(path, uuid="other",
                                 date="2022-01-01T12:00:00+00:00")])
        self.assertEqual(self.apply([manifest])["byMatch"], {"ambiguous": 2})
        mac = self.manifest("mac-one.json", [self.mac(path)])
        phone = self.manifest("phone.json", {"records": [self.phone(path, taken_utc="2019-09-01T01:01:01Z")]})
        report = self.apply([mac, phone])
        self.assertEqual(report["byMatch"], {"name_size": 1, "ambiguous": 1})
        with self.connect() as db:
            self.assertIsNone(db.execute("SELECT added_date FROM apple_asset_metadata").fetchone()[0])

    def test_oppo_archive_and_additional_formats_with_device_scope(self):
        from datetime import timedelta

        record = {
            "relative_file": "DCIM/Screenshots/demo.png", "size_bytes": 123,
            "phone_media_store": {
                "id": 80, "album": "Screenshots", "owner_package_name": "com.oplus.screenshot",
                "taken_utc": "2024-10-05T03:00:00+00:00", "added_utc": "2024-10-05T03:00:01+00:00",
            },
            "embedded_metadata": {"datetime_original": "2024:10:05 12:00:00", "offset_time_original": "+09:00"},
        }
        exported = apple._normalize(record)
        self.assertEqual(exported.kind, "OPPO")
        self.assertEqual(exported.captured.utcoffset(), timedelta(hours=9))
        self.assertEqual(exported.values["source_app"], "截屏")
        self.assertEqual(exported.values["apple_albums_json"], ["Screenshots"])
        targets = apple.Targets()
        sha = "a" * 64
        key = (sha, "OPPO/DCIM/Screenshots/demo.png")
        other_key = ("b" * 64, "iPad/demo.png")
        for candidate, path in [(key, ("OPPO", "DCIM", "Screenshots", "demo.png")),
                                (other_key, ("iPad", "demo.png"))]:
            targets.relative[candidate] = path
            targets.sizes[candidate] = 123
            targets.names[("demo.png", 123)].append(candidate)
            targets.hashes[candidate[0]].append(candidate)
            targets.paths[tuple(part.casefold() for part in path)].append(candidate)
        result, stats = apple.match_exports(targets, [[exported]])
        self.assertEqual(set(result), {sha})
        self.assertEqual(stats["suffix"], 1)
        exported = apple._normalize({**record, "relative_file": "demo.png", "sample_sha256": "b" * 64})
        self.assertEqual(apple.match_exports(targets, [[exported]])[0], {})
        exported = apple._normalize({**record, "relative_file": "demo.png"})
        self.assertEqual(set(apple.match_exports(targets, [[exported]])[0]), {sha})

    def test_reuse_identical_content_without_source_owned_metadata(self):
        original = self.image("a.png")
        sha = catalog.hash_file(original)
        self.scan()
        combined = self.base / "Combined"
        (combined / "Mac").mkdir(parents=True)
        shutil.copy2(original, combined / "Mac" / "renamed.png")
        self.scan(combined, "combined")
        with self.connect() as db, db:
            db.execute(color_spectrum.SCHEMA)
            db.execute(input_provenance.SCHEMA)
            color_spectrum.save(db, 1, sha, color_spectrum.analyze_image(Image.new("RGB", (16, 12), "red")))
            input_provenance.save_provenance(db, 1, sha, "color-spectrum",
                                             {"input_provenance": {"source_tier": "original"}})
            db.execute("INSERT INTO asset_embeddings VALUES (1,?,'model',2,X'00000001','now')", (sha,))
            db.execute("INSERT INTO asset_colors VALUES (1,?,'red','[]','now')", (sha,))
            db.execute("INSERT INTO asset_colors VALUES (2,?,'green','[]','now')", (sha,))
            db.execute("INSERT INTO organization_state VALUES (1,?,'artwork','done','manual',NULL,'now')", (sha,))
            for kind in ("wd_tagger", "text_safety_ocr"):
                db.execute("""
                    INSERT INTO specialized_analysis
                        (source_id,sha256,model_id,model_revision,preprocessing_version,provider,status,analyzed_at,analysis_kind,result_json)
                    VALUES (1,?,?,'rev',1,'fixture','succeeded','now',?,'{}')
                """, (sha, kind, kind))

        self.assertEqual(apple.run(self.database, "combined", [], reuse=True)["matched"], 1)
        with redirect_stdout(StringIO()):
            self.assertEqual(apple.run(self.database, "combined", [], reuse=True, apply=True)["copied"]["asset_embeddings"], 1)
        self.assertEqual(apple.run(self.database, "combined", [], reuse=True)["matched"], 0)
        with self.connect() as db:
            self.assertEqual(db.execute("SELECT vector_f16 FROM asset_embeddings WHERE source_id=2").fetchone()[0],
                             b"\0\0\0\1")
            self.assertEqual(db.execute("SELECT analysis_kind FROM specialized_analysis WHERE source_id=2").fetchone()[0],
                             "wd_tagger")
            self.assertEqual(db.execute("SELECT dominant_hex FROM asset_color_spectrum WHERE source_id=2").fetchone()[0],
                             "#ff0000")
            self.assertEqual(input_provenance.get_provenance(db, 2, sha, "color-spectrum")["source_tier"],
                             "original")
            self.assertEqual(db.execute("SELECT primary_color FROM asset_colors WHERE source_id=2").fetchone()[0],
                             "green")
            self.assertIsNone(db.execute("SELECT category FROM organization_state WHERE source_id=2").fetchone())

    def test_scoped_reuse_filters_sharing_and_copies_provenance_once(self):
        from unittest.mock import patch
        from contextlib import closing
        from library_scope import worker_connection
        import os

        files = [self.image(f"item-{index}.png", color=color)
                 for index, color in enumerate(("red", "blue", "yellow"))]
        own, shared, outside = [catalog.hash_file(path) for path in files]
        self.scan()
        target = self.base / "Main"
        for folder, path in zip(("iPad", "iPad", "OPPO"), files, strict=True):
            directory = target / folder
            directory.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, directory / path.name)
        shutil.copy2(files[1], target / "OPPO" / "shared.png")
        self.scan(target, "target")
        with self.connect() as db, db:
            db.execute(color_spectrum.SCHEMA)
            db.execute(input_provenance.SCHEMA)
            for sha in (own, shared, outside):
                db.execute("INSERT INTO asset_embeddings VALUES (1,?,'model',2,X'00000001','now')", (sha,))
                color_spectrum.save(db, 1, sha, color_spectrum.analyze_image(Image.new("RGB", (8, 8), "red")))
                input_provenance.save_provenance(db, 1, sha, "color-spectrum",
                                                 {"input_provenance": {"source_tier": "original"}})
            db.execute("INSERT INTO asset_colors VALUES (1,?,'red','[]','now')", (own,))
            db.execute("INSERT INTO asset_colors VALUES (2,?,'green','[]','original-date')", (own,))
            before = db.execute("SELECT * FROM assets ORDER BY id").fetchall()
        environment = {"IMAGE_LIBRARY_REVIEW_SUB_SCOPE": "iPad", "IMAGE_LIBRARY_REVIEW_SOURCE_ID": "2",
                       "IMAGE_LIBRARY_REVIEW_IDENTITY": "target",
                       "IMAGE_LIBRARY_REVIEW_CATALOG": str(self.database)}
        with patch.dict(os.environ, environment), redirect_stdout(StringIO()):
            planned = apple.run(self.database, "target", [], reuse=True)
            with closing(worker_connection(self.database, readonly=True)) as db:
                selected = apple.reuse_candidates(db, 2, limit=1)
            self.assertEqual(selected, [own])
            self.assertEqual((planned["matched"], planned["existingCompatibleCount"], planned["scopeSkippedCount"]),
                             (1, 1, 1))
            first = apple.run(self.database, "target", [], reuse=True, limit=1, apply=True)["copied"]
            self.assertEqual({key: count for key, count in first.items() if count},
                             {"asset_embeddings": 1, "asset_color_spectrum": 1, "ai_input_provenance": 1})
            with closing(worker_connection(self.database)) as db, db:
                db.execute("BEGIN IMMEDIATE")
                self.assertFalse(any(apple.reuse_analysis(db, 2, selected).values()))
            self.assertFalse(any(apple.run(self.database, "target", [], reuse=True, limit=1, apply=True)["copied"].values()))
        with self.connect() as db:
            self.assertEqual(db.execute("SELECT * FROM assets ORDER BY id").fetchall(), before)
            self.assertEqual([row[0] for row in db.execute("SELECT sha256 FROM asset_embeddings WHERE source_id=2")], [own])
            self.assertEqual(tuple(db.execute("SELECT primary_color,indexed_at FROM asset_colors WHERE source_id=2").fetchone()),
                             ("green", "original-date"))

    def test_registered_cli_and_readonly_preflight(self):
        photo = self.image("IMG_0001.png")
        self.scan()
        manifest = self.manifest("mac.json", [self.mac(photo)])
        manager = TaskManager({"database": str(self.database), "sourceIdentity": "first",
                               "windowsEntry": "unused.ps1", "runtimeRoot": str(self.base / "runtime")})
        parameters = {"manifestPaths": str(manifest), "limit": "0"}
        specs = {spec["name"]: spec for spec in manager.task_catalog()}
        self.assertIn(apple.REUSE, TOOLS)
        self.assertTrue(specs[apple.IMPORT]["filters"]["manifests"])
        self.assertFalse(specs[apple.IMPORT]["filters"]["classification"])
        check = PreflightChecker(manager).check(apple.IMPORT, parameters, include_plan=True)
        self.assertEqual(check["plannedCount"], 1)
        with self.connect() as db:
            self.assertNotIn("apple_asset_metadata", apple._tables(db))
        command = manager._command(apple.IMPORT, parameters)
        self.assertEqual(command[command.index("--manifest") + 1], str(manifest))
        self.assertIn("--apply", command)


if __name__ == "__main__":
    unittest.main()
