from __future__ import annotations

import hashlib
import importlib.util
import json
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from types import SimpleNamespace


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "wsl"))

CATALOG_SPEC = importlib.util.spec_from_file_location(
    "image_library_catalog", ROOT / "wsl" / "catalog.py"
)
assert CATALOG_SPEC is not None and CATALOG_SPEC.loader is not None
catalog = importlib.util.module_from_spec(CATALOG_SPEC)
CATALOG_SPEC.loader.exec_module(catalog)
sys.modules["catalog"] = catalog

ARCHIVE_SPEC = importlib.util.spec_from_file_location(
    "image_library_archiver", ROOT / "wsl" / "archiver.py"
)
assert ARCHIVE_SPEC is not None and ARCHIVE_SPEC.loader is not None
archive_store = importlib.util.module_from_spec(ARCHIVE_SPEC)
ARCHIVE_SPEC.loader.exec_module(archive_store)

REVIEW_SPEC = importlib.util.spec_from_file_location(
    "image_library_review", ROOT / "wsl" / "review_server.py"
)
assert REVIEW_SPEC is not None and REVIEW_SPEC.loader is not None
review_server = importlib.util.module_from_spec(REVIEW_SPEC)
REVIEW_SPEC.loader.exec_module(review_server)


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class OrganizationEndToEndTests(unittest.TestCase):
    """Drive the real loopback HTTP server against one synthetic catalog."""

    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.source = self.root / "source"
        self.source.mkdir()
        self.database = self.root / "catalog.sqlite3"
        self.identity = "synthetic-e2e-source"
        self.taxonomy = str(ROOT / "config" / "taxonomy.json")

        self.photo = b"e2e-photo"
        self.art = b"e2e-artwork"
        self.shared = b"e2e-shared-screenshot"
        self.archived = b"e2e-archived-document"
        self.mixed = b"e2e-mixed-content"
        (self.source / "photo.jpg").write_bytes(self.photo)
        (self.source / "art.png").write_bytes(self.art)
        (self.source / "dup-one.png").write_bytes(self.shared)
        (self.source / "dup-two.png").write_bytes(self.shared)
        (self.source / "archived.png").write_bytes(self.archived)
        (self.source / "mixed.png").write_bytes(self.mixed)
        self.scan()
        self.classify("photo.jpg", "photo")
        self.classify("art.png", "artwork", "painting")
        self.classify("dup-one.png", "screenshot")
        self.classify("archived.png", "document", "document")
        self.classify("mixed.png", "mixed")
        self.archive()

        self.token = "e2e-review-token-0123456789abcdef"
        config = {
            "host": "127.0.0.1",
            "port": 0,
            "token": self.token,
            "legacyAssetsRoot": str(ROOT / "archive" / "review-ui-v1"),
            "previewRoot": str(self.root / "preview"),
            "database": str(self.database),
            "sourceIdentity": self.identity,
            "taxonomyPath": self.taxonomy,
            "windowsEntry": str(ROOT / "image-library.ps1"),
            "runtimeRoot": str(self.root / "runtime"),
            "libraryName": "e2e",
        }
        self.application = review_server.ReviewApplication(config)
        self.thread = threading.Thread(target=self.application.run, daemon=True)
        self.thread.start()
        for _ in range(400):
            if self.application.server is not None:
                break
            time.sleep(0.01)
        self.assertIsNotNone(self.application.server, "本地测试服务未在限定时间内启动")
        port = self.application.server.server_address[1]
        self.base = f"http://127.0.0.1:{port}"
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def tearDown(self) -> None:
        if self.application.server is not None:
            self.application.server.shutdown()
            self.application.server.server_close()
        self.thread.join(timeout=5)
        self.temporary.cleanup()

    def scan(self) -> dict:
        return catalog.command_scan(SimpleNamespace(
            database=str(self.database), source=str(self.source), source_identity=self.identity,
        ))

    def classify(self, relative_path: str, content_type: str, visual_medium: str = "photograph") -> str:
        payload = (self.source / relative_path).read_bytes()
        sha256 = digest(payload)
        manifest = self.root / "classification.json"
        manifest.write_text(json.dumps({
            "schemaVersion": catalog.CLASSIFICATION_SCHEMA_VERSION,
            "model": "synthetic-model",
            "ollamaVersion": "test",
            "files": [{
                "path": relative_path,
                "sha256": sha256,
                "status": "classified",
                "preprocessingVersion": catalog.required_preprocessing_version(
                    Path(relative_path).suffix
                ),
                "contentType": content_type,
                "captureType": "camera",
                "visualMedium": visual_medium,
                "purposeTags": ["ordinary"],
                "subjectTags": ["object"],
                "sceneTags": ["outdoor"],
                "documentTags": ["none"],
                "uiTags": ["none"],
                "privacySignals": ["none"],
                "qualityTags": ["clear"],
                "artworkTags": ["none"],
                "sensitivity": "normal",
                "metadataStatus": "weak",
                "contentConfidence": 0.9,
                "sensitivityConfidence": 0.9,
                "realPerson": "none",
                "memeConfidence": 0.9,
                "faceAnalysisCandidate": False,
                "reviewRequired": False,
                "summary": "synthetic",
                "signals": [],
            }],
        }), encoding="utf-8")
        catalog.command_import(SimpleNamespace(
            database=str(self.database), source_identity=self.identity,
            manifest=str(manifest), last_only=False,
        ))
        return sha256

    def archive(self) -> None:
        connection, _ = catalog.connect_database(str(self.database))
        try:
            created = archive_store.create_batch(
                connection, self.identity, "e2e-batch", [digest(self.archived)],
                str(self.root / "archive-root"), category="document",
            )
            archive_store.execute_batch(connection, self.identity, created["batchId"])
        finally:
            connection.close()

    def request(self, method: str, path: str, body: dict | None = None):
        data = json.dumps(body).encode("utf-8") if body is not None else None
        headers = {"X-Review-Token": self.token}
        if data is not None:
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(self.base + path, data=data, method=method, headers=headers)
        try:
            with self.opener.open(request, timeout=15) as response:
                return response.status, json.loads(response.read() or b"{}")
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read() or b"{}")

    def organization(self, query: str = "") -> dict:
        status, payload = self.request("GET", f"/api/organization{query}")
        self.assertEqual(status, 200, payload)
        return payload

    def counts(self, scope: str = "all") -> dict:
        status, payload = self.request("GET", f"/api/organization/counts?scope={scope}")
        self.assertEqual(status, 200, payload)
        return payload

    def decide(self, sha256s, action, category=None):
        body = {"sha256s": list(sha256s), "action": action}
        if category is not None:
            body["category"] = category
        return self.request("POST", "/api/organization/decisions", body)

    def status_map(self, counts: dict) -> dict:
        return {item["key"]: item["count"] for item in counts["statuses"]}

    def category_map(self, counts: dict) -> dict:
        return {item["key"]: item["count"] for item in counts["categories"]}

    def lookup(self, sha256: str) -> dict:
        status, payload = self.request("GET", f"/api/items/{sha256}")
        self.assertEqual(status, 200, payload)
        return payload

    def test_config_exposes_six_categories_and_three_statuses(self) -> None:
        status, payload = self.request("GET", "/api/config")
        self.assertEqual(status, 200)
        self.assertEqual(
            [item["key"] for item in payload["organization"]["categories"]],
            list(catalog.MAIN_CATEGORIES),
        )
        self.assertEqual(
            [item["key"] for item in payload["organization"]["statuses"]],
            list(catalog.ORGANIZATION_STATUSES),
        )

    def test_console_categorize_album_reclassify_defer_reopen_and_undo(self) -> None:
        photo = digest(self.photo)
        art = digest(self.art)
        shared = digest(self.shared)
        archived = digest(self.archived)

        counts = self.counts()
        self.assertEqual(counts["total"], 5)
        self.assertEqual(self.status_map(counts), {"pending": 4, "done": 1, "deferred": 0})
        self.assertEqual(
            self.category_map(counts),
            {"photo": 1, "artwork": 1, "screenshot": 1, "document": 1, "figure": 0, "other": 1},
        )

        pending = self.organization("?scope=all&status=pending")
        self.assertEqual(pending["total"], 4)
        self.assertEqual(
            {item["sha256"] for item in pending["items"]},
            {photo, art, shared, digest(self.mixed)},
        )

        status, result = self.decide([photo], "categorize_complete", "artwork")
        self.assertEqual(status, 200, result)
        self.assertEqual(result["updated"], 1)
        photo_undo = result["historyIds"][photo]

        self.assertEqual(self.category_map(self.counts())["artwork"], 2)
        album = self.organization("?scope=all&category=artwork&status=done")
        self.assertEqual({item["sha256"] for item in album["items"]}, {photo})
        self.assertEqual(album["items"][0]["categorySource"], "manual")
        self.assertEqual(album["items"][0]["status"], "done")

        status, result = self.decide([photo], "categorize_complete", "figure")
        self.assertEqual(status, 200, result)
        photo_figure_undo = result["historyIds"][photo]
        self.assertEqual(self.category_map(self.counts())["artwork"], 1)
        self.assertEqual(self.organization("?scope=all&category=figure")["total"], 1)
        self.assertEqual(self.organization("?scope=all&category=artwork&status=done")["total"], 0)

        status, result = self.decide([art], "complete")
        self.assertEqual(status, 200, result)
        art_undo = result["historyIds"][art]
        art_detail = self.lookup(art)
        self.assertEqual(art_detail["organization"]["status"], "done")
        self.assertEqual(art_detail["organization"]["basis"], "accepted_model")

        status, result = self.decide([shared], "defer")
        self.assertEqual(status, 200, result)
        self.assertEqual(self.organization("?scope=all&status=deferred")["total"], 1)
        self.assertEqual(self.status_map(self.counts())["deferred"], 1)

        status, result = self.decide([shared], "reopen")
        self.assertEqual(status, 200, result)
        self.assertEqual(self.status_map(self.counts())["deferred"], 0)
        self.assertEqual(self.organization("?scope=all&status=pending")["total"], 2)

        status, reverted = self.request("POST", "/api/undo", {
            "scope": "organization",
            "entries": [{"sha256": shared, "historyId": result["historyIds"][shared]}],
        })
        self.assertEqual(status, 200, reverted)
        self.assertEqual(reverted["reverted"], 1)
        self.assertEqual(self.status_map(self.counts())["deferred"], 1)

        status, reverted = self.request("POST", "/api/undo", {
            "scope": "organization",
            "entries": [
                {"sha256": photo, "historyId": photo_figure_undo},
                {"sha256": art, "historyId": art_undo},
            ],
        })
        self.assertEqual(status, 200, reverted)
        self.assertEqual(reverted["reverted"], 2)
        restored = self.lookup(photo)["organization"]
        self.assertEqual(restored["category"], "artwork")
        self.assertEqual(restored["status"], "done")
        self.assertEqual(self.status_map(self.counts())["pending"], 2)
        # Undo itself is recorded, so the older cursor is now stale by design.
        status, stale = self.request("POST", "/api/undo", {
            "scope": "organization",
            "entries": [{"sha256": photo, "historyId": photo_undo}],
        })
        self.assertEqual(status, 200, stale)
        self.assertEqual(stale["reverted"], 0)

    def test_archived_duplicate_paths_and_rerun_share_one_projection(self) -> None:
        shared = digest(self.shared)
        archived = digest(self.archived)
        photo = digest(self.photo)

        archived_item = self.lookup(archived)
        self.assertTrue(archived_item["organization"]["isArchived"])
        self.assertEqual(archived_item["organization"]["status"], "done")
        self.assertEqual(archived_item["organization"]["statusSource"], "archive")
        self.assertEqual(archived_item["organization"]["category"], "document")
        self.assertEqual(self.organization("?scope=archived")["total"], 1)

        status, result = self.decide([archived], "categorize_complete", "photo")
        self.assertEqual(status, 200, result)
        overridden = self.lookup(archived)
        self.assertEqual(overridden["organization"]["category"], "photo")
        self.assertEqual(overridden["organization"]["categorySource"], "manual")
        self.assertEqual(overridden["organization"]["status"], "done")
        self.assertTrue(overridden["organization"]["isArchived"])
        self.assertFalse((self.source / "archived.png").exists())
        self.assertTrue((self.root / "archive-root" / "e2e-batch" / "archived.png").is_file())

        status, result = self.decide([shared], "defer")
        self.assertEqual(status, 200, result)
        duplicate = self.lookup(shared)
        self.assertEqual(set(duplicate["organization"]["paths"]), {"dup-one.png", "dup-two.png"})
        self.assertEqual(self.organization("?scope=all&status=deferred")["total"], 1)

        self.decide([photo], "categorize_complete", "figure")
        self.classify("photo.jpg", "screenshot")
        rerun = self.lookup(photo)
        self.assertEqual(rerun["organization"]["category"], "figure")
        self.assertEqual(rerun["organization"]["categorySource"], "manual")
        self.assertEqual(rerun["organization"]["status"], "done")

    def test_complete_without_suggestion_is_rejected_without_partial_write(self) -> None:
        mixed = digest(self.mixed)
        photo = digest(self.photo)
        before = self.counts()

        status, error = self.decide([mixed], "complete")
        self.assertEqual(status, 400)
        self.assertIn("有效分类建议", error["error"])

        status, error = self.decide([mixed, photo], "complete")
        self.assertEqual(status, 400)
        self.assertIn("有效分类建议", error["error"])
        self.assertEqual(self.counts(), before)
        self.assertEqual(self.lookup(photo)["organization"]["status"], "pending")

    def test_pending_and_unsupported_content_expose_detail_projection(self) -> None:
        pending = b"e2e-not-yet-classified"
        unsupported = b"e2e-unsupported-text-file"
        (self.source / "pending.png").write_bytes(pending)
        (self.source / "notes.txt").write_bytes(unsupported)
        self.scan()

        expected = {digest(pending): "pending", digest(unsupported): "unsupported"}
        for sha256, status in expected.items():
            with self.subTest(status=status):
                detail = self.lookup(sha256)
                self.assertEqual(detail["status"], status)
                organization = detail["organization"]
                self.assertIsNotNone(organization)
                self.assertEqual(organization["status"], "pending")
                self.assertFalse(organization["hasSuggestion"])
                self.assertEqual(organization["categorySource"], "fallback")
                self.assertEqual(organization["category"], "other")
                listed = self.organization("?scope=all&status=pending")
                self.assertIn(sha256, {item["sha256"] for item in listed["items"]})

    def test_gallery_defaults_to_uncategorized_classification_scope(self) -> None:
        photo = digest(self.photo)
        art = digest(self.art)
        status, payload = self.request("GET", "/api/gallery?limit=200")
        self.assertEqual(status, 200, payload)
        default_shas = {item["sha256"] for item in payload["items"]}
        self.assertIn(photo, default_shas)
        self.assertNotIn(digest(self.archived), default_shas)

        status, result = self.decide([photo], "categorize_complete", "artwork")
        self.assertEqual(status, 200, result)
        status, uncategorized = self.request("GET", "/api/gallery?limit=200&classification=uncategorized")
        self.assertNotIn(photo, {item["sha256"] for item in uncategorized["items"]})
        status, categorized = self.request("GET", "/api/gallery?limit=200&classification=categorized")
        self.assertEqual({item["sha256"] for item in categorized["items"]}, {photo})
        status, everything = self.request("GET", "/api/gallery?limit=200&classification=all")
        self.assertIn(photo, {item["sha256"] for item in everything["items"]})
        self.assertIn(art, {item["sha256"] for item in everything["items"]})

        status, counts = self.request("GET", "/api/organization/counts?scope=all&classification=uncategorized")
        self.assertEqual(status, 200, counts)
        self.assertIn("classificationTotals", counts)

    def test_output_plan_and_execute_copy_without_changing_source(self) -> None:
        target = self.root / "exported"
        shared = digest(self.shared)
        status, plan = self.request("POST", "/api/output/plan", {
            "target": str(target), "category": "screenshot", "scope": "all",
            "classification": "all",
        })
        self.assertEqual(status, 200, plan)
        self.assertEqual(plan["total"], 1)
        self.assertEqual(plan["counts"]["copy"], 1)
        status, execution = self.request("POST", "/api/output/execute", {"planId": plan["planId"]})
        self.assertEqual(status, 200, execution)
        self.assertEqual(execution["copied"], 1)
        self.assertEqual(execution["failed"], 0)
        copied = target / "dup-one.png"
        self.assertTrue(copied.is_file())
        self.assertEqual(copied.read_bytes(), self.shared)
        self.assertTrue((self.source / "dup-one.png").is_file())
        self.assertTrue((self.source / "dup-two.png").is_file())
        self.assertTrue(Path(execution["manifestPath"]).is_file())
        # Output never changes the classification state.
        self.assertEqual(self.lookup(shared)["organization"]["status"], "pending")

    def test_output_plan_rejects_target_inside_source(self) -> None:
        status, error = self.request("POST", "/api/output/plan", {
            "target": str(self.source / "inside"), "category": "photo", "scope": "all",
        })
        self.assertEqual(status, 400)
        self.assertIn("图片源", error["error"])

    def test_stale_undo_cursor_is_ignored(self) -> None:
        photo = digest(self.photo)
        status, first = self.decide([photo], "defer")
        self.assertEqual(status, 200)
        status, second = self.decide([photo], "categorize_complete", "artwork")
        self.assertEqual(status, 200)

        status, reverted = self.request("POST", "/api/undo", {
            "scope": "organization",
            "entries": [{"sha256": photo, "historyId": first["historyIds"][photo]}],
        })
        self.assertEqual(status, 200)
        self.assertEqual(reverted["reverted"], 0)
        self.assertEqual(self.lookup(photo)["organization"]["status"], "done")

        status, reverted = self.request("POST", "/api/undo", {
            "scope": "organization",
            "entries": [{"sha256": photo, "historyId": second["historyIds"][photo]}],
        })
        self.assertEqual(status, 200)
        self.assertEqual(reverted["reverted"], 1)
        self.assertEqual(self.lookup(photo)["organization"]["status"], "deferred")


if __name__ == "__main__":
    unittest.main()
