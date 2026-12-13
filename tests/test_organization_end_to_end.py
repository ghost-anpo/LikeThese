from __future__ import annotations
from legacy_archive_fixture import seed_legacy_archive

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
            seed_legacy_archive(
                connection, self.identity, "e2e-batch", [digest(self.archived)],
                str(self.root / "archive-root"), category="document",
            )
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


if __name__ == "__main__":
    unittest.main()
