from __future__ import annotations

import importlib.util
import json
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "wsl"))

import timing_events  # noqa: E402

SPEC = importlib.util.spec_from_file_location(
    "image_library_review_server_history", ROOT / "wsl" / "review_server.py"
)
assert SPEC is not None and SPEC.loader is not None
review_server = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(review_server)


def event_line(event: dict) -> str:
    return timing_events.EVENT_PREFIX + " " + json.dumps(event, ensure_ascii=False)


def item_event(**overrides) -> dict:
    payload = {
        "type": "item", "analysisKind": "wd_tagger", "task": "wd-tagger",
        "status": "succeeded", "seconds": 2.0, "unit": "processing",
        "modelId": "model-a", "modelRevision": "rev-1", "profileKey": "profile-a",
        "provider": "CUDA",
    }
    payload.update(overrides)
    return payload


def load_event(**overrides) -> dict:
    payload = {"type": "stage", "analysisKind": "wd_tagger", "stage": "load", "state": "start"}
    payload.update(overrides)
    return payload


class FakeProcess:
    def __init__(self, lines: list[str], exit_code: int = 0) -> None:
        self.stdout = iter(lines)
        self.pid = 4242
        self._exit_code = exit_code

    def wait(self) -> int:
        return self._exit_code

    def poll(self) -> int:
        return self._exit_code


class RaisingProcess:
    """A process whose stdout iteration raises, mimicking a collector crash."""

    def __init__(self, exit_code: int = 1) -> None:
        self.pid = 4243
        self._exit_code = exit_code
        self.stdout = self

    def __iter__(self):
        raise RuntimeError("collector boom")

    def wait(self, timeout: float | None = None) -> int:
        return self._exit_code

    def poll(self) -> int | None:
        return None


class TaskHistoryStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.path = Path(self.temporary.name) / "task-history.json"
        self.history = review_server.TaskHistory(self.path)

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def _job(self, name: str, job_id: str) -> dict:
        return {
            "id": job_id, "name": name, "label": name, "startedAt": "2026-01-01T00:00:00Z",
            "status": "running", "finishedAt": None, "exitCode": None,
            "totalSeconds": None, "workerTotalSeconds": None, "stage": None,
        }

    def test_history_is_bounded_and_newest_first(self) -> None:
        for index in range(review_server.TASK_HISTORY_MAX + 12):
            self.history.start(self._job("scan", f"job-{index}"), {})
        entries = self.history.snapshot()["entries"]
        self.assertEqual(len(entries), review_server.TASK_HISTORY_MAX)
        self.assertEqual(entries[0]["id"], f"job-{review_server.TASK_HISTORY_MAX + 11}")
        self.assertNotIn("job-0", {entry["id"] for entry in entries})

    def test_corrupt_file_degrades_to_empty(self) -> None:
        self.path.write_text("{not json", encoding="utf-8")
        self.assertEqual(review_server.TaskHistory(self.path).snapshot()["entries"], [])
        self.path.write_text(json.dumps({"version": 1, "entries": "nope"}), encoding="utf-8")
        self.assertEqual(review_server.TaskHistory(self.path).snapshot()["entries"], [])

    def test_restart_marks_running_job_interrupted(self) -> None:
        self.history.start(self._job("classify", "pending"), {})
        reloaded = review_server.TaskHistory(self.path)
        entry = reloaded.snapshot()["entries"][0]
        self.assertEqual(entry["status"], "interrupted")
        self.assertFalse(entry["reconciled"])
        self.assertIn("待核实", entry["summary"])

    def test_summary_is_honest_about_writeback(self) -> None:
        cases = [
            (("succeeded", True, 3, 0, 0), "已完成：已写入 3 条"),
            (("succeeded", True, 20, 2, 0), "部分完成：已写入 20 条，失败 2 项"),
            (("failed", True, 1, 1, 0), "收尾失败：已写入 1 条，失败 1 项"),
            (("stopped", True, 1, 0, 1), "已停止：已写入 1 条，跳过 1 项"),
            (("succeeded", False, 0, 0, 0), "已完成（未采集逐项明细）"),
        ]
        for arguments, expected in cases:
            summary = review_server.TaskHistory._summary(*arguments)
            self.assertEqual(summary, expected)
            self.assertNotIn("已保存", summary)
            self.assertNotIn("写回", summary)

    def test_concurrent_writes_stay_bounded_and_parseable(self) -> None:
        def writer(offset: int) -> None:
            for index in range(20):
                self.history.start(self._job("scan", f"w{offset}-{index}"), {})

        threads = [threading.Thread(target=writer, args=(offset,)) for offset in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        payload = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertLessEqual(len(payload["entries"]), review_server.TASK_HISTORY_MAX)
        self.assertGreater(len(payload["entries"]), 0)

    def test_records_load_stage_and_processing_seconds(self) -> None:
        self.history.start(self._job("wd-tagger", "run-1"), {"classification": "uncategorized"})
        self.history.record_stage("run-1", "load", "end", 27.0)
        self.history.record_event("run-1", item_event(seconds=1.5, status="succeeded"))
        self.history.record_event("run-1", item_event(seconds=0.5, status="failed"))
        job = self._job("wd-tagger", "run-1")
        job.update({
            "status": "succeeded", "finishedAt": "2026-01-01T00:01:00Z", "exitCode": 0,
            "totalSeconds": 30.0, "workerTotalSeconds": 29.0,
        })
        self.history.finalize(job)
        entry = self.history.snapshot()["entries"][0]
        self.assertEqual(entry["loadSeconds"], 27.0)
        self.assertEqual(entry["processingSeconds"], 2.0)
        self.assertEqual(entry["successCount"], 1)
        self.assertEqual(entry["failureCount"], 1)
        self.assertEqual(entry["classification"], "uncategorized")
        self.assertEqual(entry["profileKey"], "profile-a")
        self.assertEqual(entry["processingSecondsKind"], "cumulative-item")
        self.assertTrue(entry["partial"])

    def test_pipeline_depth_is_recorded_with_cumulative_processing(self) -> None:
        self.history.start(
            self._job("classify", "run-depth"), {"classification": "uncategorized", "depth": 3},
        )
        self.history.record_event("run-depth", item_event(seconds=1.0))
        self.history.record_event("run-depth", item_event(seconds=2.0))
        entry = self.history.snapshot()["entries"][0]
        self.assertEqual(entry["pipelineDepth"], 3)
        self.assertEqual(entry["processingSecondsKind"], "cumulative-item")
        self.assertEqual(entry["processingSeconds"], 3.0)

    def test_history_write_failure_keeps_entry_and_last_error(self) -> None:
        self.history.start(self._job("wd-tagger", "write-fail"), {})
        self.history.path = Path("/dev/null/not-a-directory/task-history.json")
        job = self._job("wd-tagger", "write-fail")
        job.update({"status": "succeeded", "exitCode": 0})
        self.history.finalize(job)
        entry = self.history.snapshot()["entries"][0]
        self.assertEqual(entry["status"], "succeeded")
        self.assertTrue(self.history.last_error)

    def test_non_serializable_metadata_does_not_break_persistence(self) -> None:
        self.history.start(self._job("wd-tagger", "mock-fields"), {})
        job = self._job("wd-tagger", "mock-fields")
        job.update({
            "status": "succeeded", "exitCode": mock.Mock(),
            "totalSeconds": mock.Mock(), "workerTotalSeconds": mock.Mock(),
            "stage": {"name": mock.Mock()},
        })
        self.history.finalize(job)  # must not raise
        self.assertFalse(self.history.last_error)
        entry = self.history.snapshot()["entries"][0]
        self.assertEqual(entry["status"], "succeeded")
        self.assertIsNone(entry["exitCode"])

    def test_no_private_log_or_content_fields_are_persisted(self) -> None:
        self.history.start(self._job("wd-tagger", "run-private"), {"album": "private-album"})
        self.history.record_event("run-private", item_event(errorCode="ImageDecodeError"))
        text = self.path.read_text(encoding="utf-8")
        self.assertNotIn("ImageDecodeError", text)
        self.assertNotIn("log", text)


class TaskManagerHistoryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.config = {
            "windowsEntry": "pwsh.exe", "windowsPowerShell": "pwsh.exe",
            "runtimeRoot": self.temporary.name,
            "database": str(Path(self.temporary.name) / "catalog.sqlite3"),
            "sourceIdentity": "synthetic",
        }
        self.manager = review_server.TaskManager(self.config)

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def _run_collect(
        self, lines: list[str], *, job_name: str = "wd-tagger", exit_code: int = 0,
        stop_requested: bool = False,
    ) -> dict:
        process = FakeProcess(lines, exit_code=exit_code)
        self.manager.process = process
        self.manager._job_started_monotonic = review_server.time.monotonic()
        self.manager._seen_item_events = set()
        self.manager.job = {
            "id": "job-1", "name": job_name, "label": job_name, "status": "running",
            "startedAt": "2026-01-01T00:00:00Z", "finishedAt": None, "exitCode": None,
            "stopRequested": stop_requested, "log": [], "progress": None, "timing": None,
            "timingKey": None, "stage": None, "totalSeconds": None, "workerTotalSeconds": None,
        }
        self.manager.history.start(self.manager.job, {"classification": "uncategorized"})
        self.manager._collect(process, "job-1", job_name)
        return self.manager.history.snapshot()["entries"][0]

    def test_partial_failure_is_recorded_as_partial(self) -> None:
        first_line = event_line(item_event(index=1, total=2, seconds=1.0))
        entry = self._run_collect([
            first_line,
            event_line(item_event(index=2, total=2, status="failed", seconds=0.5)),
        ])
        self.assertEqual(entry["status"], "succeeded")
        self.assertEqual(entry["successCount"], 1)
        self.assertEqual(entry["failureCount"], 1)
        self.assertIn("部分完成", entry["summary"])
        self.assertEqual(entry["failureStage"], "process")
        self.assertNotIn(first_line, self.manager.snapshot()["log"])
        self.assertIn(first_line, self.manager.jobs_snapshot()["current"]["log"])

    def test_load_stage_seconds_are_recorded(self) -> None:
        entry = self._run_collect([
            event_line(load_event(state="start")),
            event_line(item_event(index=1, total=1, seconds=2.0)),
            event_line(load_event(state="end", seconds=27.5)),
        ])
        self.assertEqual(entry["loadSeconds"], 27.5)

    def test_no_candidates_marks_counts_unknown(self) -> None:
        entry = self._run_collect([], job_name="retry", exit_code=0)
        self.assertFalse(entry["countsKnown"])
        self.assertIn("未采集", entry["summary"])

    def test_stopped_job_is_recorded_as_stopped(self) -> None:
        entry = self._run_collect(
            [event_line(item_event(index=1, total=5, seconds=1.0))],
            exit_code=130, stop_requested=True,
        )
        self.assertEqual(entry["status"], "stopped")
        self.assertEqual(entry["successCount"], 1)
        self.assertIn("已停止", entry["summary"])

    def test_startup_failure_is_recorded(self) -> None:
        with mock.patch.object(
            review_server.subprocess, "Popen", side_effect=FileNotFoundError("missing")
        ):
            with self.assertRaises(ValueError):
                self.manager.start("doctor", {})
        entry = self.manager.history.snapshot()["entries"][0]
        self.assertEqual(entry["status"], "failed")
        self.assertEqual(entry["name"], "doctor")

    def test_collector_thread_exception_is_captured_and_finalized(self) -> None:
        process = RaisingProcess(exit_code=1)
        self.manager.process = process
        self.manager._job_started_monotonic = review_server.time.monotonic()
        self.manager.job = {
            "id": "job-boom", "name": "wd-tagger", "label": "wd-tagger", "status": "running",
            "startedAt": "2026-01-01T00:00:00Z", "finishedAt": None, "exitCode": None,
            "stopRequested": False, "log": [], "progress": None, "timing": None,
            "timingKey": None, "stage": None, "totalSeconds": None, "workerTotalSeconds": None,
        }
        self.manager.history.start(self.manager.job, {})
        thread = threading.Thread(
            target=self.manager._run_collector, args=(process, "job-boom", "wd-tagger")
        )
        thread.start()
        thread.join(timeout=5)
        self.assertFalse(thread.is_alive())
        self.assertEqual(self.manager.job["status"], "failed")
        self.assertIn("collectorError", self.manager.job)
        entry = self.manager.history.snapshot()["entries"][0]
        self.assertEqual(entry["status"], "failed")

    def test_history_write_failure_does_not_wedge_job(self) -> None:
        self.manager.history.path = Path("/dev/null/not-a-directory/task-history.json")
        entry = self._run_collect(
            [event_line(item_event(index=1, total=1, seconds=1.0))],
        )
        self.assertEqual(self.manager.job["status"], "succeeded")
        self.assertTrue(self.manager.history.last_error)
        self.assertEqual(entry["status"], "succeeded")

    def test_queue_stays_serial_and_advances_past_exit_and_spawn_failures(self) -> None:
        root = Path(self.temporary.name)
        gate = root / "release"
        order = root / "order"
        worker = r"""
import sys
import time
from pathlib import Path
order, gate = map(Path, sys.argv[1:3])
label = sys.argv[3]
with order.open("a") as stream:
    stream.write(label + " start\n")
if label == "first":
    deadline = time.monotonic() + 5
    while not gate.exists() and time.monotonic() < deadline:
        time.sleep(0.01)
with order.open("a") as stream:
    stream.write(label + " exit\n")
raise SystemExit(7 if label == "first" else 0)
"""

        def command(name, parameters, _plan=None):
            label = parameters["album"]
            if label == "no-executable":
                return [str(root / "missing-executable")]
            return [sys.executable, "-c", worker, str(order), str(gate), label]

        with mock.patch.object(self.manager, "_command", side_effect=command):
            first = self.manager.start("doctor", {"album": "first"})
            missing = self.manager.start("doctor", {"album": "no-executable"}, enqueue=True)
            removed = self.manager.start("doctor", {"album": "removed"}, enqueue=True)
            last = self.manager.start("doctor", {"album": "last", "limit": 4}, enqueue=True)
            self.assertEqual(self.manager.jobs_snapshot()["current"]["id"], first["id"])
            self.assertEqual([row["id"] for row in self.manager.jobs_snapshot()["queue"]],
                             [missing["id"], removed["id"], last["id"]])
            with self.assertRaisesRegex(ValueError, "已有任务"):
                self.manager.start("doctor", {"album": "must-not-start"})
            self.assertEqual(len(self.manager.remove_queued(removed["id"])["queue"]), 2)
            gate.touch()
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                state = self.manager.jobs_snapshot()
                if state["current"]["id"] == last["id"] and state["current"]["status"] == "succeeded":
                    break
                time.sleep(0.02)
            else:
                self.fail("the final queued process did not complete")

        self.assertEqual(state["queue"], [])
        self.assertEqual(order.read_text().splitlines(), ["first start", "first exit", "last start", "last exit"])
        self.assertEqual([(entry["id"], entry["status"]) for entry in state["history"]],
                         [(last["id"], "succeeded"), (missing["id"], "failed"), (first["id"], "failed")])
        reloaded = review_server.TaskHistory(self.manager.history.path)
        self.assertEqual(reloaded.replay(last["id"]), ("doctor", {"album": "last", "limit": 4}))


if __name__ == "__main__":
    unittest.main()
