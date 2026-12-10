from __future__ import annotations

import base64
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "wsl"))

import timing_events  # noqa: E402

SPEC = importlib.util.spec_from_file_location(
    "image_library_review_server", ROOT / "wsl" / "review_server.py"
)
assert SPEC is not None and SPEC.loader is not None
review_server = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(review_server)


def event_line(event: dict) -> str:
    return timing_events.EVENT_PREFIX + " " + json.dumps(event, ensure_ascii=False)


def item_event(**overrides) -> dict:
    payload = {
        "type": "item",
        "analysisKind": "wd_tagger",
        "task": "wd-tagger",
        "status": "succeeded",
        "seconds": 2.0,
        "unit": "processing",
        "modelId": "model-a",
        "modelRevision": "rev-1",
        "profileKey": "profile-a",
        "provider": "CUDA",
    }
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


class TimingStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.path = Path(self.temporary.name) / "analysis-timings.json"
        self.timings = review_server.TaskTimings(self.path)

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def test_legacy_api_is_kept(self) -> None:
        for _ in range(review_server.TIMING_MIN_SAMPLES - 1):
            self.timings.record_item("wd-tagger", 2.0)
        self.assertIsNone(self.timings.estimate("wd-tagger"))
        self.timings.record_item("wd-tagger", 4.0)
        estimate = self.timings.estimate("wd-tagger")
        self.assertIsNotNone(estimate)
        self.assertTrue(estimate["legacy"])
        self.assertEqual(estimate["sampleCount"], review_server.TIMING_MIN_SAMPLES)
        self.assertAlmostEqual(estimate["averageSeconds"], 2.2, places=2)
        self.timings.record_run("wd-tagger")
        self.assertEqual(self.timings.snapshot()["legacy"]["wd-tagger"]["runs"], 1)

    def test_legacy_file_is_read_as_legacy_only(self) -> None:
        self.path.write_text(json.dumps({
            "classify": {"samples": [3.0] * 10, "runs": 2, "items": 10, "updatedAt": "t"},
        }), encoding="utf-8")
        reloaded = review_server.TaskTimings(self.path)
        snapshot = reloaded.snapshot()
        self.assertEqual(snapshot["version"], 2)
        self.assertIn("classify", snapshot["legacy"])
        self.assertEqual(snapshot["legacy"]["classify"]["averageSeconds"], 3.0)
        self.assertEqual(snapshot["entries"], {})
        estimate = reloaded.estimate("classify")
        self.assertIsNotNone(estimate)
        self.assertTrue(estimate["legacy"])

    def test_new_event_samples_ignore_legacy_and_use_only_success(self) -> None:
        self.timings.record_event(item_event(seconds=5.0, status="succeeded"))
        self.timings.record_event(item_event(status="failed", seconds=9.0, index=2))
        self.timings.record_event(item_event(status="skipped", seconds=None, index=3))
        snapshot = self.timings.snapshot()["entries"]
        key = review_server.TaskTimings.event_key(item_event())[0]
        entry = snapshot[key]
        self.assertEqual(entry["successes"], 1)
        self.assertEqual(entry["failureCount"], 1)
        self.assertEqual(entry["skippedCount"], 1)
        self.assertEqual(entry["sampleCount"], 1)
        self.assertIsNone(entry["averageSeconds"])

    def test_first_and_single_item_average_after_window(self) -> None:
        for index in range(1, review_server.TIMING_MIN_SAMPLES + 1):
            self.timings.record_event(item_event(index=index, seconds=float(index)))
        key = review_server.TaskTimings.event_key(item_event())[0]
        estimate = self.timings.estimate(key)
        self.assertIsNotNone(estimate)
        self.assertEqual(estimate["sampleCount"], review_server.TIMING_MIN_SAMPLES)
        # last ten of 1..10 average 5.5, including the first item
        self.assertAlmostEqual(estimate["averageSeconds"], 5.5, places=2)

    def test_window_and_cap(self) -> None:
        for index in range(5):
            self.timings.record_event(item_event(index=index, seconds=300.0))
        for index in range(5, 5 + review_server.TIMING_WINDOW):
            self.timings.record_event(item_event(index=index, seconds=2.0))
        key = review_server.TaskTimings.event_key(item_event())[0]
        estimate = self.timings.estimate(key)
        self.assertEqual(estimate["windowSize"], review_server.TIMING_WINDOW)
        self.assertAlmostEqual(estimate["averageSeconds"], 2.0, places=2)
        for index in range(review_server.TIMING_MAX_SAMPLES + 20):
            self.timings.record_event(item_event(index=1000 + index, seconds=1.0))
        reloaded = review_server.TaskTimings(self.path)
        snapshot = reloaded.snapshot()["entries"][key]
        self.assertEqual(snapshot["sampleCount"], review_server.TIMING_MAX_SAMPLES)
        self.assertEqual(snapshot["items"], 5 + review_server.TIMING_WINDOW + review_server.TIMING_MAX_SAMPLES + 20)

    def test_aliases_share_samples_and_revision_isolated(self) -> None:
        self.timings.record_event(item_event(task="wd-tagger", seconds=2.0, index=1))
        self.timings.record_event(item_event(task="wd-tagger-one", seconds=4.0, index=1))
        base = review_server.TaskTimings.event_key(item_event())[0]
        other = review_server.TaskTimings.event_key(item_event(modelRevision="rev-2"))[0]
        self.assertNotEqual(base, other)
        snapshot = self.timings.snapshot()
        self.assertEqual(snapshot["entries"][base]["items"], 2)
        self.assertEqual(snapshot["entries"][base]["successes"], 2)
        self.assertEqual(sorted(snapshot["entries"][base]["taskAliases"]), ["wd-tagger", "wd-tagger-one"])
        self.assertNotIn(other, snapshot["entries"])

    def test_unit_separates_processing_and_inference(self) -> None:
        processing = review_server.TaskTimings.event_key(item_event(unit="processing"))[0]
        inference = review_server.TaskTimings.event_key(item_event(unit="inference"))[0]
        self.assertNotEqual(processing, inference)

    def test_unknown_identity_is_isolated(self) -> None:
        key = self.timings.record_event(item_event(analysisKind="", task="mystery", seconds=3.0))
        self.assertEqual(key, "unknown")
        snapshot = self.timings.snapshot()
        self.assertTrue(snapshot["entries"]["unknown"]["unknownIdentity"])
        self.assertEqual(snapshot["byKind"], {})

    def test_by_kind_and_by_task_indexes(self) -> None:
        for index in range(10):
            self.timings.record_event(item_event(index=index, seconds=2.0))
        snapshot = self.timings.snapshot()
        self.assertIn("wd_tagger", snapshot["byKind"])
        self.assertIn("wd-tagger", snapshot["byTask"])

    def test_pipeline_depth_isolates_samples_and_marks_parallel(self) -> None:
        parallel = item_event(pipelineDepth=2)
        for index in range(review_server.TIMING_MIN_SAMPLES):
            self.timings.record_event({**parallel, "index": index, "seconds": 2.0})
        key, _ = review_server.TaskTimings.event_key(parallel)
        serial_key, _ = review_server.TaskTimings.event_key(item_event())
        self.assertNotEqual(key, serial_key)
        estimate = self.timings.estimate(key)
        self.assertIsNotNone(estimate)
        self.assertTrue(estimate["parallel"])
        self.assertEqual(estimate["pipelineDepth"], 2)
        entry = self.timings.snapshot()["entries"][key]
        self.assertTrue(entry["parallel"])
        self.assertEqual(entry["pipelineDepth"], 2)
        # The serial key must not inherit the parallel samples.
        self.assertNotIn(serial_key, self.timings.snapshot()["entries"])


class CollectChainTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.config = {
            "windowsEntry": "pwsh.exe",
            "windowsPowerShell": "pwsh.exe",
            "runtimeRoot": self.temporary.name,
            "database": str(Path(self.temporary.name) / "catalog.sqlite3"),
            "sourceIdentity": "synthetic",
        }
        self.manager = review_server.TaskManager(self.config)

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def run_collect(self, lines: list[str], job_name: str = "wd-tagger", exit_code: int = 0) -> dict:
        process = FakeProcess(lines, exit_code=exit_code)
        self.manager.process = process
        self.manager._job_started_monotonic = review_server.time.monotonic()
        self.manager._seen_item_events = set()
        self.manager.job = {
            "id": "job-1", "name": job_name, "status": "running", "startedAt": "t",
            "finishedAt": None, "exitCode": None, "stopRequested": False, "log": [],
            "progress": None, "timing": None, "timingKey": None, "stage": None,
            "totalSeconds": None, "workerTotalSeconds": None,
        }
        self.manager._collect(process, "job-1", job_name)
        return self.manager.job

    def test_clipstral_timing_uses_run_wall_time_for_old_overlapping_samples(self) -> None:
        job = {"id": "clip-run", "name": "clipstral-index", "status": "stopped",
               "totalSeconds": 26, "workerTotalSeconds": 24}
        self.manager.history.start(job, {})
        self.manager.history.record_stage("clip-run", "load", "end", 8)
        self.manager.history.record_event("clip-run", {"type": "item", "status": "succeeded", "itemCount": 96})
        self.manager.history.finalize(job)
        snapshot = {"byTask": {"clipstral-index": {"averageSeconds": 1.5, "itemsPerSecond": 0.67}}}
        self.assertEqual(self.manager.task_timing("clipstral-index", snapshot)["itemsPerSecond"], 6)
        current = {"unit": "batch-processing", "averageSeconds": 0.2, "itemsPerSecond": 5}
        snapshot["byTask"]["clipstral-index"] = current
        self.assertEqual(self.manager.task_timing("clipstral-index", snapshot), current)

    def test_event_items_are_sampled_and_plain_progress_is_not(self) -> None:
        lines = [
            "[1/2] aaaa normal log line",
            event_line(item_event(index=1, total=2, seconds=1.5)),
            "[2/2] bbbb normal log line",
            event_line(item_event(index=2, total=2, seconds=2.5)),
        ]
        job = self.run_collect(lines)
        self.assertEqual(job["status"], "succeeded")
        self.assertEqual(job["progress"], {"current": 2, "total": 2})
        entries = self.manager.timings.snapshot()["entries"]
        key = review_server.TaskTimings.event_key(item_event())[0]
        self.assertEqual(entries[key]["sampleCount"], 2)
        self.assertAlmostEqual(entries[key]["totalSeconds"], 4.0, places=2)
        self.assertIsNotNone(job["totalSeconds"])

    def test_batch_events_weight_recent_items_and_update_history(self) -> None:
        self.manager.history.start(
            {"id": "job-1", "name": "aesthetic-scan", "status": "running"}, {},
        )
        identity = item_event(analysisKind="aesthetic_quality", task="aesthetic-scan")
        events = [
            {**identity, "index": 48, "total": 70, "itemCount": 48, "seconds": 2.0},
            {**identity, "index": 50, "total": 70, "itemCount": 2, "status": "failed", "seconds": 10.0},
            {**identity, "index": 70, "total": 70, "itemCount": 20, "seconds": 1.0},
        ]
        job = self.run_collect([event_line(event) for event in [*events, events[-1]]], "aesthetic-scan")
        self.assertEqual(job["progress"], {"current": 70, "total": 70})
        self.assertEqual(job["timing"]["windowSize"], 50)
        self.assertEqual(job["timing"]["averageSeconds"], 1.6)
        key = self.manager.timings.event_key(identity)[0]
        entry = self.manager.timings.snapshot()["entries"][key]
        self.assertEqual((entry["items"], entry["sampleCount"], entry["failureCount"]), (70, 68, 2))
        history = self.manager.history.entries[0]
        self.assertEqual((history["successCount"], history["failureCount"]), (68, 2))
        self.assertEqual(history["processingSeconds"], 136.0)

    def test_duplicate_and_invalid_events_do_not_inflate(self) -> None:
        lines = [
            event_line(item_event(index=1, total=2, seconds=1.0)),
            event_line(item_event(index=1, total=2, seconds=1.0)),
            timing_events.EVENT_PREFIX + " {not json",
            event_line({"type": "item", "status": "succeeded", "seconds": 1.0}),
        ]
        job = self.run_collect(lines)
        key = review_server.TaskTimings.event_key(item_event())[0]
        entries = self.manager.timings.snapshot()["entries"]
        self.assertEqual(entries[key]["items"], 1)
        self.assertEqual(entries["unknown"]["items"], 1)
        self.assertEqual(job["status"], "succeeded")

    def test_stage_loading_has_no_eta(self) -> None:
        for index in range(1, 11):
            self.manager.timings.record_event(
                item_event(index=index, seconds=2.0, total=20)
            )
        stage = {"type": "stage", "analysisKind": "wd_tagger", "stage": "load", "state": "start"}
        process = FakeProcess([
            event_line(stage),
            event_line(item_event(index=1, total=20, seconds=2.0)),
            "[3/20] x",
        ], exit_code=0)
        self.manager.process = process
        self.manager._job_started_monotonic = review_server.time.monotonic()
        self.manager._seen_item_events = set()
        self.manager.job = {
            "id": "job-2", "name": "wd-tagger", "status": "running", "startedAt": "t",
            "finishedAt": None, "exitCode": None, "stopRequested": False, "log": [],
            "progress": None, "timing": None, "timingKey": None, "stage": None,
            "totalSeconds": None, "workerTotalSeconds": None,
        }
        self.manager._collect(process, "job-2", "wd-tagger")
        # The loading stage is still running, so no ETA is published.
        job = self.manager.job
        self.assertEqual(job["stage"]["state"], "running")
        self.assertNotIn("etaSeconds", job["timing"] or {})

    def test_parallel_pipeline_does_not_publish_serial_eta(self) -> None:
        parallel_event = item_event(pipelineDepth=2)
        for index in range(review_server.TIMING_MIN_SAMPLES):
            self.manager.timings.record_event({**parallel_event, "index": index})
        key, _ = review_server.TaskTimings.event_key(parallel_event)
        self.manager.job = {
            "id": "parallel", "name": "classify", "status": "running", "startedAt": "t",
            "finishedAt": None, "exitCode": None, "stopRequested": False, "log": [],
            "progress": {"current": 5, "total": 20}, "timing": None, "timingKey": key,
            "stage": None, "totalSeconds": None, "workerTotalSeconds": None,
        }
        live = self.manager._live_timing_locked()
        self.assertIsNotNone(live)
        self.assertTrue(live["parallel"])
        self.assertEqual(live["remaining"], 15)
        self.assertIsNotNone(live["averageSeconds"])
        # Overlapping wall latency at depth 2 must never be multiplied out as ETA.
        self.assertNotIn("etaSeconds", live)

    def test_empty_task_and_startup_failure_end_safely(self) -> None:
        job = self.run_collect([], job_name="retry", exit_code=0)
        self.assertEqual(job["status"], "succeeded")
        self.assertIsNone(job["timingKey"])
        failed = self.run_collect([], job_name="retry", exit_code=1)
        self.assertEqual(failed["status"], "failed")

    def test_stopped_task_keeps_completed_samples(self) -> None:
        lines = [event_line(item_event(index=1, total=5, seconds=1.0))]
        process = FakeProcess(lines, exit_code=130)
        self.manager.process = process
        self.manager._job_started_monotonic = review_server.time.monotonic()
        self.manager._seen_item_events = set()
        self.manager.job = {
            "id": "job-3", "name": "wd-tagger", "status": "running", "startedAt": "t",
            "finishedAt": None, "exitCode": None, "stopRequested": True, "log": [],
            "progress": None, "timing": None, "timingKey": None, "stage": None,
            "totalSeconds": None, "workerTotalSeconds": None,
        }
        self.manager._collect(process, "job-3", "wd-tagger")
        self.assertEqual(self.manager.job["status"], "stopped")
        key = review_server.TaskTimings.event_key(item_event())[0]
        self.assertEqual(self.manager.timings.snapshot()["entries"][key]["successes"], 1)

    def test_real_subprocess_events_flush_realtime(self) -> None:
        wsl_dir = str(ROOT / "wsl")
        script = (
            "import sys, time, json;"
            f"sys.path.insert(0, {wsl_dir!r});"
            "import timing_events;"
            "timing_events.item(analysis_kind='wd_tagger', task='wd-tagger', status='succeeded',"
            " seconds=0.25, unit='processing', model_id='m', model_revision='r',"
            " provider='CUDA', index=1, total=2);"
            "time.sleep(1.0);"
            "timing_events.item(analysis_kind='wd_tagger', task='wd-tagger', status='succeeded',"
            " seconds=0.5, unit='processing', model_id='m', model_revision='r',"
            " provider='CUDA', index=2, total=2);"
        )
        process = review_server.subprocess.Popen(
            [sys.executable, "-u", "-c", script],
            stdout=review_server.subprocess.PIPE, stderr=review_server.subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace", bufsize=1,
        )
        self.manager.process = process
        self.manager._job_started_monotonic = review_server.time.monotonic()
        self.manager._seen_item_events = set()
        self.manager.job = {
            "id": "job-4", "name": "wd-tagger", "status": "running", "startedAt": "t",
            "finishedAt": None, "exitCode": None, "stopRequested": False, "log": [],
            "progress": None, "timing": None, "timingKey": None, "stage": None,
            "totalSeconds": None, "workerTotalSeconds": None,
        }
        worker = review_server.threading.Thread(
            target=self.manager._collect, args=(process, "job-4", "wd-tagger"), daemon=True
        )
        worker.start()
        deadline = review_server.time.monotonic() + 5
        while review_server.time.monotonic() < deadline:
            progress = self.manager.job.get("progress")
            if progress and progress.get("current") == 1:
                break
            review_server.time.sleep(0.05)
        self.assertEqual(self.manager.job.get("progress"), {"current": 1, "total": 2})
        worker.join(timeout=10)
        key = review_server.TaskTimings.event_key(
            item_event(modelId="m", modelRevision="r", profileKey="")
        )[0]
        self.assertEqual(self.manager.timings.snapshot()["entries"][key]["sampleCount"], 2)


def _windows_path(path: Path) -> str:
    if os.name == "nt":
        return str(path)
    try:
        return subprocess.check_output(["wslpath", "-w", str(path)], text=True).strip()
    except (OSError, subprocess.CalledProcessError):
        return str(path)


def _powershell() -> str | None:
    for candidate in ("pwsh", "pwsh.exe", "powershell.exe"):
        found = shutil.which(candidate)
        if found:
            return found
    return None


class VisionChainTests(unittest.TestCase):
    """End-to-end: real PowerShell functions -> structured event -> parser."""

    def test_windows_task_output_is_utf8_with_a_legacy_console_code_page(self) -> None:
        powershell = shutil.which("pwsh.exe")
        entry = _windows_path(ROOT / "image-library.ps1")
        if not powershell or not entry.startswith(("\\\\wsl.localhost\\", "\\\\wsl$\\")):
            self.skipTest("需要能从 Windows PowerShell 直接访问的 WSL 工作副本")
        quoted_entry = entry.replace("'", "''")
        command = (
            "[Text.Encoding]::RegisterProvider([Text.CodePagesEncodingProvider]::Instance); "
            "[Console]::OutputEncoding = [Text.Encoding]::GetEncoding(936); "
            f"& '{quoted_entry}' help"
        )
        encoded = base64.b64encode(command.encode("utf-16-le")).decode("ascii")
        completed = subprocess.run(
            [powershell, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
             "-EncodedCommand", encoded],
            capture_output=True, encoding="utf-8", timeout=30, check=True,
        )
        self.assertIn("本地图片资料库命令", completed.stdout)

    def test_real_powershell_chain_emits_seconds_and_keeps_legacy_progress(self) -> None:
        powershell = _powershell()
        if not powershell:
            self.skipTest("PowerShell 不可用，跳过真实调用链回归")
        probe = ROOT / "tests" / "vision_timing_chain_probe.ps1"
        completed = subprocess.run(
            [
                powershell, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                "-File", _windows_path(probe),
                "-EntryPoint", _windows_path(ROOT / "image-library.ps1"),
                "-TaxonomyFile", _windows_path(ROOT / "config" / "taxonomy.json"),
                "-PipelineDepth", "2",
            ],
            capture_output=True, text=True, timeout=120,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        lines = completed.stdout.splitlines()
        events = [line for line in lines if line.startswith(timing_events.EVENT_PREFIX)]
        self.assertTrue(events, f"未捕获结构化计时事件：{completed.stdout}\n{completed.stderr}")
        event = json.loads(events[0][len(timing_events.EVENT_PREFIX):].strip())
        self.assertEqual(event["type"], "item")
        self.assertEqual(event["status"], "succeeded")
        self.assertEqual(event["analysisKind"], "general_vision_classifier")
        # The nested Entry.performance.clientElapsedMilliseconds value must survive.
        self.assertGreater(event["seconds"], 0)
        self.assertEqual(event["seconds"], 2.5)
        self.assertEqual(event["pipelineDepth"], 2)

        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        manager = review_server.TaskManager({
            "windowsEntry": "pwsh.exe", "windowsPowerShell": "pwsh.exe",
            "runtimeRoot": temporary.name,
            "database": str(Path(temporary.name) / "catalog.sqlite3"),
            "sourceIdentity": "synthetic",
        })
        process = FakeProcess(lines, exit_code=0)
        manager.process = process
        manager._job_started_monotonic = review_server.time.monotonic()
        manager._seen_item_events = set()
        manager.job = {
            "id": "chain", "name": "classify", "status": "running", "startedAt": "t",
            "finishedAt": None, "exitCode": None, "stopRequested": False, "log": [],
            "progress": None, "timing": None, "timingKey": None, "stage": None,
            "totalSeconds": None, "workerTotalSeconds": None,
        }
        manager._collect(process, "chain", "classify")
        job = manager.job
        # Machine events are hidden from the user log; the legacy [n/N] line stays readable.
        self.assertTrue(all(not line.startswith(timing_events.EVENT_PREFIX) for line in job["log"]))
        self.assertTrue(any("[1/1]" in line for line in job["log"]))
        self.assertEqual(job["progress"], {"current": 1, "total": 1})
        key, _ = review_server.TaskTimings.event_key(event)
        snapshot = manager.timings.snapshot()["entries"][key]
        self.assertEqual(snapshot["sampleCount"], 1)
        self.assertEqual(snapshot["totalSeconds"], 2.5)
        self.assertTrue(snapshot["parallel"])
        self.assertEqual(snapshot["pipelineDepth"], 2)


if __name__ == "__main__":
    unittest.main()
