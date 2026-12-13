import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "wsl"))
from worker_handoff import ResultBatches, WorkerHandoff
from platform_compat import to_wsl_path


class WorkerHandoffTests(TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.database = self.root / "main.sqlite3"
        with closing(sqlite3.connect(self.database)) as db, db:
            db.executescript("""
                CREATE TABLE sources (id INTEGER PRIMARY KEY, linux_root TEXT);
                CREATE TABLE asset_embeddings (
                    source_id, sha256, model_id, vector, PRIMARY KEY (source_id, sha256, model_id)
                );
                CREATE TABLE analysis_run_history (id INTEGER PRIMARY KEY, status);
                INSERT INTO asset_embeddings VALUES (1, 'sha', 'model', 'original');
                INSERT INTO analysis_run_history VALUES (20, 'original');
            """)
        self.handoff = WorkerHandoff(self.database, self.root / "run")
        self.command, self.environment = self.handoff.prepare(
            ["python", "worker.py", "--database", str(self.database)],
            {"IMAGE_LIBRARY_REVIEW_CATALOG": str(self.database), "URL": f"file:{self.database}", "OTHER": "ok"},
        )
        self.snapshot = Path(self.command[3])

    def test_worker_receives_only_the_snapshot_and_runtime_path(self):
        self.assertNotIn(str(self.database), " ".join(self.command))
        self.assertEqual(self.environment["OTHER"], "ok")
        self.assertNotIn("URL", self.environment)
        self.assertNotIn("IMAGE_LIBRARY_REVIEW_CATALOG", self.environment)
        with closing(sqlite3.connect(self.snapshot.as_uri() + "?mode=ro", uri=True)) as db:
            self.assertEqual(db.execute("SELECT vector FROM asset_embeddings").fetchone(), ("original",))

    def test_task_manager_launches_with_snapshot_arguments(self):
        from review_server import TaskManager

        manager = TaskManager({
            "wslHome": "/home/test",
            "database": str(self.database), "runtimeRoot": str(self.root / "runtime"),
            "sourceIdentity": "fixture", "windowsEntry": "image-library.ps1",
        })
        worker = ["python", "worker.py", "--database", str(self.database)]
        with (
            patch.object(manager, "_command", return_value=worker),
            patch("review_server.subprocess.Popen", return_value=Mock()) as launch,
            patch("review_server.threading.Thread"),
        ):
            manager.start("clipstral-index", {})
        command = launch.call_args.args[0]
        environment = launch.call_args.kwargs["env"]
        self.assertNotIn(str(self.database), " ".join(command))
        self.assertNotIn(str(self.database), " ".join(environment.values()))
        snapshot = manager.handoff.directory / "catalog.sqlite3"
        self.assertEqual(command[command.index("--database") + 1],
                         to_wsl_path(snapshot) if manager.wsl_prefix else str(snapshot))
        self.assertEqual(snapshot.parent.parent, manager.worker_run_root)
        with closing(sqlite3.connect(snapshot.as_uri() + "?mode=ro", uri=True)) as db:
            self.assertEqual(db.execute("SELECT vector FROM asset_embeddings").fetchone(), ("original",))
        manager.handoff.finish()

    def test_shutdown_preserves_unmerged_batch_and_records_failure(self):
        from review_server import TaskManager

        manager = TaskManager({
            "wslHome": "/home/test", "database": str(self.database), "windowsEntry": "image-library.ps1",
            "runtimeRoot": str(self.root / "runtime"), "sourceIdentity": "fixture",
        })
        process = Mock(stdout=None)
        process.poll.return_value = process.wait.return_value = 0
        with (
            patch.object(manager, "_command", return_value=["python", "worker.py", "--database", str(self.database)]),
            patch("review_server.subprocess.Popen", return_value=process),
            patch("review_server.threading.Thread"),
        ):
            job = manager.start("clipstral-index", {})
            manager.shutdown()
        pending = manager.handoff.directory / "batch-001.done"
        pending.touch()
        with (
            patch.object(manager.handoff, "merge_ready", side_effect=OSError("merge")),
            patch.object(manager.timings, "record_run_key", side_effect=OSError("timing")),
        ):
            manager._run_collector(process, job["id"], job["name"])
        self.assertTrue(pending.exists())
        self.assertIsNone(manager.process)
        entry = manager.history.snapshot()["entries"][0]
        self.assertEqual(entry["status"], "failed")
        self.assertFalse(entry["reconciled"])

    def test_merge_overwrites_and_appends_in_order(self):
        with closing(sqlite3.connect(self.snapshot)) as source, ResultBatches(
            source, self.handoff.directory, ("asset_embeddings", "analysis_run_history")
        ) as results:
            for value in ("first", "second"):
                results.db.execute("INSERT INTO asset_embeddings VALUES (1, 'sha', 'model', ?)", (value,))
                results.db.execute("INSERT INTO analysis_run_history VALUES (20, ?)", (value,))
                results.item(64)
        self.assertEqual(len(list(self.handoff.directory.glob("*.done"))), 2)
        self.handoff.finish()
        with closing(sqlite3.connect(self.database)) as db:
            self.assertEqual(db.execute("SELECT vector FROM asset_embeddings").fetchall(), [("second",)])
            self.assertEqual(db.execute("SELECT * FROM analysis_run_history ORDER BY id").fetchall(),
                             [(20, "original"), (21, "first"), (22, "second")])
        self.assertFalse(list(self.handoff.directory.iterdir()))

    def test_elapsed_rotation_and_stop_discards_open_batch(self):
        with closing(sqlite3.connect(self.snapshot)) as source, ResultBatches(
            source, self.handoff.directory, ("analysis_run_history",)
        ) as results:
            with patch("worker_handoff.Timer") as timer:
                with results.writing():
                    results.db.execute("INSERT INTO analysis_run_history(status) VALUES ('published')")
                interval, callback = timer.call_args.args
                self.assertEqual(interval, 30)
                callback(*timer.call_args.kwargs["args"])
            results.db.execute("INSERT INTO analysis_run_history(status) VALUES ('unfinished')")
            self.handoff.stop()
        self.handoff.finish()
        with closing(sqlite3.connect(self.database)) as db:
            self.assertEqual(db.execute("SELECT status FROM analysis_run_history ORDER BY id").fetchall(),
                             [("original",), ("published",)])
        self.assertFalse(list(self.handoff.directory.iterdir()))
