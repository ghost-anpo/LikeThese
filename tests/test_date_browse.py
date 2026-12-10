from __future__ import annotations

import hashlib
import importlib.util
import json
import sqlite3
import sys
import tempfile
import time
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

    def test_year_month_counts_and_unknown(self) -> None:
        dates = self.store.list_dates("metadata")
        months = {(entry["year"], entry["month"]): entry["count"] for entry in dates["months"]}
        self.assertEqual(months[("2019", "01")], 2)  # jan2019 + dup-a (dup-b shares SHA)
        self.assertEqual(months[("2020", "12")], 1)
        self.assertEqual(dates["unknown"], 1)
        years = {entry["year"]: entry["count"] for entry in dates["years"]}
        self.assertEqual(years["2019"], 2)
        self.assertEqual(years["2020"], 1)

    def test_timezone_boundary_is_not_converted(self) -> None:
        # A late-December timestamp stays in December; no UTC shift is applied.
        dates = self.store.list_dates("metadata")
        self.assertIn(
            {"year": "2020", "month": "12", "count": 1},
            dates["months"],
        )
        self.assertNotIn({"year": "2021", "month": "01", "count": 1}, dates["months"])

    def test_gallery_date_filter_and_classification_intersection(self) -> None:
        jan = self.store.list_gallery(
            "all", "", "", "", "recent", 60, 0, classification="all",
            date_year="2019", date_month="01",
        )
        self.assertEqual(jan["total"], 2)
        unknown = self.store.list_gallery(
            "all", "", "", "", "recent", 60, 0, classification="all", date_unknown=True,
        )
        self.assertEqual(unknown["total"], 1)
        empty = self.store.list_gallery(
            "all", "", "", "", "recent", 60, 0, classification="all",
            date_year="1999", date_month="05",
        )
        self.assertEqual(empty["total"], 0)
        self.assertEqual(empty["items"], [])

    def test_cursor_has_no_duplicates_or_gaps_at_sort_ties(self) -> None:
        for index in range(6):
            self._insert_asset(f"tie-{index}.jpg", f"{index + 1:064x}", taken_at="2019-01-05T08:00:00")
        self._insert_asset("bad.jpg", "b" * 64, taken_at="2026-02-30T00:00:00")
        for sort in ("taken_desc", "taken_asc", "mtime_desc", "aesthetic_desc", "size_desc"):
            with self.subTest(sort=sort):
                all_items = self.store.list_gallery("all", "", "", "", sort, 200, 0)["items"]
                seen = []
                cursor = ""
                while True:
                    page = self.store.list_gallery("all", "", "", "", sort, 3, 0, cursor=cursor)
                    self.assertEqual(page["total"], len(all_items))
                    seen.extend(item["sha256"] for item in page["items"])
                    cursor = page["nextCursor"]
                    if not cursor:
                        break
                self.assertEqual(seen, [item["sha256"] for item in all_items])
                self.assertEqual(len(set(seen)), len(all_items))
                if sort.startswith("taken"):
                    self.assertEqual(set(seen[-2:]), {"b" * 64, digest(self.files["unknown.jpg"])})

    def test_cursor_rejects_changed_filter(self) -> None:
        page = self.store.list_gallery("all", "", "", "", "taken_desc", 1, 0)
        with self.assertRaises(ValueError):
            self.store.list_gallery("all", "", "", "jan", "taken_desc", 1, 0, cursor=page["nextCursor"])

    def test_month_counts_match_combined_gallery_filters_and_safe_covers(self) -> None:
        jan = digest(self.files["jan2019.jpg"])
        december = digest(self.files["dec2020.jpg"])
        self.store.save_privacy_decisions([jan], "nsfw")
        self.store.save_privacy_decisions([december], "normal")
        with sqlite3.connect(self.database) as connection:
            connection.execute("CREATE TABLE face_detections(source_id INTEGER, sha256 TEXT, cluster_id INTEGER)")
            cluster = 42
            for sha in (jan, december):
                connection.execute(
                    "INSERT INTO face_detections(source_id, sha256, cluster_id) VALUES (?, ?, ?)",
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

    def test_semantic_overview_and_drilldown_keep_the_same_ranking(self) -> None:
        store = self.store
        shas = [digest(self.files[name]) for name in ("jan2019.jpg", "dec2020.jpg", "unknown.jpg")]
        rank = [{"sha256": sha} for sha in shas]

        def semantic_search(query, limit, min_score, *, space, gallery_shas):
            self.assertEqual(query, "风景")
            return {"ready": True, "items": [item for item in rank if item["sha256"] in gallery_shas]}

        app = SimpleNamespace(store=store, semantic_search=semantic_search)
        query = {"classification": ["all"], "search": ["风景"], "searchMode": ["semantic"]}
        dates = review_server.ReviewApplication.browse_gallery(app, query, space="sfw", dates=True)
        self.assertEqual(dates["unknown"], 1)
        jan = review_server.ReviewApplication.browse_gallery(app, {
            **query, "dateYear": ["2019"], "dateMonth": ["01"],
        }, space="sfw")
        self.assertEqual(jan["total"], 1)
        self.assertEqual(jan["items"], rank[:1])
        next_page = review_server.ReviewApplication.browse_gallery(app, {
            **query, "pageSize": ["1"], "page": ["2"],
        }, space="sfw")
        self.assertEqual(next_page["items"], rank[1:2])
        self.assertEqual(next_page["nextOffset"], 2)

    def test_invalid_date_parts_are_rejected(self) -> None:
        with self.assertRaises(ValueError):
            self.store.list_gallery(
                "all", "", "", "", "recent", 60, 0, classification="all", date_month="13",
            )
        with self.assertRaises(ValueError):
            self.store.list_dates("exif")

    def test_file_mtime_source_is_labelled_and_counts_content(self) -> None:
        dates = self.store.list_dates("file-mtime")
        self.assertEqual(dates["source"], "file-mtime")
        self.assertTrue(any("文件修改时间" in note for note in dates["notes"]))
        self.assertEqual(sum(entry["count"] for entry in dates["months"]), 4)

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

    def test_date_counts_intersect_album_scope_with_duplicate_paths(self) -> None:
        duplicate = "a" * 64
        # Content lives at the root and inside ``album``; the representative
        # asset is the root one, so album scoping must match by content, not by
        # the min-id path.
        self._insert_asset("root-dup.jpg", duplicate, taken_at="2020-05-01T00:00:00")
        self._insert_asset("album/root-dup.jpg", duplicate)
        self._insert_asset("album/inside.jpg", "b" * 64, taken_at="2019-01-15T00:00:00")
        all_dates = self.store.list_dates("metadata", classification="all")
        all_months = {(e["year"], e["month"]): e["count"] for e in all_dates["months"]}
        self.assertEqual(all_months[("2020", "05")], 1)
        scoped = self.store.list_dates("metadata", album="album", classification="all")
        scoped_months = {(e["year"], e["month"]): e["count"] for e in scoped["months"]}
        self.assertEqual(scoped_months[("2019", "01")], 1)
        self.assertEqual(scoped_months[("2020", "05")], 1)
        self.assertNotIn(("2020", "12"), scoped_months)
        self.assertEqual(scoped["scope"]["album"], "album")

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

    def test_date_counts_intersect_main_category(self) -> None:
        document = "1a" + "0" * 62
        self._insert_asset("doc.jpg", document, taken_at="2016-02-02T00:00:00")
        connection = sqlite3.connect(self.database)
        try:
            connection.execute(
                "INSERT INTO organization_state(source_id, sha256, category, status, basis,"
                " updated_at) VALUES (?, ?, 'document', 'pending', 'manual',"
                " '2026-01-01T00:00:00Z')",
                (self.source_id, document),
            )
            connection.commit()
        finally:
            connection.close()
        report = self.store.list_dates("metadata", classification="all", category="document")
        self.assertEqual(
            {(e["year"], e["month"]): e["count"] for e in report["months"]},
            {("2016", "02"): 1},
        )
        self.assertEqual(report["scope"]["category"], "document")

    def test_organization_date_filter_intersects(self) -> None:
        result = self.store.list_organization(scope="all", date_year="2019", date_month="01")
        self.assertEqual(result["total"], 2)
        empty = self.store.list_organization(scope="all", date_year="1999")
        self.assertEqual(empty["total"], 0)
        unknown = self.store.list_organization(scope="all", date_unknown=True)
        self.assertEqual(unknown["total"], 1)

    def test_blank_and_invalid_taken_at_are_unknown(self) -> None:
        self._insert_asset("blank.jpg", "e" * 64, taken_at="   ")
        self._insert_asset("invalid.jpg", "f" * 64, taken_at="not-a-date")
        dates = self.store.list_dates("metadata", classification="all")
        self.assertEqual(dates["unknown"], 3)
        self.assertTrue(all(entry["year"] for entry in dates["months"]))
        gallery_unknown = self.store.list_gallery(
            "all", "", "", "", "recent", 60, 0, classification="all", date_unknown=True,
        )
        self.assertEqual(gallery_unknown["total"], 3)

    def test_ten_thousand_content_dates_are_bounded(self) -> None:
        run_id = self._run_id()
        connection = sqlite3.connect(self.database)
        try:
            assets = []
            metadata = []
            for index in range(10000):
                sha = f"{index:064x}"
                year = 1990 + (index % 30)
                month = (index % 12) + 1
                assets.append((
                    self.source_id, f"bulk/{index:05d}.jpg", 1, 0, sha, ".jpg", "image", 1,
                    "active", "2026-01-01T00:00:00Z", "2026-01-01T00:00:00Z", run_id, "classified",
                ))
                metadata.append((
                    self.source_id, sha, "ok", 1, f"{year:04d}-{month:02d}-15T10:00:00",
                    "2026-01-01T00:00:00Z",
                ))
            connection.executemany(
                "INSERT INTO assets(source_id, relative_path, size_bytes, mtime_ns, sha256,"
                " extension, media_kind, classifier_supported, state, first_seen_at, last_seen_at,"
                " last_seen_run_id, classification_status) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", assets,
            )
            connection.executemany(
                "INSERT INTO asset_metadata(source_id, sha256, status, extractor_version, taken_at,"
                " extracted_at) VALUES (?, ?, ?, ?, ?, ?)", metadata,
            )
            connection.commit()
        finally:
            connection.close()
        statements: list[str] = []
        real_connect = review_server.ReviewStore.connect

        def traced(store_self: object) -> sqlite3.Connection:
            connection = real_connect(store_self)
            connection.set_trace_callback(lambda sql: statements.append(sql))
            return connection

        with mock.patch.object(review_server.ReviewStore, "connect", traced):
            started = time.perf_counter()
            dates = self.store.list_dates("metadata", classification="all")
            elapsed = time.perf_counter() - started
        total = sum(entry["count"] for entry in dates["months"]) + dates["unknown"]
        self.assertEqual(total, 10004)
        self.assertLessEqual(len(statements), 6)
        self.assertLess(elapsed, 3.0)


if __name__ == "__main__":
    unittest.main()
