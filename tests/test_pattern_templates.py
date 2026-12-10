"""Exercise template ranking, version invalidation and example limits."""

from contextlib import closing
import math
from pathlib import Path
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

    def test_prune_drops_near_duplicates_keeps_matches_and_restores(self):
        duplicates = self.add(0, .2, .4, .6, .8, 1)
        self.add(5, 10, 20, 35, 50, 70, 89)
        template = self.save(None, {"name": "重复", "positiveShas": duplicates})["id"]
        before = self.matched(template)
        removable = self.plan(template)
        self.assertTrue(removable)
        self.assertLessEqual(len(removable), len(duplicates) - 2)
        with closing(self.box.store.connect()) as db:
            pruned, removal = self.patterns.prune(db, self.source, template, removable)
        self.assertEqual(pruned["lastPrune"]["count"], len(removable))
        self.assertEqual(self.matched(template), before)
        with closing(self.box.store.connect()) as db:
            restored = self.patterns.restore_pruned(db, self.source, template, removal)
            self.assertEqual(restored["positiveShas"], duplicates)
            self.assertIsNone(restored["lastPrune"])
            with self.assertRaisesRegex(ValueError, "已经恢复过了"):
                self.patterns.restore_pruned(db, self.source, template, removal)
            with self.assertRaisesRegex(ValueError, "至少保留 2 张"):
                self.patterns.prune(db, self.source, template, duplicates[:5])

    def test_prune_keeps_the_example_that_holds_up_its_own_region(self):
        duplicates = self.add(0, .2, .4)
        lone, = self.add(60)
        self.add(57, 63, 30, 89)
        template = self.save(None, {"name": "两类", "positiveShas": [*duplicates, lone]})["id"]
        self.assertNotIn(lone, self.plan(template))

    def test_move_reports_overlapping_siblings_and_rejects_bad_targets(self):
        duplicates = self.add(0, .3, .6, .9)
        group = self.save(None, {"name": "组"})["id"]
        inside = self.save(None, {"name": "组内", "parentId": group, "positiveShas": duplicates[:2]})["id"]
        outside = self.save(None, {"name": "组外", "positiveShas": duplicates[2:]})["id"]
        with closing(self.box.store.connect()) as db:
            moved, previous = self.patterns.move(db, self.source, outside, group)
        self.assertEqual((moved["parentId"], previous), (group, None))
        with closing(self.connect()) as db:
            self.assertEqual([found["id"] for found in self.patterns.overlaps(db, self.source, outside)], [inside])
        with closing(self.box.store.connect()) as db:
            with self.assertRaisesRegex(ValueError, "不能把模板放进它自己里面"):
                self.patterns.move(db, self.source, group, inside)
            with self.assertRaisesRegex(ValueError, "有自己的例图"):
                self.patterns.move(db, self.source, group, self.template)
            back, _ = self.patterns.move(db, self.source, outside, None)
        self.assertIsNone(back["parentId"])

    def test_unclaimed_lists_group_near_misses_that_no_sibling_claims(self):
        claimed = self.add(0, .3, .6)
        near, = self.add(68)
        far, = self.add(120)
        group = self.save(None, {"name": "组"})["id"]
        self.save(None, {"name": "已有", "parentId": group, "positiveShas": claimed})
        fresh = self.save(None, {"name": "新的", "parentId": group})["id"]
        with closing(self.connect()) as db:
            db.execute("BEGIN")
            found = dict(self.patterns.unclaimed(db, self.source, "", fresh))
            alone = self.patterns.unclaimed(db, self.source, "", self.template)
        self.assertIn(near, found)
        self.assertNotIn(far, found)
        self.assertFalse(set(claimed) & found.keys())
        self.assertEqual(alone, [])

    def test_suggestions_heap_look_alikes_that_no_sibling_claims(self):
        claimed = self.add(0, .3, .6)
        heap = self.add(70, 70.5, 71, 71.5, 72)
        self.add(110)
        group = self.save(None, {"name": "组"})["id"]
        self.save(None, {"name": "已有", "parentId": group, "positiveShas": claimed})
        fresh = self.save(None, {"name": "新的", "parentId": group})["id"]
        with closing(self.connect()) as db:
            db.execute("BEGIN")
            found = self.patterns.suggestions(db, self.source, "", fresh)
        # The fixture's own picture at 90° sits close enough to join the same heap.
        self.assertEqual(len(found), 1)
        self.assertLessEqual(set(heap), set(found[0]["shas"]))
        self.assertFalse(set(claimed) & set(found[0]["shas"]))

    def test_clues_trust_reliable_words_even_when_few_examples_carry_them(self):
        positives = [f"p{n}" for n in range(10)]
        negatives = [f"n{n}" for n in range(10)]
        documents = {sha: {"common"} for sha in positives + negatives}
        for sha in positives[:3]:
            documents[sha] |= {"特征码"}          # a watermark only three in ten positives carry
        for sha in negatives[:4]:
            documents[sha] |= {"原神"}
        frequency = Counter({"特征码": 3, "原神": 4, "common": 20})
        clues = {clue["text"]: clue for clue in find_clues(documents, positives, negatives, frequency, 1000, {})}
        self.assertGreater(clues["特征码"]["weight"], 0)
        self.assertLess(clues["原神"]["weight"], 0)
        self.assertNotIn("common", clues)
        shas = ("has-mark", "no-mark", "other-game")
        corpus = {"has-mark": {"特征码"}, "no-mark": set(), "other-game": {"原神"}}
        bonus, sure = clue_effect(corpus, shas, list(clues.values()))
        self.assertGreater(bonus[0], 0)
        self.assertEqual(bonus[1], 0)          # missing the watermark costs nothing
        self.assertLess(bonus[2], 0)
        self.assertEqual(list(sure), [0, 0, 0])
        always = find_clues(documents, positives, negatives, frequency, 1000, {"特征码": "always"})
        _, sure = clue_effect(corpus, shas, always)
        self.assertEqual(list(sure), [1, 0, 0])

    def test_file_name_words_skip_capture_tool_words_and_keep_the_title(self):
        self.assertIn("鸣潮", name_terms("Capture/鸣潮   2025_07_03 22_16_31.png"))
        self.assertIn("oxygen not included", name_terms("Oxygen Not Included 2024_01_02 10_00_00.png"))
        for generic in ("スクリーンショット 2025-08-23 173027.png", "Screenshot_2021-11-07-17.jpg", "IMG_0715.JPG"):
            self.assertEqual(name_terms(generic) & {"screenshot", "スクリーンショット", "img"}, set())

    def test_reads_ocr_words_from_sidecars_missing_from_the_text_index(self):
        sha = self.b
        sidecar = Path(str(self.box.source) + ".ocr") / "iPad/other.jpg.ocr.json"
        sidecar.parent.mkdir(parents=True, exist_ok=True)
        sidecar.write_text(json.dumps({"lines": [{"text": "特征码:712943435"}]}), encoding="utf-8")
        with closing(self.box.store.connect()) as db, db:
            db.execute("""
                INSERT INTO specialized_analysis(source_id,sha256,model_id,model_revision,preprocessing_version,
                    provider,status,analyzed_at,analysis_kind,result_json)
                VALUES(?,?,'ocr','1',1,'fixture','succeeded',?,'text_safety_ocr',?)
            """, (self.source, sha, catalog.utc_now(), json.dumps({"ocrSidecar": {"relativePath": "iPad/other.jpg.ocr.json"}})))
        self.patterns.terms_path = Path(self.box.root) / "pattern-ocr-terms.json"
        self.patterns.fill_sidecar_terms(self.connect, self.source)
        with closing(self.connect()) as db:
            db.execute("BEGIN")
            corpus, _ = self.patterns._corpus(db, self.source, self.patterns.versions(db, self.source)[0])
        self.assertIn("特征码", corpus.terms[sha])

    def test_upgrades_v29_with_the_prune_history_table(self):
        with closing(self.box.store.connect()) as db, db:
            db.execute("DROP TABLE pattern_sample_removals")
            db.execute("PRAGMA user_version=29")
        db, _ = catalog.connect_database(str(self.box.database))
        with closing(db):
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], catalog.SCHEMA_VERSION)
            self.assertIsNotNone(db.execute(
                "SELECT 1 FROM sqlite_master WHERE name='pattern_sample_removals'").fetchone())

    def rank(self, space="all", scope="", connect=None):
        with closing(self.connect()) as db:
            db.execute("BEGIN")
            return self.patterns.ranked(db, self.source, scope, self.template, space, connect=connect)

    def test_upgrades_early_v28_and_keeps_manual_changes_incremental(self):
        with closing(self.box.store.connect()) as db, db:
            for event in ("INSERT", "UPDATE", "DELETE"):
                db.execute(f"DROP TRIGGER pattern_version_manual_privacy_state_manual_{event}")
            db.execute("DROP TABLE pattern_manual_changes")
            db.execute("ALTER TABLE pattern_source_versions DROP COLUMN manual")
            db.execute("PRAGMA user_version=28")
            db.execute("""
                CREATE TRIGGER pattern_version_manual_privacy_state_privacy_INSERT
                AFTER INSERT ON manual_privacy_state
                BEGIN
                    UPDATE pattern_source_versions SET privacy=privacy+1 WHERE source_id=NEW.source_id;
                END
            """)
            db.execute("UPDATE pattern_source_versions SET privacy=3 WHERE source_id=?", (self.source,))
        db, _ = catalog.connect_database(str(self.box.database))
        with closing(db), db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], catalog.SCHEMA_VERSION)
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

    def test_sorted_slices_match_direct_thresholds_and_scopes_share_one_corpus(self):
        with patch.object(self.patterns, "_build_corpus", wraps=self.patterns._build_corpus) as build:
            ranking, root_stamp = self.rank()
            scoped, scope_stamp = self.rank(scope="iPad")
        self.assertEqual(build.call_count, 1)
        self.assertEqual(root_stamp, scope_stamp)
        self.assertEqual([sha for sha, _ in scoped.items], [self.a, self.b])
        self.assertEqual(ranking.items, tuple(sorted(ranking.items, key=lambda row: (-row[1], row[0]))))
        with closing(self.connect()) as db:
            for threshold in (0, 0.4, ranking.items[1][1], 1):
                matched, _ = self.patterns.match(db, self.source, "", self.template, threshold)
                self.assertEqual(list(ranking.above(threshold)), matched)
                self.assertEqual(list(ranking.above(threshold)[0:1] + ranking.above(threshold)[1:]), matched)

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
        initial, _ = self.rank("mild")
        self.assertIn(self.b, dict(initial.items))
        with closing(self.box.store.connect()) as db, db:
            db.execute("""
                INSERT INTO specialized_analysis(source_id,sha256,model_id,model_revision,preprocessing_version,
                    provider,status,rating,analyzed_at,analysis_kind,result_json)
                VALUES(?,?,'blue-eye','1',1,'fixture','succeeded','explicit',?,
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
                self.assertEqual(self.box.app.pattern_cards([(self.b, .65)], "mild"), [])
                self.assertEqual(self.box.app.pattern_cards([(self.b, .65)], "all")[0]["visualRating"], "private")
            finally:
                resume.set()
                self.assertTrue(finished.wait(3))
        self.assertNotIn(self.b, dict(self.rank("mild", connect=self.connect)[0].items))

    def test_reuses_old_corpus_until_background_replacement_is_ready(self):
        initial, old_stamp = self.rank()
        started = threading.Event()
        ready = threading.Event()
        build_corpus = self.patterns._build_corpus

        def rebuild(db, source_id):
            started.set()
            if not ready.wait(5):
                raise RuntimeError("timed out waiting for the old ranking")
            return build_corpus(db, source_id)

        with closing(self.box.store.connect()) as db, db:
            semantic_index.upsert_embeddings(db, self.source, clipstral_index.MODEL_ID,
                                             [(self.d, [1, 0])], catalog.utc_now())
        after = threading.Event()
        refresh = self.patterns._refresh

        def complete(*args):
            try:
                refresh(*args)
            finally:
                after.set()

        with patch.object(self.patterns, "_build_corpus", side_effect=rebuild), patch.object(
            self.patterns, "_refresh", side_effect=complete,
        ):
            cached, stamp = self.rank(connect=self.connect)
            try:
                self.assertTrue(started.wait(3))
                self.assertEqual(stamp, old_stamp)
                self.assertIs(cached, initial)
                self.assertNotIn(self.d, dict(cached.items))
            finally:
                ready.set()
                self.assertTrue(after.wait(3))
        fresh, stamp = self.rank(connect=self.connect)
        self.assertNotEqual(old_stamp, stamp)
        self.assertIn(self.d, dict(fresh.items))

    def test_each_label_accepts_500_and_rejects_501(self):
        hashes = [f"{number:064x}" for number in range(1, 1003)]
        with closing(self.box.store.connect()) as db, db:
            now = catalog.utc_now()
            run_id = catalog.latest_asset_run(db, self.source, now)
            for sha in hashes:
                catalog.insert_asset(db, self.source, sha + ".jpg", sha, 1, 1, now, run_id)
            vector = np.array([1, 0], dtype="<f2").tobytes()
            db.executemany("""
                INSERT INTO asset_embeddings(source_id,sha256,model_id,dim,vector_f16,indexed_at)
                VALUES(?,?,?,2,?,?)
            """, [(self.source, sha, clipstral_index.MODEL_ID, vector, now) for sha in hashes])
        saved = self.save(self.template, {"positiveShas": hashes[:500], "negativeShas": hashes[500:1000]})
        self.assertEqual(len(saved["positiveShas"]), 500)
        self.assertEqual(len(saved["negativeShas"]), 500)
        for digest, tag in zip(hashes[1000:], ("positive", "negative")):
            with self.subTest(tag=tag), self.assertRaisesRegex(ValueError, "正例和负例各最多 500 张"):
                self.save(self.template, {"sample": {"sha256": digest, "label": tag}})
