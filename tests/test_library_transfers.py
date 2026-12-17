"""Verify transfer journaling, evidence and filesystem behavior on disposable libraries."""

from contextlib import closing, redirect_stdout
from io import StringIO
import json
from pathlib import Path
import shutil
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "wsl"))

import asset_purge
import catalog
import clipstral_index
from library_transfers import CARRY_TABLES, SKIP_TABLES, LibraryTransfers
from review_server import ReviewApplication
import semantic_index


class Sandbox:
    def __init__(self, directory, source_files, target_files=()):
        self.root = directory
        self.source = directory / "Main"
        self.target = directory / "Rhythm"
        self.source.mkdir()
        self.target.mkdir()
        for relative, content in source_files:
            self.write(self.source / relative, content)
        for relative, content in target_files:
            self.write(self.target / relative, content)
        self.database = directory / "catalog.sqlite3"
        self.scan(self.source, "main")
        self.app = ReviewApplication({
            "port": 0, "token": "disposable-transfer-token" * 2, "database": str(self.database),
            "sourceIdentity": "main", "taxonomyPath": str(ROOT / "config/taxonomy.json"),
            "runtimeRoot": str(directory / "runtime"), "previewRoot": str(directory / "preview"),
            "trashRoot": str(directory / "trash"), "ocrIndexPath": str(directory / "ocr.sqlite3"),
            "hqCacheRoot": str(directory / "hq"), "windowsEntry": "unused.ps1", "wslHome": "/home/test",
        })
        self.store = self.app.store
        self.engine = self.app.transfers
        with closing(self.store.connect_readonly()) as db:
            self.from_id = self.store.source_id(db)
        self.to_id, _ = self.app.libraries.register(str(self.target), "Rhythm", self.app.trash.root())
        self.to_identity = self.app.libraries.get(self.to_id)["identity"]

    @staticmethod
    def write(path, content):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)

    def scan(self, root, identity):
        with redirect_stdout(StringIO()):
            return catalog.command_scan(SimpleNamespace(
                source=str(root), source_identity=identity, database=str(self.database), limit=0,
            ))

    def sha(self, relative):
        return catalog.hash_file(self.source / relative)

    def plan(self, *relative, **kwargs):
        return self.engine.plan(self.from_id, self.to_id, [self.sha(path) for path in relative], **kwargs)

    def rows(self, sql, values=()):
        with closing(self.store.connect_readonly()) as db:
            return [tuple(row) for row in db.execute(sql, values)]

    def state(self):
        return {
            "assets": self.rows("SELECT source_id, relative_path, sha256, state, summary FROM assets ORDER BY 1,2"),
            "items": self.rows("SELECT sha256, status, target_action, error FROM library_transfer_items ORDER BY 1"),
            "trash": self.rows("SELECT source_id, sha256, original_relative_path, state FROM trash_items ORDER BY 3"),
            "moved": self.rows("SELECT from_source_id, sha256 FROM transferred_contents ORDER BY 1,2"),
            "notes": self.rows("SELECT source_id, sha256, note FROM memory_notes ORDER BY 1,2"),
            "ocr": self.rows("SELECT source_id, sha256, result_json FROM specialized_analysis ORDER BY 1,2"),
            "files": [(folder.name, path.relative_to(folder).as_posix(), path.read_bytes())
                      for folder in (self.source, self.target, Path(str(self.target) + ".ocr"))
                      for path in sorted(folder.rglob("*")) if path.is_file()],
        }


class StoppedProcess(RuntimeError):
    pass


class LibraryTransferTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="library-transfer-test-")
        self.addCleanup(self.tmp.cleanup)
        # Resolve only the fixture root. On macOS /var itself is a symlink.
        self.root = Path(self.tmp.name).resolve()

    def sandbox(self, name, source, target=()):
        root = self.root / name
        root.mkdir()
        return Sandbox(root, source, target)

    def test_reuse_copy_conflict_and_all_source_paths(self):
        box = self.sandbox("normal",
                           [("iPad/reuse.png", b"reuse"), ("again/reuse.png", b"reuse"),
                            ("iPad/copy.png", b"copy"), ("iPad/blocked.png", b"blocked")],
                           [("Arcaea/reuse.png", b"reuse"), ("Arcaea/blocked.png", b"other")])
        planned = box.plan("iPad/reuse.png", "iPad/copy.png", "iPad/blocked.png",
                           to_scope="Arcaea", placement="flat")
        self.assertEqual(planned["actions"], {"reuse": 1, "copy": 1, "conflict": 1})
        self.assertEqual(planned["duplicates"], 1)
        moved = box.engine.run(planned["id"], box.from_id)
        self.assertEqual(moved["states"], {"done": 2, "failed": 1})
        self.assertEqual([(row[0], row[1]) for row in box.rows(
            "SELECT original_relative_path,reason FROM trash_items ORDER BY 1"
        )], [(p, "已移到 Rhythm / Arcaea") for p in ["again/reuse.png", "iPad/copy.png", "iPad/reuse.png"]])
        self.assertEqual((box.target / "Arcaea/copy.png").read_bytes(), b"copy")
        self.assertEqual((box.target / "Arcaea/blocked.png").read_bytes(), b"other")
        self.assertEqual((box.source / "iPad/blocked.png").read_bytes(), b"blocked")

    def test_scoped_move_keeps_identical_sibling_file(self):
        box = self.sandbox("scoped", [("iPhone/a.png", b"same"), ("iPad/a.png", b"same")])
        plan = box.plan("iPhone/a.png", from_scope="iPhone", placement="flat")
        self.assertEqual(plan["duplicates"], 0)
        moved = box.engine.run(plan["id"], box.from_id, scope="iPhone")
        self.assertEqual(moved["states"], {"done": 1})
        self.assertEqual((box.source / "iPad/a.png").read_bytes(), b"same")
        self.assertFalse((box.source / "iPhone/a.png").exists())
        self.assertEqual((box.target / "a.png").read_bytes(), b"same")

    def test_legacy_link_cannot_be_target_and_its_index_is_retained(self):
        box = self.sandbox("legacy", [("iPad/x.png", b"x")])
        sha = box.sha("iPad/x.png")
        box.scan(box.source / "iPad", "old-ipad")
        old = box.rows("SELECT id FROM sources WHERE identity='old-ipad'")[0][0]
        with closing(box.store.connect()) as db, db:
            db.execute("INSERT INTO library_scope_aliases VALUES(?,?,'iPad')", (old, box.from_id))
        with self.assertRaisesRegex(ValueError, "另一个已注册的图库"):
            box.engine.plan(box.from_id, old, [sha])
        before = box.rows("SELECT * FROM assets WHERE source_id=?", (old,))
        batch = box.plan("iPad/x.png", from_scope="iPad")
        box.engine.run(batch["id"], box.from_id)
        self.assertEqual(box.rows("SELECT * FROM assets WHERE source_id=?", (old,)), before)

    def test_flat_batch_collision_skip_and_suffix(self):
        for mode in ("skip", "suffix"):
            with self.subTest(mode=mode):
                box = self.sandbox(mode, [("a/x.png", b"a"), ("b/x.png", b"b")])
                sha = box.sha("b/x.png")
                planned = box.plan("a/x.png", "b/x.png", placement="flat", conflict_mode=mode)
                moved = box.engine.run(planned["id"], box.from_id)
                self.assertEqual((box.target / "x.png").read_bytes(), b"a")
                if mode == "skip":
                    self.assertEqual(moved["states"], {"done": 1, "failed": 1})
                    self.assertEqual((box.source / "b/x.png").read_bytes(), b"b")
                else:
                    self.assertEqual(moved["states"], {"done": 2})
                    self.assertEqual((box.target / f"x-{sha[:8]}.png").read_bytes(), b"b")

    def test_undo_preserves_target_when_restored_source_is_gone(self):
        box = self.sandbox("restore-again", [("one.png", b"one")], [])
        batch = box.plan("one.png")
        box.engine.run(batch["id"], box.from_id)
        entry, = box.rows("SELECT id FROM trash_items WHERE source_id=?", (box.from_id,))
        box.app.trash.change(box.from_id, [entry[0]], "restoring")
        (box.source / "one.png").rename(box.source / "elsewhere.png")
        with self.assertRaises(ValueError):
            box.engine.revert(batch["id"], box.from_id)
        self.assertEqual((box.target / "one.png").read_bytes(), b"one")

    def test_one_or_entire_batch_undo_with_original_or_empty_trash(self):
        box = self.sandbox("undo", [("one.png", b"one"), ("a/two.png", b"two"), ("b/two.png", b"two")],
                           [("one.png", b"one")])
        box.scan(box.target, box.to_identity)
        batch = box.plan("one.png", "a/two.png")
        box.engine.run(batch["id"], box.from_id)
        result = box.engine.revert(batch["id"], box.from_id, batch["items"][0]["id"])
        self.assertEqual(result["states"], {"done": 1, "reverted": 1})
        self.assertEqual((box.source / "one.png").read_bytes(), b"one")
        self.assertEqual((box.target / "one.png").read_bytes(), b"one")
        snapshot = box.app.trash.list(box.from_id)["emptySnapshot"]
        box.app.trash.change(box.from_id, None, "emptying", empty_snapshot=snapshot)
        result = box.engine.revert(batch["id"], box.from_id)
        self.assertEqual(result["status"], "reverted")
        self.assertEqual(result["states"], {"reverted": 2})
        self.assertEqual((box.source / "a/two.png").read_bytes(), b"two")
        self.assertEqual((box.source / "b/two.png").read_bytes(), b"two")
        self.assertFalse((box.target / "a/two.png").exists())
        self.assertEqual(box.rows("SELECT relative_path FROM assets WHERE source_id=?", (box.to_id,)), [("one.png",)])
        self.assertEqual(box.rows("SELECT * FROM transferred_contents"), [])
        self.assertEqual(box.engine.revert(batch["id"], box.from_id)["status"], "reverted")

    def _seed_analysis(self, box, sha):
        with closing(box.store.connect()) as db, db:
            now = catalog.utc_now()
            db.execute("""
                UPDATE assets SET classification_status='classified', classification_schema_version=?,
                    preprocessing_version=1, content_type='game', summary='source analysis'
                WHERE source_id=? AND sha256=?
            """, (catalog.CLASSIFICATION_SCHEMA_VERSION, box.from_id, sha))
            db.execute("INSERT INTO memory_notes(source_id,sha256,note,created_at,updated_at) VALUES(?,?,?,?,?)",
                       (box.from_id, sha, "source note", now, now))
            db.execute("INSERT INTO asset_ocr_text VALUES(?,?,?,?,?,?)", (box.from_id, sha, "score", 5, "test", now))
            db.execute("""INSERT INTO specialized_analysis(source_id,sha256,model_id,model_revision,preprocessing_version,
                        provider,status,analyzed_at,analysis_kind,result_json)
                        VALUES(?,?,'test-ocr','1',1,'fixture','succeeded',?,'text_safety_ocr',?)""",
                       (box.from_id, sha, now, json.dumps({"ocrSidecar": {"relativePath": "iPad/x.png.ocr.json"}})))
            semantic_index.upsert_embeddings(db, box.from_id, clipstral_index.MODEL_ID, [(sha, [1, 0])], now)
        box.write(Path(str(box.source) + ".ocr") / "iPad/x.png.ocr.json",
                  json.dumps({"sha256": sha, "lines": [{"text": "score"}]}).encode())

    def test_retry_ocr_failure_preserves_copy_ownership_and_undo(self):
        box = self.sandbox("retry", [("iPad/x.png", b"a")])
        sha = box.sha("iPad/x.png")
        self._seed_analysis(box, sha)
        plan = box.plan("iPad/x.png", placement="flat")
        sidecar = Path(str(box.source) + ".ocr") / "iPad/x.png.ocr.json"
        saved = sidecar.read_bytes()
        sidecar.unlink()
        with self.assertLogs("library_transfers", level="WARNING"):
            failed = box.engine.run(plan["id"], box.from_id)
        self.assertEqual(failed["states"], {"failed": 1})
        self.assertEqual((box.source / "iPad/x.png").read_bytes(), b"a")
        self.assertFalse(box.rows("SELECT id FROM assets WHERE source_id=?", (box.to_id,)))
        box.write(sidecar, saved)
        with closing(box.store.connect()) as db, db:
            db.execute("""INSERT INTO specialized_analysis(source_id,sha256,model_id,model_revision,
                        preprocessing_version,provider,status,analyzed_at,analysis_kind,result_json)
                        VALUES(?,?,'test-ocr','old',1,'fixture','succeeded','2000','text_safety_ocr',?)""",
                       (box.from_id, sha, json.dumps({"ocrSidecar": {"relativePath": "x.png.ocr.json"}})))
        done = box.engine.run(plan["id"], box.from_id, retry_failed=True)
        self.assertEqual(done["states"], {"done": 1})
        self.assertEqual((box.target / "x.png").read_bytes(), b"a")
        box.engine.revert(plan["id"], box.from_id)
        self.assertEqual((box.source / "iPad/x.png").read_bytes(), b"a")
        self.assertFalse((box.target / "x.png").exists())

    def test_every_saved_step_and_trash_commit_resume_to_same_state(self):
        baseline = self.sandbox("uninterrupted", [("iPad/x.png", b"a"), ("again/x.png", b"a")])
        self._seed_analysis(baseline, baseline.sha("iPad/x.png"))
        plan = baseline.plan("iPad/x.png", from_scope="iPad", placement="flat")
        baseline.engine.run(plan["id"], baseline.from_id)
        expected = baseline.state()
        for state in ("pending", "placed", "carried", "removed", "done", "trash", "published"):
            with self.subTest(state=state):
                box = self.sandbox(state, [("iPad/x.png", b"a"), ("again/x.png", b"a")])
                self._seed_analysis(box, box.sha("iPad/x.png"))
                batch = box.plan("iPad/x.png", from_scope="iPad", placement="flat")
                advance = box.engine._advance
                move = box.app.trash.move
                place = box.engine._place

                def interrupt(db, batch, item, *roots):
                    if state == "pending":
                        raise StoppedProcess()
                    advance(db, batch, item, *roots)
                    current = db.execute("SELECT status FROM library_transfer_items WHERE id=?", (item["id"],)).fetchone()[0]
                    if current == state:
                        raise StoppedProcess()

                def interrupt_trash(*args, **kwargs):
                    move(*args, **kwargs)
                    raise StoppedProcess()

                def interrupt_publish(*args):
                    place(*args)
                    raise StoppedProcess()

                if state == "trash":
                    injection = patch.object(box.app.trash, "move", side_effect=interrupt_trash)
                elif state == "published":
                    injection = patch.object(box.engine, "_place", side_effect=interrupt_publish)
                else:
                    injection = patch.object(box.engine, "_advance", side_effect=interrupt)
                with injection, self.assertRaises(StoppedProcess):
                    box.engine.run(batch["id"], box.from_id)
                new_worker = LibraryTransfers(box.store, box.app.trash)
                self.assertEqual(new_worker.run(batch["id"], box.from_id)["status"], "done")
                self.assertEqual(box.state(), expected)

    def test_scan_source_skips_item_and_purge_does_not_remove_journal_or_sample(self):
        box = self.sandbox("skip-purge", [("x.png", b"one")])
        sha = box.sha("x.png")
        with closing(box.store.connect()) as db, db:
            semantic_index.upsert_embeddings(db, box.from_id, clipstral_index.MODEL_ID, [(sha, [1, 0])], catalog.utc_now())
        with closing(box.store.connect()) as db:
            box.app.patterns.save(db, box.from_id, None, {"name": "样例", "positiveShas": [sha]})
        batch = box.plan("x.png")
        box.engine.run(batch["id"], box.from_id)
        shutil.copyfile(box.target / "x.png", box.source / "return.png")
        scan = box.scan(box.source, "main")
        self.assertEqual(scan["transferredCount"], 1)
        self.assertEqual(scan["message"], "1 张已移到其他图库，已跳过")
        self.assertEqual(box.scan(box.target, box.to_identity)["transferredCount"], 0)
        asset_purge.purge(box.store, box.from_id, [sha], index_path=box.app.ocr_index_path,
                          preview=box.app.preview_root, hq_root=box.app.hq_cache_root)
        for table in ("transferred_contents", "library_transfer_items", "pattern_template_samples"):
            self.assertEqual(box.rows(f"SELECT sha256 FROM {table}"), [(sha,)])
        box.engine.revert(batch["id"], box.from_id)
        self.assertEqual(box.scan(box.source, "main")["transferredCount"], 0)

    def test_carry_evidence_and_preserve_target_analysis_manual_conflicts(self):
        box = self.sandbox("carry", [("iPad/x.png", b"a"), ("reuse.png", b"reuse")],
                           [("reuse.png", b"reuse")])
        sha, reused = box.sha("iPad/x.png"), box.sha("reuse.png")
        self._seed_analysis(box, sha)
        box.scan(box.target, box.to_identity)
        with closing(box.store.connect()) as db, db:
            now = catalog.utc_now()
            db.execute("""UPDATE assets SET classification_status='classified', content_type='artwork',
                         summary='target analysis' WHERE source_id=? AND sha256=?""", (box.to_id, reused))
            db.executemany("INSERT INTO manual_privacy_state VALUES(?,? ,?,'manual',?)",
                           [(box.from_id, reused, "normal", now), (box.to_id, reused, "private_self", now)])
            db.execute("INSERT INTO review_state(source_id,sha256,status,updated_at) VALUES(?,?,'approved',?)",
                       (box.from_id, sha, now))
        plan = box.plan("iPad/x.png", "reuse.png", placement="flat")
        self.assertEqual(plan["manualConflicts"], 1)
        moved = box.engine.run(plan["id"], box.from_id)
        self.assertEqual(moved["states"], {"done": 2})
        self.assertEqual(moved["manualConflicts"], 1)
        self.assertEqual(box.rows("SELECT content_type,summary FROM assets WHERE source_id=? ORDER BY relative_path",
                                  (box.to_id,)), [("artwork", "target analysis"), ("game", "source analysis")])
        self.assertEqual(box.rows("SELECT tag FROM manual_privacy_state WHERE source_id=?", (box.to_id,)),
                         [("private_self",)])
        self.assertEqual(box.rows("SELECT status FROM review_state WHERE source_id=?", (box.to_id,)), [("approved",)])
        self.assertEqual(box.rows("SELECT note FROM memory_notes WHERE source_id=?", (box.to_id,)), [("source note",)])
        self.assertEqual(box.rows("SELECT full_text FROM asset_ocr_text WHERE source_id=?", (box.to_id,)), [("score",)])
        self.assertEqual(box.rows("SELECT model_id FROM asset_embeddings WHERE source_id=?", (box.to_id,)),
                         [(clipstral_index.MODEL_ID,)])
        self.assertEqual(box.rows("""SELECT json_extract(result_json,'$.ocrSidecar.relativePath')
                                   FROM specialized_analysis WHERE source_id=?""", (box.to_id,)), [("x.png.ocr.json",)])
        self.assertEqual(json.loads((Path(str(box.target) + ".ocr") / "x.png.ocr.json").read_text())["sha256"], sha)
        self.assertFalse(box.app.ocr_index_path.exists())

    def test_table_partition(self):
        box = self.sandbox("schema", [])
        with closing(box.store.connect()) as db, db:
            tables = {row[0] for row in db.execute("SELECT name FROM sqlite_schema WHERE type='table'")
                      if {"source_id", "sha256"} <= {c[1] for c in db.execute(f"PRAGMA table_info({row[0]})")}}
        self.assertEqual(tables - (CARRY_TABLES | SKIP_TABLES), set())
        self.assertFalse(CARRY_TABLES & SKIP_TABLES)
        self.assertTrue(CARRY_TABLES <= tables)

    def test_stop_resume_frozen_plan_and_run_on_existing_queue(self):
        box = self.sandbox("queue", [("a.png", b"a"), ("b.png", b"b")])
        plan = box.plan("a.png", "b.png")
        box.write(box.source / "later.png", b"later")
        box.scan(box.source, "main")
        done = []
        result = box.engine.run(plan["id"], box.from_id, should_stop=lambda: bool(done),
                                progress=lambda count, _: done.append(count))
        self.assertEqual(result["status"], "stopped")
        self.assertEqual(result["states"], {"done": 1, "pending": 1})
        job = box.app.tasks.start("library-transfer", {"transferId": plan["id"]}, enqueue=True)
        self.assertEqual(job["status"], "running")
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and box.app.tasks.snapshot()["status"] == "running":
            time.sleep(.03)
        self.assertEqual(box.app.tasks.snapshot()["status"], "succeeded", box.app.tasks.snapshot()["log"])
        self.assertEqual(box.engine.detail(plan["id"], box.from_id)["states"], {"done": 2})
        self.assertEqual((box.source / "later.png").read_bytes(), b"later")
        self.assertFalse((box.target / "later.png").exists())


if __name__ == "__main__":
    unittest.main()
