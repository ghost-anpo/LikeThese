from __future__ import annotations

import hashlib
import json
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "wsl"))

import archiver
import catalog
import review_server


class FastConfirmAndSearchTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        self.source = root / "source"
        self.source.mkdir()
        self.database = root / "catalog.sqlite3"
        self.identity = "fast-confirm-test"
        (self.source / "kyoto").mkdir()
        fixtures = {
            "kyoto/a.png": b"receipt",
            "duplicate.png": b"receipt",
            "b.png": b"invoice",
            "c.jpg": b"photo",
            "d.jpg": b"categorized-photo",
            "e.png": b"document",
        }
        for path, content in fixtures.items():
            (self.source / path).write_bytes(content)
        self.receipt, self.invoice, self.photo, self.categorized, self.document = (
            hashlib.sha256(fixtures[path]).hexdigest()
            for path in ("kyoto/a.png", "b.png", "c.jpg", "d.jpg", "e.png")
        )
        catalog.command_scan(SimpleNamespace(
            database=str(self.database), source=str(self.source), source_identity=self.identity,
        ))
        with closing(sqlite3.connect(self.database)) as connection, connection:
            connection.executemany(
                """
                UPDATE assets SET classification_status = 'classified', content_type = ?,
                    classification_schema_version = ?, preprocessing_version = ?,
                    summary = ?, review_required = ?, sensitivity = 'normal', content_confidence = 0.45
                WHERE sha256 = ?
                """,
                [
                    (category, catalog.CLASSIFICATION_SCHEMA_VERSION,
                     catalog.DEFAULT_PREPROCESSING_VERSION, summary, review, sha256)
                    for category, summary, review, sha256 in (
                        ("screenshot", "receipt from a shop", 1, self.receipt),
                        ("screenshot", "invoice from a shop", 1, self.invoice),
                        ("photo", "receipt on a table", 1, self.photo),
                        ("photo", "portrait", 1, self.categorized),
                        ("document", "archive candidate", 0, self.document),
                    )
                ],
            )
        self.token = "fast-confirm-test-token-0123456789abcdef"
        self.application = review_server.ReviewApplication({
            "host": "127.0.0.1",
            "port": 0,
            "token": self.token,
            "assetsRoot": str(root),
            "previewRoot": str(root / "preview"),
            "database": str(self.database),
            "sourceIdentity": self.identity,
            "taxonomyPath": str(ROOT / "config" / "taxonomy.json"),
            "windowsEntry": str(ROOT / "image-library.ps1"),
            "runtimeRoot": str(root / "runtime"),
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
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def request(self, path, body=None, *, authenticated=True, expected=200):
        headers = {"X-Review-Token": self.token} if authenticated else {}
        data = json.dumps(body).encode("utf-8") if body is not None else None
        request = urllib.request.Request(self.base + path, data=data, headers=headers)
        try:
            response = self.opener.open(request, timeout=5)
        except urllib.error.HTTPError as error:
            response = error
        with response:
            payload = json.load(response)
            self.assertEqual(response.code, expected, payload)
        return payload

    def confirm(self, body, **options):
        return self.request("/api/review/fast-confirm", body, **options)

    def test_single_confirmation_resolves_and_undoes_both_histories(self):
        before = self.request("/api/stats")
        result = self.confirm({"sha256s": [self.receipt], "category": "screenshot"})
        self.assertEqual((result["updated"], result["resolvedReviews"]), (1, 1))
        with closing(sqlite3.connect(self.database)) as connection:
            state = connection.execute(
                "SELECT category, status, basis FROM organization_state WHERE sha256 = ?", (self.receipt,),
            ).fetchone()
            self.assertEqual(state, ("screenshot", "done", "manual"))
        open_items = self.request("/api/items?queue=open")
        self.assertNotIn(self.receipt, [item["sha256"] for item in open_items["items"]])
        completed = self.request("/api/items?queue=completed")
        self.assertEqual(completed["total"], 1)
        self.assertEqual(completed["items"][0]["reviewNote"], "fast_category_confirm:screenshot")
        self.assertIsNone(completed["items"][0]["standard"])
        self.assertEqual(self.request("/api/stats")["approved"], before["approved"] + 1)
        for scope in ("organization", "review"):
            undone = self.request("/api/undo", {"scope": scope, "entries": result[f"{scope}Undo"]})
            self.assertEqual(undone["reverted"], 1)
        self.assertEqual(self.request("/api/stats"), before)
        with closing(sqlite3.connect(self.database)) as connection:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM organization_state").fetchone()[0], 0)

    def test_v2_review_undo_is_atomic_for_stale_paired_history(self):
        result = self.confirm({"sha256s": [self.receipt], "category": "screenshot"})
        stale = {"organizationUndo": result["organizationUndo"],
                 "reviewUndo": [{**result["reviewUndo"][0], "historyId": 9999}]}
        self.assertEqual(self.request("/api/review/undo", stale)["reverted"], 0)
        self.assertEqual(self.request("/api/items?queue=completed")["total"], 1)
        with closing(sqlite3.connect(self.database)) as connection:
            self.assertEqual(connection.execute(
                "SELECT category FROM organization_state WHERE sha256 = ?", (self.receipt,),
            ).fetchone()[0], "screenshot")
        self.assertEqual(self.request("/api/review/undo", result)["reverted"], 2)
        self.assertEqual(self.request("/api/review/undo", result)["reverted"], 0)
        self.assertEqual(self.request("/api/items?queue=completed")["total"], 0)

    def test_v2_review_batch_supports_deferred_and_completed_queues(self):
        self.request(f"/api/items/{self.invoice}/decision", {"action": "deferred"})
        deferred = self.request("/api/review/batch-suggestions?queue=deferred&rating=all")
        self.assertEqual(deferred["total"], 1)
        self.assertEqual(deferred["items"][0]["sha256"], self.invoice)
        result = self.confirm({"sha256s": [self.invoice], "category": "screenshot"})
        self.assertEqual(result["resolvedReviews"], 1)
        completed = self.request("/api/review/batch-suggestions?queue=completed&rating=all")
        self.assertEqual(completed["total"], 1)
        self.assertIn("ocrPrivacy", completed["items"][0])

    def test_batch_can_leave_reviews_open_or_resolve_deferred_reviews(self):
        self.request(f"/api/items/{self.invoice}/decision", {"action": "deferred", "note": "later"})
        body = {"items": [
            {"sha256": self.receipt, "category": "screenshot"},
            {"sha256": self.invoice, "category": "document"},
            {"sha256": self.document, "category": "figure"},
        ]}
        first = self.confirm({**body, "resolveReview": False})
        self.assertEqual((first["updated"], first["resolvedReviews"], first["reviewUndo"]), (3, 0, []))
        self.assertEqual(self.request("/api/items?queue=open")["total"], 3)
        second = self.confirm(body)
        self.assertEqual((second["updated"], second["resolvedReviews"]), (3, 2))
        self.assertEqual(self.request("/api/items?queue=completed")["total"], 2)
        self.assertEqual(self.confirm(body)["resolvedReviews"], 0)
        undone = self.request("/api/undo", {"scope": "review", "entries": second["reviewUndo"]})
        self.assertEqual(undone["reverted"], 2)
        deferred = self.request("/api/items?queue=deferred")
        self.assertEqual(deferred["total"], 1)
        self.assertEqual(deferred["items"][0]["reviewNote"], "later")
        with closing(sqlite3.connect(self.database)) as connection:
            actual = dict(connection.execute("SELECT sha256, category FROM organization_state"))
        self.assertEqual(actual, {item["sha256"]: item["category"] for item in body["items"]})

    def test_confirm_suggestions_for_items_across_gallery_pages(self):
        shas = [self.receipt, self.photo]
        result = self.confirm({"sha256s": shas, "useSuggestions": True, "resolveReview": False})
        self.assertEqual(result["updated"], 2)
        with closing(sqlite3.connect(self.database)) as connection:
            actual = dict(connection.execute("SELECT sha256, category FROM organization_state"))
        self.assertEqual(actual, {self.receipt: "screenshot", self.photo: "photo"})
        undone = self.request("/api/undo", {"scope": "organization", "entries": result["organizationUndo"]})
        self.assertEqual(undone["reverted"], 2)

    def test_validation_rejects_bad_batches_without_changes(self):
        valid = {"sha256": self.receipt, "category": "screenshot"}
        invalid = [
            {},
            {"items": []},
            {"items": [valid], "sha256s": [self.receipt]},
            {"items": [valid] * 501},
            {"items": [valid, {**valid, "sha256": self.invoice, "category": "bad"}]},
            {"items": [valid, {**valid, "sha256": self.invoice.upper()}]},
            {"items": [valid, {**valid, "sha256": "a" * 64}]},
            {"items": [valid, {**valid, "category": []}]},
            {"items": [valid, {**valid, "category": "photo"}]},
            {"sha256s": [self.receipt], "category": "photo", "resolveReview": "false"},
        ]
        for body in invalid:
            with self.subTest(body=str(body)[:180]):
                self.confirm(body, expected=400)
        self.confirm({"items": [valid]}, authenticated=False, expected=403)
        self.assertEqual(self.request("/api/items?queue=open")["total"], 4)
        with closing(sqlite3.connect(self.database)) as connection:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM organization_history").fetchone()[0], 0)

    def test_maximum_batch_can_be_undone_in_each_scope(self):
        shas = [f"{index:064x}" for index in range(500)]
        with closing(sqlite3.connect(self.database)) as connection, connection:
            connection.executemany(
                """
                INSERT INTO assets (
                    source_id, relative_path, sha256, size_bytes, mtime_ns, extension,
                    media_kind, classifier_supported, state, first_seen_at, last_seen_at,
                    last_seen_run_id, classification_status, classification_schema_version,
                    preprocessing_version, content_type, review_required
                )
                SELECT source_id, ?, ?, size_bytes, mtime_ns, extension,
                    media_kind, classifier_supported, state, first_seen_at, last_seen_at,
                    last_seen_run_id, classification_status, classification_schema_version,
                    preprocessing_version, content_type, review_required
                FROM assets WHERE relative_path = 'd.jpg'
                """,
                [(f"bulk-{index}.jpg", sha256) for index, sha256 in enumerate(shas)],
            )
        page = self.request("/api/review/batch-suggestions?limit=999")
        self.assertEqual(len(page["items"]), 200)
        result = self.confirm({"sha256s": shas, "category": "photo"})
        self.assertEqual((result["updated"], result["resolvedReviews"]), (500, 500))
        for scope in ("organization", "review"):
            undone = self.request("/api/undo", {"scope": scope, "entries": result[f"{scope}Undo"]})
            self.assertEqual(undone["reverted"], 500)

    def test_write_failure_rolls_back_both_scopes(self):
        with closing(sqlite3.connect(self.database)) as connection, connection:
            connection.execute(f"""
                CREATE TRIGGER fail_review_history BEFORE INSERT ON review_history
                WHEN NEW.sha256 = '{self.invoice}'
                BEGIN SELECT RAISE(ABORT, 'synthetic failure'); END
            """)
        self.confirm({"sha256s": [self.receipt, self.invoice], "category": "screenshot"}, expected=500)
        with closing(sqlite3.connect(self.database)) as connection:
            for table in ("organization_state", "organization_history", "review_state", "review_history"):
                self.assertEqual(connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0], 0, table)

    def test_suggestions_count_unique_content_and_page_the_selected_bucket(self):
        self.confirm({"sha256s": [self.categorized], "category": "photo", "resolveReview": False})
        path = "/api/review/batch-suggestions"
        self.request(path, authenticated=False, expected=403)
        self.request(path + "?queue=deferred", expected=400)
        self.request(path + "?category=bad", expected=400)
        self.request(path + "?category=", expected=400)
        self.request(path + "?limit=na", expected=400)
        self.request(path + "?offset=-1", expected=400)
        store = self.application.store
        connection = store.connect_readonly()
        statements = []
        connection.set_trace_callback(statements.append)
        # Open the traced read-only connection in the calling thread for query accounting.
        with patch.object(store, "connect_readonly", return_value=connection):
            response = store.batch_suggestions()
        self.assertLessEqual(len(statements), 6)
        self.assertEqual(response["total"], 3)
        self.assertEqual(response["buckets"], [
            {"category": key, "label": catalog.MAIN_CATEGORY_LABELS[key], "count": count}
            for key, count in (("screenshot", 2), ("photo", 1))
        ])
        self.assertEqual((response["selectedCategory"], response["selectedTotal"]), ("screenshot", 2))
        receipt = next(item for item in response["items"] if item["sha256"] == self.receipt)
        self.assertEqual(set(receipt["paths"]), {"kyoto/a.png", "duplicate.png"})
        self.assertEqual(receipt["suggestedLabel"], catalog.MAIN_CATEGORY_LABELS["screenshot"])
        self.assertEqual(receipt["summary"], "receipt from a shop")
        self.assertEqual(receipt["confidence"], 0.45)
        self.assertTrue(receipt["reasons"])
        page = self.request(path + "?category=screenshot&limit=0&offset=1")
        self.assertEqual([item["sha256"] for item in page["items"]], [self.receipt])
        explicit = self.request(path + "?category=photo")
        self.assertEqual((explicit["total"], explicit["selectedTotal"]), (3, 1))
        self.assertEqual([item["sha256"] for item in explicit["items"]], [self.photo])
        empty = self.request(path + "?category=figure")
        self.assertEqual((empty["selectedCategory"], empty["selectedTotal"], empty["items"]), ("figure", 0, []))

    def test_uncategorized_suggestions_include_archived_content_without_done_state(self):
        with closing(sqlite3.connect(self.database)) as connection:
            connection.row_factory = sqlite3.Row
            created = archiver.create_batch(
                connection, self.identity, "synthetic", [self.document],
                str(self.source.parent / "archive"), category="figure",
            )
            archiver.execute_batch(connection, self.identity, created["batchId"])
        path = "/api/review/batch-suggestions?queue=uncategorized&category=figure"
        response = self.request(path)
        self.assertEqual(response["total"], 5)
        self.assertEqual([item["sha256"] for item in response["items"]], [self.document])
        self.confirm({"sha256s": [self.document], "category": "figure"})
        response = self.request(path)
        self.assertEqual((response["total"], response["selectedTotal"]), (4, 0))

    def test_gallery_tokens_match_across_path_summary_note_and_taken_at(self):
        self.request("/api/memory-notes", {"sha256": self.receipt, "note": "souvenir", "revision": 0})
        self.request("/api/memory-notes", {"sha256": self.photo, "note": "souvenir", "revision": 0})
        with closing(sqlite3.connect(self.database)) as connection, connection:
            connection.executemany(
                """
                INSERT INTO asset_metadata (source_id, sha256, status, extractor_version, taken_at, extracted_at)
                SELECT id, ?, 'ok', 1, ?, '2026-01-01' FROM sources
                """,
                [(self.receipt, "2024-11-15T10:00:00"), (self.photo, "2024-10-15T10:00:00")],
            )

        def search(query):
            params = urllib.parse.urlencode({"search": query})
            return {item["sha256"] for item in self.request(f"/api/gallery?{params}")["items"]}

        self.assertEqual(search("receipt"), {self.receipt, self.photo})
        self.assertEqual(search("2024"), {self.receipt, self.photo})
        self.assertEqual(search("2024-11"), {self.receipt})
        self.assertEqual(search("kyoto receipt\tsouvenir  2024-11"), {self.receipt})
        self.assertEqual(search("screenshot receipt"), {self.receipt})
        self.assertEqual(search("receipt souvenir 2024"), {self.receipt, self.photo})
        self.assertEqual(search("kyoto receipt souvenir 2024-10"), set())
        self.request("/api/memory-notes/clear", {"sha256": self.receipt, "revision": 1})
        self.assertEqual(search("kyoto souvenir"), set())
        self.assertEqual(review_server._split_search_tokens("  a b\tc\nd e f g "), list("abcdef"))
