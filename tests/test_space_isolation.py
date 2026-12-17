from __future__ import annotations

import hashlib
import json
import mimetypes
import sys
import tempfile
import unittest
from contextlib import closing, redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "wsl"))

import multimodel_insights
import review_server
import semantic_index


class SpaceIsolationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        self.root = root
        self.token = "space-isolation-test-token-012345"
        self.config = {
            "wslHome": "/home/test",
            "host": "127.0.0.1", "port": 0, "token": self.token,
            "legacyAssetsRoot": str(ROOT / "archive" / "review-ui-v1"),
            "v2AssetsRoot": str(ROOT / "review-ui-v2"), "previewRoot": str(root / "preview"),
            "database": str(root / "catalog.sqlite3"), "sourceIdentity": "test",
            "taxonomyPath": str(ROOT / "config" / "taxonomy.json"),
            "windowsEntry": str(ROOT / "image-library.ps1"), "runtimeRoot": str(root / "runtime"),
        }
        self.app = review_server.ReviewApplication(self.config)
        self.db = self.app.store.connect()
        self.addCleanup(self.db.close)
        self.db.execute("INSERT INTO sources VALUES (1, 'test', ?, 'now', NULL)", (str(root),))
        self.db.execute("INSERT INTO scan_runs(id, source_id, started_at, status) VALUES (1, 1, 'now', 'complete')")
        with patch.object(review_server, "ThreadingHTTPServer") as server, redirect_stdout(StringIO()):
            self.app.run(start_background_warmup=False)
        self.handler = server.call_args.args[1]
        self.addCleanup(self.app.album_cache.close)

    def asset(self, name, sensitivity="normal", city="横滨", *, sha=None):
        sha = sha or hashlib.sha256(name.encode()).hexdigest()
        self.db.execute(
            """INSERT INTO assets(source_id, relative_path, size_bytes, mtime_ns, sha256,
                   extension, media_kind, classifier_supported, state, first_seen_at, last_seen_at,
                   last_seen_run_id, classification_status, content_type, sensitivity, review_required)
               VALUES (1, ?, 1, 0, ?, '.jpg', 'image', 1, 'active', 'now', 'now', 1,
                       'classified', 'photo', ?, 1)""",
            (f"{name}.jpg", sha, sensitivity),
        )
        self.db.execute(
            """INSERT OR IGNORE INTO asset_metadata(source_id, sha256, status, extractor_version,
                   taken_at, country_name, admin1, city, location_label, gps_lat, gps_lon, extracted_at)
               VALUES (1, ?, 'ok', 1, '2026-01-01T12:00:00', '日本', '神奈川', ?, ?, 35.4, 139.6, 'now')""",
            (sha, city, f"日本 · 神奈川 · {city}"),
        )
        return sha

    def analysis(self, sha, kind, *, rating=None, score=None, date="2026-01-01", revision="1", status="succeeded"):
        model_id = {
            "nsfw_blue_eye_classifier": "pp1618/Blue-Eye",
            "wd_tagger": "SmilingWolf/wd-eva02-large-tagger-v3",
        }.get(kind, kind)
        self.db.execute(
            """INSERT INTO specialized_analysis(source_id, sha256, analysis_kind, model_id,
                   model_revision, preprocessing_version, provider, status, rating, analyzed_at, result_json)
               VALUES (1, ?, ?, ?, ?, 1, 'test', ?, ?, ?, ?)""",
            (sha, kind, model_id, revision, status, rating, date, json.dumps({"nsfwScore": score})),
        )

    def request(self, path, status=200, *, authorized=True):
        handler = self.handler.__new__(self.handler)
        handler.path = path
        handler.client_address = ("127.0.0.1", 0)
        handler.headers = {"Host": "127.0.0.1", "X-Review-Token": self.token if authorized else ""}
        handler._json = Mock()
        handler.do_GET()
        handler._json.assert_called_once()
        actual_status, payload = handler._json.call_args.args
        self.assertEqual(actual_status, status, payload)
        return payload

    def test_new_install_hides_unrated_and_respects_explicit_choice_on_restart(self):
        config = dict(self.config, database=str(self.root / "new.sqlite3"), privateOnCreate=True)
        Path(config["database"]).touch()
        with patch.object(multimodel_insights, "unrated_visible", True):
            app = review_server.ReviewApplication(config)
            self.addCleanup(app.album_cache.close)
            self.assertFalse(multimodel_insights.unrated_visible)
            app.set_unrated("visible")
            reopened = review_server.ReviewApplication(config)
            self.addCleanup(reopened.album_cache.close)
            self.assertTrue(multimodel_insights.unrated_visible)

    def test_inspection_rechecks_privacy_before_decoding_any_pixels(self):
        from io import BytesIO
        from PIL import Image

        safe, hidden, unknown = (self.asset(name) for name in ("safe", "hidden", "unknown"))
        self.analysis(hidden, "text_safety_ocr")
        self.db.execute("UPDATE specialized_analysis SET result_json=? WHERE sha256=?",
                        (json.dumps({"privacyTags": ["address"]}), hidden))
        self.db.commit()
        self.app.store.save_privacy_decisions([safe, hidden], "normal")
        path = self.root / "safe.jpg"
        exif = Image.Exif()
        exif[270] = "private note"
        Image.new("RGB", (320, 160)).save(path, exif=exif)
        with patch.object(self.app, "original_image", return_value=(path, "image/jpeg")) as read, \
                patch.object(multimodel_insights, "unrated_visible", True):
            for sha in (hidden, unknown):
                with self.assertRaises(FileNotFoundError):
                    self.app.inspect_images({"shas": [safe, sha]}, sheet=True)
            read.assert_not_called()
            pixels = self.app.inspect_images({"sha256": safe}, sheet=False)
            with Image.open(BytesIO(pixels)) as image:
                self.assertFalse(image.getexif())
            self.app.store.save_privacy_decisions([safe], "nsfw")
            with self.assertRaises(FileNotFoundError):
                self.app.inspect_images({"sha256": safe}, sheet=False)
            read.assert_called_once_with(safe)

    def test_storage_counts_visible_copies_only(self):
        for name in ("visible", "hidden"):
            sha = self.asset(name)
            self.asset(name + "-copy", sha=sha)
            self.db.commit()
            self.app.store.save_privacy_decisions([sha], "normal" if name == "visible" else "nsfw")
        result = self.request("/api/storage?rating=safe")
        self.assertEqual((result["files"], result["contents"], result["duplicateBytes"]), (2, 1, 1))
        self.assertEqual([g["sha256"] for g in result["groups"]], [hashlib.sha256(b"visible").hexdigest()])

    def test_hq_preview_orders_cache_before_thumbnail_and_checks_access(self):
        sha = self.asset("hq-preview")
        self.db.commit()
        self.app.store.save_privacy_decisions([sha], "nsfw")
        cached = self.root / "hq.jpg"
        cached.write_bytes(b"\xff\xd8\xfftest-hq")
        fallback = self.app.thumbnail_root / f"{sha}.jpg"
        fallback.write_bytes(b"\xff\xd8\xfftest-thumb")
        endpoint = f"/api/preview/{sha}?tier=hq"

        def image(path, body, source, *, token_in_url=False):
            handler = self.handler.__new__(self.handler)
            handler.path = path + (f"&token={self.token}" if token_in_url else "")
            handler.client_address = ("127.0.0.1", 0)
            handler.headers = {"Host": "127.0.0.1"}
            if not token_in_url:
                handler.headers["X-Review-Token"] = self.token
            handler._bytes = Mock()
            handler.do_GET()
            status, payload, mime = handler._bytes.call_args.args
            self.assertEqual((status, payload, mime), (200, body, "image/jpeg"))
            self.assertEqual(handler._bytes.call_args.kwargs["X-Preview-Source"], source)

        with patch.object(review_server.hq_cache, "hq_cache_path", return_value=cached) as resolve, \
             patch.object(self.app, "ensure_thumbnail", return_value=fallback) as get_thumbnail:
            self.request(endpoint + "&rating=private", status=403, authorized=False)
            self.request(endpoint + "&rating=safe", status=404)
            self.request(endpoint + "&space=sfw", status=404)
            resolve.assert_not_called()
            image(endpoint + "&rating=private", cached.read_bytes(), "hq-cache", token_in_url=True)
            get_thumbnail.assert_not_called()
            resolve.return_value = self.root / "missing.jpg"
            image(endpoint + "&space=nsfw", fallback.read_bytes(), "thumbnail")
            fallback.unlink()
            self.request(endpoint + "&rating=private", status=404)
            get_thumbnail.assert_not_called()

    def test_v2_visual_votes_and_independent_ocr(self):
        self.enterContext(patch("plugins._data_directory", return_value=self.root))
        self.enterContext(patch("plugins.installed", return_value=True))
        blue = "nsfw_blue_eye_classifier"
        wd = "wd_tagger"
        clean = self.asset("clean")
        text = self.asset("text", sensitivity="personal_private")
        self.analysis(text, "text_safety_ocr")
        self.db.execute("UPDATE specialized_analysis SET result_json = ? WHERE sha256 = ?", (
            json.dumps({"privacyTags": ["bank_card"]}), text,
        ))
        marqo = self.asset("marqo")
        self.analysis(marqo, "nsfw_image_classifier", score=0.95)
        mild = self.asset("mild")
        self.analysis(mild, blue, rating="suggestive")
        self.analysis(mild, wd, rating="general")
        wd_mild = self.asset("wd-mild")
        self.analysis(wd_mild, blue, rating="safe")
        self.analysis(wd_mild, wd, rating="sensitive")
        high_wd = self.asset("wd-high")
        self.analysis(high_wd, blue, rating="safe")
        self.analysis(high_wd, wd, rating="explicit")
        high_blue = self.asset("blue-high")
        self.analysis(high_blue, blue, rating="explicit")
        self.analysis(high_blue, wd, rating="general")
        forced_safe = self.asset("manual-safe")
        self.analysis(forced_safe, blue, rating="explicit")
        forced_private = self.asset("manual-private")
        self.analysis(forced_private, blue, rating="safe")
        self.db.commit()
        self.app.store.save_privacy_decisions([forced_safe], "normal")
        self.app.store.save_privacy_decisions([forced_private], "nsfw")

        def result(rating, extra=""):
            return self.request(f"/api/gallery?classification=all&rating={rating}{extra}")["items"]

        safe = {clean, text, marqo, forced_safe}
        private = {high_blue, high_wd, forced_private}
        self.assertEqual({item["sha256"] for item in result("safe")}, safe)
        self.assertEqual({item["sha256"] for item in result("mild")}, safe | {mild, wd_mild})
        self.assertEqual({item["sha256"] for item in result("private")}, private)
        self.assertEqual(len(result("all")), 9)
        ocr = result("safe", "&ocrPrivacyOnly=1")
        # No visual model has rated it yet: counted as safe by default.
        self.assertEqual([(item["sha256"], item["visualRating"], item["ocrPrivacy"]) for item in ocr],
                         [(text, "safe", True)])
        self.assertEqual(result("private", "&ocrPrivacyOnly=1"), [])

        # Text presence, OCR warnings and visual ratings are independent, including
        # when multiple source apps feed the select-all and calendar queries.
        for sha, app in [(text, "QQ"), (clean, "X"), (high_blue, "X"), (marqo, "Other")]:
            self.db.execute("UPDATE asset_metadata SET source_app=? WHERE sha256=?", (app, sha))
            if sha != text:
                self.analysis(sha, "text_safety_ocr")
                self.db.execute("UPDATE specialized_analysis SET result_json=? WHERE sha256=? "
                                "AND analysis_kind='text_safety_ocr'",
                                (json.dumps({"ocrStats": {"characterCount": 4}}), sha))
        self.db.commit()
        apps = "&sourceApps=%5B%22QQ%22%2C%22X%22%5D"
        query = apps + "&crossFilter=has_ocr_text"
        self.assertEqual({item["sha256"] for item in result("safe", query)}, {clean})
        self.assertEqual({item["sha256"] for item in result("all", query)}, {clean, high_blue})
        self.assertEqual({item["sha256"] for item in result("safe", apps + "&ocrPrivacyOnly=1")}, {text})
        self.assertEqual(self.request("/api/gallery?overview=1&classification=all&rating=safe" + query)["sha256s"], [clean])
        self.assertEqual(self.request("/api/gallery/dates?rating=safe" + query)["months"][0]["count"], 1)
        # 默认隐私: pictures not rated yet count as private.
        unrated = {clean, text, marqo}
        self.app.set_unrated("private")
        try:
            self.assertEqual({item["sha256"] for item in result("safe")}, {forced_safe})
            self.assertEqual({item["sha256"] for item in result("mild")}, {forced_safe, mild, wd_mild})
            self.assertEqual({item["sha256"] for item in result("private")}, private | unrated)
            self.assertEqual({item["sha256"] for item in result("all") if item["visualRating"] == "private"},
                             private | unrated)
            for kind, expected in [("model", {high_blue, high_wd}), ("manual", {forced_private}), ("unrated", unrated)]:
                self.assertEqual({item["sha256"] for item in result("private", "&judgment=" + kind)}, expected)
            self.assertEqual(result("safe", "&judgment=model"), [])
        finally:
            self.app.set_unrated("visible")
        dates = self.request("/api/gallery/dates?rating=mild&ocrPrivacyOnly=1")
        self.assertEqual(dates["months"][0]["count"], 1)
        legacy = self.request("/api/gallery?classification=all&space=nsfw")
        self.assertIn(marqo, {item["sha256"] for item in legacy["items"]})
        self.request("/api/gallery?rating=invalid", status=400)

    def test_detail_evidence_requires_token_and_matching_space(self):
        from PIL import Image

        exif = Image.Exif()
        exif[271] = "Fixture"
        exif[0x8825] = {1: "N"}
        exif[315] = "Private photographer"
        photo = self.root / "evidence.jpg"
        Image.new("RGB", (2, 2)).save(photo, exif=exif)
        original = photo.read_bytes()
        sha = self.asset("evidence", sha=hashlib.sha256(original).hexdigest())
        self.db.execute("INSERT INTO manual_privacy_state VALUES (1, ?, 'private_self', 'manual', 'now')", (sha,))
        self.analysis(sha, "text_safety_ocr")
        relative = "evidence.jpg.ocr.json"
        sidecar = Path(f"{self.root}.ocr") / relative
        sidecar.parent.mkdir()
        self.addCleanup(sidecar.parent.rmdir)
        self.addCleanup(sidecar.unlink)
        sidecar.write_text(json.dumps({
            "schemaVersion": review_server.text_scanner.SIDECAR_SCHEMA_VERSION,
            "sha256": sha, "lines": [{"text": "synthetic OCR line"}],
        }), encoding="utf-8")
        self.db.execute("UPDATE specialized_analysis SET result_json = ? WHERE sha256 = ?", (
            json.dumps({"ocrSidecar": {"relativePath": relative}}), sha,
        ))
        self.db.commit()

        for endpoint in ("ocr-snippets", "exif"):
            path = f"/api/items/{sha}/{endpoint}"
            self.request(path + "?space=nsfw", status=403, authorized=False)
            self.request(path + "?space=sfw", status=404)
        self.assertEqual(self.request(f"/api/items/{sha}/ocr-snippets?space=nsfw"),
                         {"lines": ["synthetic OCR line"]})
        sidecar.write_text(json.dumps({
            "schemaVersion": review_server.text_scanner.SIDECAR_SCHEMA_VERSION,
            "sha256": "0" * 64, "lines": [{"text": "wrong asset"}],
        }), encoding="utf-8")
        self.assertEqual(self.request(f"/api/items/{sha}/ocr-snippets?space=all"), {"lines": []})
        self.assertEqual(self.request(f"/api/items/{sha}/exif?space=nsfw"), {"tags": {"Make": "Fixture", "Artist": "Private photographer"}})
        self.assertEqual(self.request(f"/api/items/{sha}/exif?space=nsfw&includeGps=1"), {
            "tags": {"Make": "Fixture", "Artist": "Private photographer", "GPSLatitudeRef": "N"},
        })
        self.assertEqual(photo.read_bytes(), original)
        self.assertEqual(self.request(f"/api/items/{sha}/exif?space=nsfw&capture=1&includeGps=1&shield=1"),
                         {"tags": {"Make": "Fixture"}})

    def test_cascade_and_partition(self):
        vlm = "vlm_safety_arbiter"
        blue = "nsfw_blue_eye_classifier"
        marqo = "nsfw_image_classifier"
        manual = self.asset("manual")
        self.analysis(manual, vlm, rating="safe")
        self.db.execute("INSERT INTO manual_privacy_state VALUES (1, ?, 'private_self', 'manual', 'now')", (manual,))

        arbiter = self.asset("arbiter", "adult")
        self.analysis(arbiter, vlm, rating="explicit")
        self.analysis(arbiter, vlm, rating="safe", revision="2")
        self.analysis(arbiter, vlm, rating="explicit", revision="3", date="2026-01-02", status="error")
        self.analysis(arbiter, blue, rating="suggestive")
        self.analysis(arbiter, marqo, score=0.9)
        arbiter_private = self.asset("arbiter-private")
        self.analysis(arbiter_private, vlm, rating="suggestive")
        self.analysis(arbiter_private, blue, rating="safe")

        blue_private = self.asset("blue-private")
        self.analysis(blue_private, blue, rating="explicit")
        self.analysis(blue_private, marqo, score=0.03)
        blue_safe = self.asset("blue-safe")
        self.analysis(blue_safe, blue, rating="safe")
        self.analysis(blue_safe, marqo, score=0.80)

        score_private = self.asset("score-private")
        self.analysis(score_private, marqo, score=0.50)
        score_safe = self.asset("score-safe", "adult")
        self.analysis(score_safe, marqo, score=0.80)
        self.analysis(score_safe, marqo, score=0.4999, revision="2", date="2026-01-02")
        fallback_adult = self.asset("fallback-adult", "adult")
        fallback_private = self.asset("fallback-private", "personal_private")
        unknown = self.asset("unknown", None)
        self.asset("duplicate-path", "normal", sha=fallback_private)
        self.db.commit()

        expected = {
            "sfw": {arbiter, blue_safe, score_safe, unknown},
            "nsfw": {manual, arbiter_private, blue_private, score_private, fallback_adult, fallback_private},
        }
        expected["all"] = expected["sfw"] | expected["nsfw"]
        for space, shas in expected.items():
            predicate = multimodel_insights.space_filter_sql(space)
            actual = {row[0] for row in self.db.execute(f"SELECT DISTINCT a.sha256 FROM assets a WHERE {predicate}")}
            self.assertEqual(actual, shas)
            payload = self.request(f"/api/gallery?classification=all&space={space}")
            self.assertEqual(payload["total"], len(shas))
            self.assertEqual({item["sha256"] for item in payload["items"]}, shas)
        self.assertFalse(expected["sfw"] & expected["nsfw"])
        self.assertEqual(len(expected["sfw"]) + len(expected["nsfw"]), len(expected["all"]))

    def test_list_endpoints_and_covers_respect_space(self):
        regular = self.asset("regular")
        private = self.asset("private", "adult", city="川崎")
        self.db.executemany(
            """INSERT INTO face_clusters(id, source_id, name, face_count, cover_face_id, updated_at)
               VALUES (?, 1, '人物', ?, ?, 'now')""",
            [(1, 3, 2), (2, 1, 3)],
        )
        self.db.executemany(
            """INSERT INTO face_detections(id, source_id, sha256, face_index, bbox_json, det_score,
                   embedding, crop_relpath, cluster_id, updated_at)
               VALUES (?, 1, ?, ?, '{}', 1, X'', ?, ?, 'now')""",
            [(1, regular, 0, "regular.jpg", 1), (2, private, 0, "private.jpg", 1),
             (3, private, 1, "private2.jpg", 2), (4, private, 2, "private3.jpg", 1)],
        )
        self.db.executemany(
            """INSERT INTO asset_embeddings(source_id, sha256, model_id, dim, vector_f16, indexed_at)
               VALUES (1, ?, ?, 2, ?, 'now')""",
            [(sha, semantic_index.CLIPSTRAL_MODEL_ID, semantic_index.pack_vector_f16([1.0, 0.0]))
             for sha in (regular, private)],
        )
        self.db.execute(
            """INSERT INTO smart_collections(id, source_id, name, query_text, created_at, updated_at)
               VALUES (1, 1, '这一年', '2026', 'now', 'now')""",
        )
        self.db.commit()
        for space, shas, clusters in (
            ("sfw", {regular}, {1: 1}), ("nsfw", {private}, {1: 1, 2: 1}),
            ("all", {regular, private}, {1: 2, 2: 1}),
        ):
            query = f"?space={space}"
            self.assertEqual(self.request("/api/stats" + query)["open"], len(shas))
            self.assertEqual(self.request("/api/items" + query + "&queue=catalog")["total"], len(shas))
            galleries = self.request("/api/gallery" + query + "&classification=all")
            self.assertEqual({i["sha256"] for i in galleries["items"]}, shas)
            albums = self.request("/api/albums" + query)
            self.assertEqual(albums["total"], len(shas))
            self.assertIn(albums["allCover"]["coverSha256"], shas)
            self.assertEqual(next(i["count"] for i in albums["categories"] if i["key"] == "photo"), len(shas))
            places = self.request("/api/places" + query)
            self.assertEqual(places["gpsCount"], len(shas))
            self.assertEqual({p["coverSha256"] for p in places["places"]}, shas)
            self.assertTrue(all(p["countryCover"]["coverSha256"] in shas for p in places["places"]))
            people = self.request("/api/people" + query)["clusters"]
            self.assertEqual({p["id"]: p["photoCount"] for p in people}, clusters)
            self.assertTrue(all(p["coverSha256"] in shas for p in people))
            self.assertEqual(semantic_index.searchable_image_shas(self.db, 1, space=space), shas)
            with patch.object(self.app.clipstral_encoder, "encode", side_effect=AssertionError) as encode:
                search = self.request("/api/semantic-search" + query + "&q=2026")
                collection = self.request("/api/smart-collections/1/items" + query)
                encode.assert_not_called()
            self.assertEqual({i["sha256"] for i in search["items"]}, shas)
            self.assertEqual({i["sha256"] for i in collection["items"]}, shas)
            events = self.request("/api/events" + query)
            self.assertEqual(events["personalValue"]["total"], len(shas))
            self.assertEqual(self.request("/api/insights" + query)["totalAssets"], len(shas))
        self.assertEqual(self.request("/api/stats"), self.request("/api/stats?space=all"))
        self.assertEqual(self.request("/api/stats?space="), self.request("/api/stats?space=all"))
        self.request(f"/api/items/{private}?space=sfw", 404)

    def test_event_counts_and_covers_use_current_space(self):
        regular = {self.asset(f"regular-{i}") for i in range(8)}
        private = {self.asset(f"private-{i}", "adult") for i in range(8)}
        self.db.commit()
        for space, shas in (("sfw", regular), ("nsfw", private), ("all", regular | private)):
            event, = self.request(f"/api/events?space={space}")["events"]
            self.assertEqual(event["count"], len(shas))
            self.assertIn(event["coverSha256"], shas)


if __name__ == "__main__":
    unittest.main()
