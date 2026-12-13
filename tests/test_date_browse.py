from __future__ import annotations

import hashlib
import importlib.util
import json
import sqlite3
import sys
import tempfile
import time
from contextlib import closing
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "wsl"))

CATALOG_SPEC = importlib.util.spec_from_file_location(
    "image_library_catalog_dates", ROOT / "wsl" / "catalog.py"
)
assert CATALOG_SPEC is not None and CATALOG_SPEC.loader is not None
catalog = importlib.util.module_from_spec(CATALOG_SPEC)
CATALOG_SPEC.loader.exec_module(catalog)
sys.modules["catalog"] = catalog

REVIEW_SPEC = importlib.util.spec_from_file_location(
    "image_library_review_dates", ROOT / "wsl" / "review_server.py"
)
assert REVIEW_SPEC is not None and REVIEW_SPEC.loader is not None
review_server = importlib.util.module_from_spec(REVIEW_SPEC)
REVIEW_SPEC.loader.exec_module(review_server)


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class DateBrowseTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.source = self.root / "source"
        self.source.mkdir()
        self.database = self.root / "catalog.sqlite3"
        self.identity = "synthetic-date-source"
        self.files = {
            "jan2019.jpg": b"date-jan-2019",
            "dec2020.jpg": b"date-dec-2020",
            "unknown.jpg": b"date-unknown",
            "dup-a.jpg": b"date-dup",
            "dup-b.jpg": b"date-dup",
        }
        for name, payload in self.files.items():
            (self.source / name).write_bytes(payload)
        catalog.command_scan(SimpleNamespace(
            database=str(self.database), source=str(self.source), source_identity=self.identity,
        ))
        for name in self.files:
            self._classify(name)
        self.source_id = self._source_id()
        self._metadata("jan2019.jpg", "2019-01-05T08:00:00")
        self._metadata("dec2020.jpg", "2020-12-31T23:30:00")
        self._metadata("dup-a.jpg", "2019-01-20T10:00:00")
        # dup-b.jpg has the same SHA as dup-a.jpg: one content, one month count.
        self.store = review_server.ReviewStore(
            str(self.database), self.identity, str(ROOT / "config" / "taxonomy.json"),
        )

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def _source_id(self) -> int:
        connection = sqlite3.connect(self.database)
        try:
            return int(connection.execute(
                "SELECT id FROM sources WHERE identity = ?", (self.identity,),
            ).fetchone()[0])
        finally:
            connection.close()

    def _classify(self, relative_path: str) -> None:
        payload = (self.source / relative_path).read_bytes()
        manifest = self.root / "classification.json"
        manifest.write_text(json.dumps({
            "schemaVersion": catalog.CLASSIFICATION_SCHEMA_VERSION,
            "model": "synthetic-model", "ollamaVersion": "test",
            "files": [{
                "path": relative_path, "sha256": digest(payload), "status": "classified",
                "preprocessingVersion": catalog.required_preprocessing_version(
                    Path(relative_path).suffix
                ),
                "contentType": "photo", "captureType": "camera", "visualMedium": "photograph",
                "purposeTags": ["ordinary"], "subjectTags": ["object"], "sceneTags": ["outdoor"],
                "documentTags": ["none"], "uiTags": ["none"], "privacySignals": ["none"],
                "qualityTags": ["clear"], "artworkTags": ["none"], "sensitivity": "normal",
                "metadataStatus": "weak", "contentConfidence": 0.9, "sensitivityConfidence": 0.9,
                "realPerson": "none", "memeConfidence": 0.9, "faceAnalysisCandidate": False,
                "reviewRequired": False, "summary": "synthetic", "signals": [],
            }],
        }), encoding="utf-8")
        catalog.command_import(SimpleNamespace(
            database=str(self.database), source_identity=self.identity,
            manifest=str(manifest), last_only=False,
        ))

    def _metadata(self, relative_path: str, taken_at: str) -> None:
        sha = digest((self.source / relative_path).read_bytes())
        connection = sqlite3.connect(self.database)
        try:
            connection.execute(
                "INSERT OR REPLACE INTO asset_metadata("
                "source_id, sha256, status, extractor_version, taken_at, extracted_at) "
                "VALUES (?, ?, 'ok', 1, ?, '2026-01-01T00:00:00Z')",
                (self.source_id, sha, taken_at),
            )
            connection.commit()
        finally:
            connection.close()

    def test_overview_reuses_only_current_ratings(self):
        patterns = review_server.PatternTemplates(self.root / "ocr.sqlite3")
        app = SimpleNamespace(store=self.store)
        sha = digest(self.files["jan2019.jpg"])
        for tag in ("normal", "nsfw"):
            self.store.save_privacy_decisions([sha], tag)
            ordered = review_server.ReviewApplication.browse_gallery(
                app, {"overview": ["1"], "classification": ["all"]}, space="safe", overview_patterns=patterns)
            self.assertEqual(sha in ordered["sha256s"], tag == "normal")
            counts = self.store.organization_counts(space="safe", visual_rating=True, patterns=patterns)
            self.assertEqual(counts, self.store.organization_counts(space="safe", visual_rating=True))
            if tag == "normal":
                previous = counts["total"]
            else:
                self.assertEqual(counts["total"], previous - 1)

    def test_month_counts_match_combined_gallery_filters_and_safe_covers(self) -> None:
        jan = digest(self.files["jan2019.jpg"])
        december = digest(self.files["dec2020.jpg"])
        self.store.save_privacy_decisions([jan], "nsfw")
        self.store.save_privacy_decisions([december], "normal")
        with closing(sqlite3.connect(self.database)) as connection, connection:
            cluster = 42
            connection.execute("INSERT INTO face_clusters(id,source_id,name,updated_at) VALUES(?,?,'person','now')",
                               (cluster, self.source_id))
            for sha in (jan, december):
                connection.execute(
                    "INSERT INTO face_detections(source_id,sha256,cluster_id,face_index,bbox_json,det_score,embedding,updated_at) VALUES (?,?,?,0,'[]',1,X'01','now')",
                    (self.source_id, sha, cluster),
                )
                connection.execute(
                    "INSERT INTO memory_notes(source_id, sha256, note, created_at, updated_at) "
                    "VALUES (?, ?, '旅行纪念', '2026-01-01', '2026-01-01')",
                    (self.source_id, sha),
                )
            connection.execute(
                "UPDATE assets SET artwork_presence='absent' WHERE source_id=? AND sha256=?",
                (self.source_id, december),
            )
        app = SimpleNamespace(store=self.store)

        def request(space="all", dates=False, **params):
            query = {key: [value] for key, value in {"classification": "all", **params}.items()}
            return review_server.ReviewApplication.browse_gallery(app, query, space=space, dates=dates)

        first = request("sfw", limit="1", cursor="")
        rest = request("sfw", cursor=first["nextCursor"], skipTotal="1")
        visible = [item["sha256"] for item in first["items"] + rest["items"]]
        self.assertEqual(len(set(visible)), first["total"])
        self.assertEqual(visible, request("sfw", overview="1")["sha256s"])
        self.assertNotIn(jan, visible)

        filters = {
            "contentType": "photo", "status": "classified", "search": "旅行纪念",
            "personId": str(cluster), "privacy": "normal", "hasNote": "1",
            "hideUnanalyzed": "1", "artworkPresence": "absent",
        }
        for source, date_source in (("taken", "metadata"), ("mtime", "file-mtime")):
            monthly = request("sfw", dates=True, source=source, **filters)
            self.assertEqual(monthly["resultCount"], request("sfw", **filters)["total"])
            self.assertEqual(len(monthly["months"]), 1)
            entry = monthly["months"][0]
            overview = request("sfw", overview="1", sort=source + "_desc", **filters)
            self.assertEqual(overview["sha256s"], [december])
            self.assertEqual(overview["months"], [entry["yearMonth"]])
            self.assertEqual(entry["coverSha256"], december)
            self.assertEqual(entry["yearMonth"], entry["year"] + "-" + entry["month"])
            self.assertEqual(entry["count"], request(
                "sfw", dateSource=date_source, dateYear=entry["year"], dateMonth=entry["month"], **filters,
            )["total"])
        private = request("nsfw", dates=True, source="taken", privacy="nsfw", hasNote="1")
        self.assertEqual([(item["yearMonth"], item["count"], item["coverSha256"])
                          for item in private["months"]], [("2019-01", 1, "")])
        all_spaces = request(dates=True, source="taken", privacy="nsfw")
        self.assertEqual(all_spaces["months"][0]["coverSha256"], "")
        unknown = request("sfw", dates=True, source="unknown")
        self.assertEqual(unknown["unknown"], request("sfw", dateUnknown="1")["total"])

    def _run_id(self) -> int:
        connection = sqlite3.connect(self.database)
        try:
            return int(connection.execute(
                "SELECT id FROM scan_runs ORDER BY id DESC LIMIT 1"
            ).fetchone()[0])
        finally:
            connection.close()

    def _insert_asset(
        self, relative_path: str, sha256: str, *, status: str = "classified",
        taken_at: str | None = None,
    ) -> None:
        connection = sqlite3.connect(self.database)
        try:
            connection.execute(
                "INSERT INTO assets(source_id, relative_path, size_bytes, mtime_ns, sha256,"
                " extension, media_kind, classifier_supported, state, first_seen_at, last_seen_at,"
                " last_seen_run_id, classification_status) "
                "VALUES (?, ?, 1, 0, ?, ?, 'image', 1, 'active',"
                " '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z', ?, ?)",
                (self.source_id, relative_path, sha256, Path(relative_path).suffix.lower(),
                 self._run_id(), status),
            )
            if taken_at is not None:
                connection.execute(
                    "INSERT OR REPLACE INTO asset_metadata(source_id, sha256, status,"
                    " extractor_version, taken_at, extracted_at) VALUES (?, ?, 'ok', 1, ?,"
                    " '2026-01-01T00:00:00Z')",
                    (self.source_id, sha256, taken_at),
                )
            connection.commit()
        finally:
            connection.close()

    def test_date_counts_intersect_classification_and_hidden(self) -> None:
        done = "c" * 64
        self._insert_asset("done.jpg", done, taken_at="2018-03-03T00:00:00")
        connection = sqlite3.connect(self.database)
        try:
            connection.execute(
                "INSERT INTO organization_state(source_id, sha256, category, status, basis,"
                " updated_at) VALUES (?, ?, 'photo', 'done', 'manual', '2026-01-01T00:00:00Z')",
                (self.source_id, done),
            )
            connection.commit()
        finally:
            connection.close()
        categorized = self.store.list_dates("metadata", classification="categorized")
        self.assertEqual(
            {(e["year"], e["month"]): e["count"] for e in categorized["months"]},
            {("2018", "03"): 1},
        )
        pending = "d" * 64
        self._insert_asset("pending.jpg", pending, status="pending", taken_at="2017-07-07T00:00:00")
        hidden = self.store.list_dates("metadata", classification="all", hide_unanalyzed=True)
        hidden_months = {(e["year"], e["month"]): e["count"] for e in hidden["months"]}
        self.assertNotIn(("2017", "07"), hidden_months)
        shown = self.store.list_dates("metadata", classification="all")
        shown_months = {(e["year"], e["month"]): e["count"] for e in shown["months"]}
        self.assertEqual(shown_months[("2017", "07")], 1)


if __name__ == "__main__":
    unittest.main()
