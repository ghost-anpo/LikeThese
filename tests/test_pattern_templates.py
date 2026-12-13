"""Exercise template ranking, version invalidation and example limits."""

from contextlib import closing
import math
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import patch

import numpy as np

from test_library_transfers import Sandbox
import catalog
import json
from collections import Counter
from pattern_templates import clue_effect, find_clues, name_terms
import clipstral_index
import semantic_index


class PatternRankingTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="pattern-ranking-test-")
        self.addCleanup(temporary.cleanup)
        self.box = Sandbox(Path(temporary.name), [
            ("iPad/positive.jpg", b"positive"),
            ("iPad/other.jpg", b"other"),
            ("root.jpg", b"root"),
            ("iPad/new.jpg", b"new"),
        ])
        self.source = self.box.from_id
        self.a, self.b, self.c, self.d = (self.box.sha(path) for path in (
            "iPad/positive.jpg", "iPad/other.jpg", "root.jpg", "iPad/new.jpg"
        ))
        self.patterns = self.box.app.patterns
        self.connect = self.box.store.connect_readonly
        with closing(self.box.store.connect()) as db, db:
            semantic_index.upsert_embeddings(db, self.source, clipstral_index.MODEL_ID,
                                             [(self.a, [1, 0]), (self.b, [.8, .6]), (self.c, [0, 1])],
                                             catalog.utc_now())
        self.template = self.save(None, {"name": "样例", "positiveShas": [self.a]})["id"]

    def save(self, template, fields):
        with closing(self.box.store.connect()) as db:
            return self.patterns.save(db, self.source, template, fields)

    def add(self, *degrees):
        """Add active assets whose two-dimensional vectors point at the given angles."""
        start = getattr(self, "next_digest", 5000)
        self.next_digest = start + len(degrees)
        hashes = [f"{number:064x}" for number in range(start, self.next_digest)]
        with closing(self.box.store.connect()) as db, db:
            now = catalog.utc_now()
            run_id = catalog.latest_asset_run(db, self.source, now)
            for sha, degree in zip(hashes, degrees):
                catalog.insert_asset(db, self.source, sha + ".jpg", sha, 1, 1, now, run_id)
                angle = math.radians(degree)
                vector = np.array([math.cos(angle), math.sin(angle)], dtype="<f2").tobytes()
                db.execute("""
                    INSERT INTO asset_embeddings(source_id,sha256,model_id,dim,vector_f16,indexed_at)
                    VALUES(?,?,?,2,?,?)
                """, (self.source, sha, clipstral_index.MODEL_ID, vector, now))
        return hashes

    def matched(self, template):
        with closing(self.connect()) as db:
            return {sha for sha, _ in self.patterns.match(db, self.source, "", template)[0]}

    def plan(self, template):
        with closing(self.connect()) as db:
            return [pair["sha256"] for pair in self.patterns.prune_plan(db, self.source, template)["removable"]]

    def rank(self, space="all", scope="", connect=None):
        with closing(self.connect()) as db:
            db.execute("BEGIN")
            return self.patterns.ranked(db, self.source, scope, self.template, space, connect=connect)

    def test_duplicate_name_preserves_smart_collection(self):
        album = self.box.store.save_smart_collection({"name": "风景", "queryText": "山"})["collection"]
        with self.assertRaises(ValueError):
            self.box.store.save_smart_collection({"name": "风景", "queryText": "海"})
        self.assertEqual(self.box.store.get_smart_collection(str(album["id"])), album)

    def test_manual_changes_incremental(self):
        with closing(self.box.store.connect()) as db, db:
            db.execute("UPDATE pattern_source_versions SET privacy=3 WHERE source_id=?", (self.source,))
            db.execute("""
                INSERT INTO manual_privacy_state(source_id,sha256,tag,basis,updated_at)
                VALUES(?,?,'nsfw','manual',?)
            """, (self.source, self.b, catalog.utc_now()))
            self.assertEqual(db.execute("""
                SELECT privacy,manual FROM pattern_source_versions WHERE source_id=?
            """, (self.source,)).fetchone()[:], (3, 1))
            self.assertEqual(db.execute("""
                SELECT digest,version FROM pattern_manual_changes WHERE source_id=?
            """, (self.source,)).fetchone()[:], (self.b, 1))
        self.assertNotIn(self.b, dict(self.rank("mild")[0].items))

    def test_diagnosis_omits_private_examples_even_when_they_are_pinned(self):
        a, b, c, d, hidden = self.add(0, 5, 90, 95, 10)
        self.box.store.save_privacy_decisions([a, b, c, d], "normal")
        self.box.store.save_privacy_decisions([hidden], "nsfw")
        self.save(self.template, {"positiveShas": [a, b, hidden], "negativeShas": [c, d]})
        with closing(self.connect()) as db:
            report = self.patterns.diagnose(db, self.source, self.template)
        self.assertEqual({item["sha256"] for item in report["examples"]}, {a, b, c, d})

    def test_batch_labels_respect_visibility_and_undo_preserves_other_examples(self):
        with closing(self.box.store.connect()) as db, db:
            def label(hashes, undo=None):
                return self.patterns.label_batch(db, self.source, self.template, hashes, "negative",
                                                 "", "safe", True, undo)

            db.execute("""
                INSERT INTO manual_privacy_state(source_id,sha256,tag,basis,updated_at)
                VALUES(?,?,'nsfw','manual',?)
            """, (self.source, self.c, catalog.utc_now()))
            db.commit()
            with self.assertRaises(ValueError):
                label([self.b, self.c])
            with self.assertRaises(ValueError):
                self.patterns.from_selection(db, self.source, "mixed", [self.b, self.c], "", "safe", True)
            created = self.patterns.from_selection(db, self.source, "subset", [self.b], "", "safe", True)
            self.assertEqual(created["positiveShas"], [self.b])
            added = label([self.b])
            self.assertEqual(added["negativeShas"], [self.b])
            restored = label([self.b], added["updatedAt"])
            self.assertEqual(restored["positiveShas"], [self.a])
            self.assertEqual(restored["negativeShas"], [])

    def test_private_results_keep_safe_examples_without_exposing_private_examples_in_safe_view(self):
        self.save(self.template, {"sample": {"sha256": self.b, "label": "positive"}})
        with closing(self.box.store.connect()) as db, db:
            db.execute("""
                INSERT INTO manual_privacy_state(source_id,sha256,tag,basis,updated_at)
                VALUES(?,?,'nsfw','manual',?)
            """, (self.source, self.b, catalog.utc_now()))
        samples = self.box.app.pattern_samples
        self.assertEqual({item["sha256"]: item["visualRating"] for item in samples(self.template, "private")},
                         {self.a: "safe", self.b: "private"})
        self.assertEqual([item["sha256"] for item in samples(self.template, "safe")], [self.a])
        with self.assertRaisesRegex(ValueError, "可见范围"):
            self.box.app.pattern_action(self.template, "prune", {"rating": "safe", "sha256s": [self.b]})
        self.assertCountEqual([item["sha256"] for item in samples(self.template, "all")], [self.a, self.b])
        self.assertEqual(set(dict(self.rank("private")[0].items)), {self.b})

        other = self.save(None, {"name": "另一条件", "positiveShas": [self.b], "negativeShas": [self.a]})["id"]
        query = {"patternId": [str(self.template)], "withinPatternId": [str(other)],
                 "classification": ["all"], "overview": ["1"], "rating": ["private"]}
        self.assertEqual(self.box.app.browse_gallery(query, space="private")["sha256s"], [self.b])
        query["rating"] = ["safe"]
        self.assertEqual(self.box.app.browse_gallery(query, space="safe")["sha256s"], [])

        # Both children explicitly include the same private image. The parent must
        # deduplicate it and never let it through a safe intersection.
        parent = self.save(None, {"name": "分组"})["id"]
        self.save(self.template, {"parentId": parent})
        self.save(other, {"parentId": parent})
        # A parent can learn the same positive without duplicating its children.
        self.save(parent, {"positiveShas": [self.b]})
        query["patternId"] = [str(parent)]
        safe = self.box.app.browse_gallery(query, space="safe")["sha256s"]
        self.assertNotIn(self.b, safe)
        self.assertNotIn(self.a, safe)  # explicitly excluded by the second condition
        query["rating"] = ["private"]
        self.assertEqual(self.box.app.browse_gallery(query, space="private")["sha256s"], [self.b])
        with closing(self.connect()) as db:
            matches, _ = self.patterns.match(db, self.source, "", parent, space="private")
            self.assertEqual([sha for sha, _ in matches], [self.b])

    def test_live_pair_is_counted_once_and_separate_private_clip_remains_discoverable(self):
        with closing(self.box.store.connect()) as db, db:
            def matches(space):
                return dict(self.patterns.match(db, self.source, "", self.template, .01, space)[0])

            self.assertIn(self.b, matches("safe"))
            db.execute("INSERT INTO live_photo_pairs VALUES (?, ?, ?, 'now')", (self.source, self.a, self.b))
            self.assertNotIn(self.b, matches("safe"))
            self.assertIn(self.a, matches("safe"))
            db.execute("""
                INSERT INTO manual_privacy_state(source_id,sha256,tag,basis,updated_at)
                VALUES(?,?,'nsfw','manual',?)
            """, (self.source, self.b, catalog.utc_now()))
            self.assertIn(self.b, matches("private"))
            self.assertNotIn(self.b, matches("safe"))

    def test_combination_keeps_visibility_and_requires_evidence_for_exclusion(self):
        # b overlaps across two albums. c is private and d has no vector.
        self.save(self.template, {"positiveShas": [self.a, self.b], "negativeShas": [self.c]})
        other = self.save(None, {"name": "另一组", "positiveShas": [self.b, self.c], "negativeShas": [self.a]})["id"]
        with closing(self.box.store.connect()) as db, db:
            db.execute("INSERT INTO manual_privacy_state(source_id,sha256,tag,basis,updated_at) VALUES(?,?,'nsfw','manual',?)",
                       (self.source, self.c, catalog.utc_now()))
            for sha, kind in ((self.a, "photo"), (self.b, "screenshot")):
                db.execute("UPDATE assets SET content_type=? WHERE source_id=? AND sha256=?", (kind, self.source, sha))

        def included(**params):
            query = {"classification": ["all"], "overview": ["1"], "rating": ["safe"],
                     "patternId": [str(self.template)], **{key: [str(value)] for key, value in params.items()}}
            return self.box.app.browse_gallery(query, space="safe")["sha256s"]

        self.assertCountEqual(included(withinPatternId=other, patternMode="any"), [self.a, self.b])
        self.assertEqual(included(withinPatternId=other), [self.b])
        self.assertEqual(included(excludePatternId=other), [self.a])
        self.assertEqual(included(withinPatternId=other, patternMode="any", omitScreenshots=1), [self.a])
        self.assertEqual(included(withinPatternId=other, excludePatternId=other), [])

        saved = self.box.store.save_smart_collection({"name": "保留照片", "combination": {
            "patternId": str(self.template), "withinPatternId": str(other), "patternMode": "any",
            "type": "no-screenshot"}})["collection"]
        draft = self.box.store.list_smart_collections()["collections"][0]["combination"]
        self.assertEqual((draft["pattern"], draft["withinPattern"]), (str(self.template), str(other)))
        self.assertEqual(included(patternId="", collectionId=saved["id"]), [self.a])
        self.assertEqual(included(patternId="", collectionId=saved["id"], contentType="screenshot"), [])
        with closing(self.box.store.connect()) as db, db:
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("DELETE FROM pattern_templates WHERE id=?", (other,))

    def test_collection_corrections_survive_upgrade_and_respect_privacy(self):
        album = self.box.store.save_smart_collection({"name": "纠错", "combination": {
            "patternId": str(self.template), "patternMode": "all", "type": "photo"}})["collection"]
        cid = album["id"]
        with closing(self.box.store.connect()) as db, db:
            db.execute("INSERT INTO manual_privacy_state(source_id,sha256,tag,basis,updated_at) VALUES(?,?,'nsfw','manual',?)",
                       (self.source, self.c, catalog.utc_now()))
            db.execute("UPDATE assets SET content_type='photo' WHERE source_id=? AND sha256=?", (self.source, self.a))
        query = {"collectionId": [str(cid)], "overview": ["1"], "classification": ["all"], "rating": ["safe"]}
        change = self.box.store.correct_collection
        change(cid, {"mode": "include", "sha256s": [self.c, self.d]})
        change(cid, {"mode": "exclude", "sha256s": [self.a]})
        self.assertEqual(self.box.app.browse_gallery(query, space="safe")["sha256s"], [self.d])
        self.assertEqual(self.box.app.collection_covers([cid])[cid]["coverSha256"], self.d)
        with closing(self.box.store.connect()) as db, db:
            db.execute("INSERT INTO manual_privacy_state(source_id,sha256,tag,basis,updated_at) VALUES(?,?,'nsfw','manual',?)",
                       (self.source, self.d, catalog.utc_now()))
        self.assertEqual(self.box.app.collection_covers([cid], cached_only=True), {})
        change(cid, {"mode": "auto", "sha256s": [self.a, self.c, self.d]})
        self.assertEqual(self.box.app.browse_gallery(query, space="safe")["sha256s"], [self.a])

    def test_parent_discovery_omits_claimed_and_private_candidates(self):
        group = self.save(None, {"name": "风景"})["id"]
        self.save(self.template, {"parentId": group, "threshold": 0.99})
        hidden, = self.add(30)
        with closing(self.box.store.connect()) as db, db:
            db.execute("INSERT INTO manual_privacy_state(source_id,sha256,tag,basis,updated_at) VALUES(?,?,'nsfw','manual',?)",
                       (self.source, hidden, catalog.utc_now()))
        def candidates(space):
            result = self.box.app.pattern_group(group, "unclaimed", space, 0, 120)
            return {item["sha256"] for item in result["items"]}
        self.assertIn(hidden, candidates("all"))
        visible = candidates("safe")
        self.assertIn(self.b, visible)
        self.assertFalse({self.a, hidden} & visible)

    def test_sample_and_privacy_mutations_invalidate_rankings(self):
        initial, stamp = self.rank("mild")
        self.assertIs(initial, self.rank("mild")[0])
        with closing(self.box.store.connect()) as db, db:
            db.execute("""
                INSERT INTO manual_privacy_state(source_id,sha256,tag,basis,updated_at)
                VALUES(?,?,'nsfw','manual',?)
            """, (self.source, self.b, catalog.utc_now()))
        with patch.object(self.patterns, "_visibility_rows", wraps=self.patterns._visibility_rows) as rebuild:
            private, same_stamp = self.rank("mild")
        self.assertEqual(rebuild.call_count, 1)
        self.assertEqual(rebuild.call_args.args[2], [self.b])
        self.assertEqual(stamp, same_stamp)
        self.assertIn(self.b, dict(initial.items))
        self.assertNotIn(self.b, dict(private.items))
        self.assertIs(private, self.rank("mild")[0])
        self.save(self.template, {"sample": {"sha256": self.c, "label": "positive"}})
        changed, same_stamp = self.rank("mild")
        self.assertEqual(stamp, same_stamp)
        self.assertEqual(dict(changed.items)[self.c], 1)
        self.assertIsNot(changed, private)

    def test_background_ratings_keep_old_membership_but_cards_read_live_privacy(self):
        self.enterContext(patch("plugins._data_directory", return_value=self.box.database.parent))
        self.enterContext(patch("plugins.installed", return_value=True))
        self.save(self.template, {"sample": {"sha256": self.b, "label": "positive"}})
        initial, _ = self.rank("mild")
        self.assertIn(self.b, dict(initial.items))
        with closing(self.box.store.connect()) as db, db:
            db.execute("""
                INSERT INTO specialized_analysis(source_id,sha256,model_id,model_revision,preprocessing_version,
                    provider,status,rating,analyzed_at,analysis_kind,result_json)
                VALUES(?,?,'pp1618/Blue-Eye','1',1,'fixture','succeeded','explicit',?,
                       'nsfw_blue_eye_classifier','{}')
            """, (self.source, self.b, catalog.utc_now()))
        original = self.patterns._refresh_visibility
        started = threading.Event()
        resume = threading.Event()
        finished = threading.Event()

        def delayed(*args):
            try:
                started.set()
                if not resume.wait(5):
                    raise RuntimeError("timed out waiting for the old visibility")
                original(*args)
            finally:
                finished.set()

        with patch.object(self.patterns, "_refresh_visibility", side_effect=delayed):
            previous, _ = self.rank("mild", connect=self.connect)
            try:
                self.assertTrue(started.wait(3))
                self.assertIs(previous, initial)
                self.assertEqual([item["sha256"] for item in self.box.app.pattern_samples(self.template, "mild")],
                                 [self.a])
                self.assertEqual(self.box.app.pattern_cards([(self.b, .65)], "mild"), [])
                self.assertEqual(self.box.app.pattern_cards([(self.b, .65)], "all")[0]["visualRating"], "private")
            finally:
                resume.set()
                self.assertTrue(finished.wait(3))
        self.assertNotIn(self.b, dict(self.rank("mild", connect=self.connect)[0].items))
