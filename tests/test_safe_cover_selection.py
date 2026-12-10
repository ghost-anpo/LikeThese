from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "wsl"))

import catalog
import review_server


class SafeCoverSelectionTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.db, path = catalog.connect_database(str(Path(temporary.name) / "catalog.sqlite3"))
        self.addCleanup(self.db.close)
        self.db.execute("INSERT INTO sources VALUES (1, 'test', ?, '2026-01-01', NULL)", (temporary.name,))
        self.db.execute("INSERT INTO scan_runs(id, source_id, started_at, status) VALUES (1, 1, '2026-01-01', 'complete')")
        self.store = review_server.ReviewStore.__new__(review_server.ReviewStore)
        self.store.database_path = path
        self.store.source_identity = "test"

    def asset(
        self, number: int, score: float, *, blurry: bool = False, content_type: str = "photo",
        sensitivity: str = "normal", city: str = "横滨",
    ) -> str:
        sha = f"{number:064x}"
        self.db.execute(
            """INSERT INTO assets(
                source_id, relative_path, size_bytes, mtime_ns, sha256, extension, media_kind,
                classifier_supported, state, first_seen_at, last_seen_at, last_seen_run_id,
                classification_status, content_type, sensitivity
            ) VALUES (1, ?, 1, 0, ?, '.jpg', 'image', 1, 'active', 'now', 'now', 1, 'classified', ?, ?)""",
            (f"{number}.jpg", sha, content_type, sensitivity),
        )
        self.db.execute(
            """INSERT INTO asset_metadata(
                source_id, sha256, status, extractor_version, taken_at, gps_lat, gps_lon,
                country_name, admin1, city, location_label, extracted_at
            ) VALUES (1, ?, 'ok', 1, '2026-01-01T12:00:00', 35.4, 139.6, '日本', '神奈川', ?, ?, 'now')""",
            (sha, city, f"日本 · 神奈川 · {city}"),
        )
        self.analysis(sha, "aesthetic_quality", result={"aestheticScore": score, "isBlurry": blurry})
        return sha

    def analysis(
        self, sha: str, kind: str, *, rating: str | None = None, result: dict | None = None,
        date: str = "2026-01-01", status: str = "succeeded",
    ) -> None:
        self.db.execute(
            """INSERT INTO specialized_analysis(
                source_id, sha256, analysis_kind, model_id, model_revision, preprocessing_version,
                provider, status, rating, analyzed_at, result_json
            ) VALUES (1, ?, ?, ?, ?, 1, 'test', ?, ?, ?, ?)""",
            (sha, kind, kind, date, status, rating, date, json.dumps(result or {})),
        )

    def mark_private(self, sha: str) -> None:
        self.db.execute("INSERT INTO manual_privacy_state VALUES (1, ?, 'private_self', 'manual', 'now')", (sha,))

    def covers(self) -> dict:
        self.db.commit()
        place = self.store.list_places()["places"][0]
        event = self.store.list_events()["events"][0]
        counts = self.store.organization_counts()
        category = next(entry for entry in counts["categories"] if entry["key"] == "photo")
        return dict(place=place, country=place["countryCover"], region=place["regionCover"],
                    event=event, category=category, all=counts["allCover"])

    def assert_cover(self, cover: dict, sha: str, sensitive: bool) -> None:
        self.assertEqual(cover["coverSha256"], sha)
        self.assertIs(cover["coverSensitive"], sensitive)

    def test_every_safety_signal_beats_aesthetic_score(self) -> None:
        signals = [
            ("nsfw_image_classifier", None, {"nsfwScore": 0.35}),
            ("nsfw_blue_eye_classifier", "suggestive", {}),
            ("nsfw_blue_eye_classifier", "explicit", {}),
            ("wd_tagger", "questionable", {}),
            ("wd_tagger", "explicit", {}),
            ("vlm_safety_arbiter", "suggestive", {}),
            ("vlm_safety_arbiter", "explicit", {}),
        ]
        for number, (kind, rating, result) in enumerate(signals, 1):
            sha = self.asset(number, 9.0)
            self.analysis(sha, kind, rating=rating, result=result)
            if kind != "vlm_safety_arbiter":
                self.analysis(sha, "vlm_safety_arbiter", rating="safe")
        self.mark_private(self.asset(8, 9.0))
        self.asset(9, 9.0, sensitivity="private_sensitive")
        safe = self.asset(10, 2.0, blurry=True, sensitivity="unknown")
        self.analysis(safe, "nsfw_image_classifier", result={"nsfwScore": 0.3499})
        for group, cover in self.covers().items():
            with self.subTest(group=group):
                self.assert_cover(cover, safe, False)

    def test_photo_then_sharpness_then_aesthetic_score_then_sha(self) -> None:
        self.asset(1, 10.0, content_type="screenshot")
        self.asset(2, 9.0, blurry=True)
        self.asset(3, 2.0)
        self.asset(8, 6.0)
        best = self.asset(4, 6.0)
        for number in (5, 6, 7):
            self.asset(number, 1.0)
        for group, cover in self.covers().items():
            with self.subTest(group=group):
                self.assert_cover(cover, best, False)

    def test_unsafe_only_groups_flag_the_fallback(self) -> None:
        for number in range(1, 9):
            self.mark_private(self.asset(number, float(number)))
        for group, cover in self.covers().items():
            with self.subTest(group=group):
                self.assert_cover(cover, f"{8:064x}", True)

    def test_country_and_region_find_safe_cover_in_another_city(self) -> None:
        for number in range(1, 9):
            self.mark_private(self.asset(number, float(number)))
        safe = self.asset(9, 1.0, city="川崎")
        covers = self.covers()
        self.assert_cover(covers["place"], f"{8:064x}", True)
        for group in ("country", "region", "event", "category", "all"):
            with self.subTest(group=group):
                self.assert_cover(covers[group], safe, False)

    def test_latest_success_per_model_ignores_older_success_and_newer_error(self) -> None:
        best = self.asset(1, 9.0)
        for kind in ("nsfw_blue_eye_classifier", "wd_tagger", "vlm_safety_arbiter"):
            self.analysis(best, kind, rating="explicit")
            self.analysis(best, kind, rating="general" if kind == "wd_tagger" else "safe", date="2026-01-02")
            self.analysis(best, kind, rating="explicit", date="2026-01-03", status="error")
        self.analysis(best, "nsfw_image_classifier", result={"nsfwScore": 0.9})
        self.analysis(best, "nsfw_image_classifier", result={"nsfwScore": 0.1}, date="2026-01-02")
        self.analysis(best, "nsfw_image_classifier", result={"nsfwScore": 0.9}, date="2026-01-03", status="error")
        for number in range(2, 9):
            self.asset(number, 1.0)
        for group, cover in self.covers().items():
            with self.subTest(group=group):
                self.assert_cover(cover, best, False)


if __name__ == "__main__":
    unittest.main()
