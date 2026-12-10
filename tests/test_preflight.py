from __future__ import annotations

import importlib.util
import json
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "wsl"))

SPEC = importlib.util.spec_from_file_location(
    "image_library_review_preflight", ROOT / "wsl" / "review_server.py"
)
assert SPEC is not None and SPEC.loader is not None
review_server = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(review_server)


class FakeProcess:
    def __init__(self, running: bool = False) -> None:
        self.running = running

    def poll(self):
        return None if self.running else 0


class FakeTaskManager:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.process = None
        self.job = None


class FakeCompleted:
    def __init__(self, returncode: int, stdout: str = "") -> None:
        self.returncode = returncode
        self.stdout = stdout


class PreflightTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.home = Path(self.temporary.name)
        self.tasks = FakeTaskManager()
        self.calls: list[list[str]] = []

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def _which(self, name: str) -> str | None:
        if name == "nvidia-smi" and getattr(self, "gpu_tool", True):
            return "/usr/bin/nvidia-smi"
        return None

    def _run(self, command, **kwargs):
        self.calls.append(list(command))
        return FakeCompleted(0, "NVIDIA Test GPU, 8192, 4096")

    def checker(self) -> "review_server.PreflightChecker":
        return review_server.PreflightChecker(
            self.tasks, home=self.home, which=self._which, run=self._run,
        )

    def _write(self, relative: str, content: str = "x") -> Path:
        path = self.home / ".local/share/image-library" / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return path

    def _install_text_scan(self) -> None:
        self._write("venvs/text-scan/bin/python")
        self._write("venvs/text-scan/lib/python3.11/site-packages/onnxruntime/__init__.py")
        self._write(f"models/pp-ocrv6-medium/det/{review_server.TEXT_SCAN_DETECTION_REVISION}/inference.onnx")
        self._write(f"models/pp-ocrv6-medium/det/{review_server.TEXT_SCAN_DETECTION_REVISION}/inference.json")
        self._write(f"models/pp-ocrv6-medium/rec/{review_server.TEXT_SCAN_RECOGNITION_REVISION}/inference.onnx")
        self._write(f"models/pp-ocrv6-medium/rec/{review_server.TEXT_SCAN_RECOGNITION_REVISION}/inference.json")

    def _install_venv_modules(self, venv: str, modules: tuple[str, ...]) -> None:
        for module in modules:
            self._write(f"venvs/{venv}/lib/python3.11/site-packages/{module}/__init__.py")

    def _joycaption_spec(self) -> tuple[dict, Path]:
        model_dir = self.home / "model"
        python = self.home / "venv/bin/python"
        index = {
            "metadata": {"total_size": 1},
            "weight_map": {"layer.0": "model-00001-of-00002.safetensors",
                           "layer.1": "model-00002-of-00002.safetensors"},
        }
        for name, content in (
            ("config.json", "{}"), ("model.safetensors.index.json", json.dumps(index)),
            ("tokenizer.json", "{}"),
        ):
            (model_dir / name).parent.mkdir(parents=True, exist_ok=True)
            (model_dir / name).write_text(content, encoding="utf-8")
        (model_dir / "model-00001-of-00002.safetensors").write_text("x", encoding="utf-8")
        (model_dir / "model-00002-of-00002.safetensors").write_text("x", encoding="utf-8")
        python.parent.mkdir(parents=True, exist_ok=True)
        python.write_text("x", encoding="utf-8")
        for module in ("torch", "transformers"):
            package = self.home / "venv/lib/python3.11/site-packages" / module / "__init__.py"
            package.parent.mkdir(parents=True, exist_ok=True)
            package.write_text("x", encoding="utf-8")
        return {"python": str(python), "modelDir": str(model_dir)}, model_dir

    def test_complete_environment_is_runnable(self) -> None:
        self._install_text_scan()
        report = self.checker().check("text-scan", {})
        self.assertEqual(report["status"], "runnable")
        self.assertTrue(report["canStart"])
        self.assertFalse(report["blocking"])
        self.assertEqual(report["gpu"]["state"], "available")
        self.assertEqual(report["gpu"]["name"], "NVIDIA Test GPU")
        self.assertEqual(report["gpu"]["freeMiB"], 4096)
        self.assertEqual(self.calls, [[
            "nvidia-smi", "--query-gpu=name,memory.total,memory.free", "--format=csv,noheader,nounits",
        ]])

    def test_missing_venv_dependency_blocks_start(self) -> None:
        self._install_text_scan()
        onnx = self.home / ".local/share/image-library/venvs/text-scan/lib/python3.11/site-packages/onnxruntime"
        shutil.rmtree(onnx)
        report = self.checker().check("text-scan", {})
        self.assertEqual(report["status"], "needs_attention")
        self.assertTrue(report["blocking"])
        self.assertIn("依赖", " ".join(item["detail"] for item in report["checks"]))

    def test_missing_site_packages_is_unknown_not_runnable(self) -> None:
        self._write("venvs/text-scan/bin/python")
        self._write(f"models/pp-ocrv6-medium/det/{review_server.TEXT_SCAN_DETECTION_REVISION}/inference.onnx")
        self._write(f"models/pp-ocrv6-medium/det/{review_server.TEXT_SCAN_DETECTION_REVISION}/inference.json")
        self._write(f"models/pp-ocrv6-medium/rec/{review_server.TEXT_SCAN_RECOGNITION_REVISION}/inference.onnx")
        self._write(f"models/pp-ocrv6-medium/rec/{review_server.TEXT_SCAN_RECOGNITION_REVISION}/inference.json")
        report = self.checker().check("text-scan", {})
        self.assertEqual(report["status"], "unknown")
        self.assertFalse(report["blocking"])

    def test_missing_model_blocks_start_with_fix(self) -> None:
        report = self.checker().check("text-scan", {})
        self.assertEqual(report["status"], "needs_attention")
        self.assertTrue(report["blocking"])
        self.assertFalse(report["canStart"])
        failing = [item for item in report["checks"] if item["blocking"]]
        self.assertTrue(failing)
        self.assertIn("text-scan-install", failing[0]["fix"])

    def test_gpu_unknown_when_tool_absent(self) -> None:
        self.gpu_tool = False
        report = self.checker().check("scan", {})
        self.assertFalse(report["blocking"])
        self.assertEqual(report["gpu"]["state"], "unknown")
        self.assertIsNone(report["gpu"]["freeMiB"])

    def test_gpu_timeout_and_unavailable_are_honest(self) -> None:
        self.gpu_tool = True

        def timeout_run(command, **kwargs):
            self.calls.append(list(command))
            raise subprocess.TimeoutExpired(command, 3)

        checker = review_server.PreflightChecker(
            self.tasks, home=self.home, which=self._which, run=timeout_run,
        )
        self.assertEqual(checker.check("scan", {})["gpu"]["state"], "unknown")

        def failed_run(command, **kwargs):
            self.calls.append(list(command))
            return FakeCompleted(1, "")

        checker = review_server.PreflightChecker(
            self.tasks, home=self.home, which=self._which, run=failed_run,
        )
        self.assertEqual(checker.check("scan", {})["gpu"]["state"], "unavailable")

    def test_running_job_is_reported(self) -> None:
        self._install_text_scan()
        self.tasks.process = FakeProcess(running=True)
        self.tasks.job = {"label": "WD 全内容增量证据"}
        report = self.checker().check("text-scan", {})
        self.assertTrue(report["job"]["running"])
        self.assertFalse(report["canStart"])

    def test_unknown_task_is_information_incomplete(self) -> None:
        report = self.checker().check("mystery-task", {})
        self.assertFalse(report["supported"])
        self.assertEqual(report["status"], "unknown")
        self.assertFalse(report["canStart"])

    def test_general_task_is_advisory_not_blocking(self) -> None:
        report = self.checker().check("classify", {})
        self.assertEqual(report["status"], "unknown")
        self.assertFalse(report["blocking"])
        self.assertTrue(report["canStart"])

    def test_existing_spec_is_reused_for_spec_backed_tasks(self) -> None:
        spec, model_dir = self._joycaption_spec()
        with mock.patch.object(review_server, "joycaption_model_spec", return_value=spec):
            self.assertEqual(self.checker().check("joycaption", {})["status"], "runnable")
            (model_dir / "tokenizer.json").unlink()
            self.assertEqual(
                self.checker().check("joycaption", {})["status"], "needs_attention",
            )

    def test_missing_weight_shard_blocks_joycaption(self) -> None:
        spec, model_dir = self._joycaption_spec()
        (model_dir / "model-00002-of-00002.safetensors").unlink()
        with mock.patch.object(review_server, "joycaption_model_spec", return_value=spec):
            report = self.checker().check("joycaption", {})
        self.assertEqual(report["status"], "needs_attention")
        self.assertTrue(report["blocking"])
        self.assertIn("分片", " ".join(item["detail"] for item in report["checks"]))

    def test_unparsable_weight_index_is_unknown_not_runnable(self) -> None:
        spec, model_dir = self._joycaption_spec()
        (model_dir / "model.safetensors.index.json").write_text("not-json", encoding="utf-8")
        with mock.patch.object(review_server, "joycaption_model_spec", return_value=spec):
            report = self.checker().check("joycaption", {})
        self.assertEqual(report["status"], "unknown")
        self.assertFalse(report["blocking"])

    def test_preflight_does_not_write_or_load(self) -> None:
        self._install_text_scan()
        before = sorted(str(path.relative_to(self.home)) for path in self.home.rglob("*"))
        with mock.patch.object(review_server, "joycaption_model_spec") as spec:
            self.checker().check("text-scan", {})
            spec.assert_not_called()
        after = sorted(str(path.relative_to(self.home)) for path in self.home.rglob("*"))
        self.assertEqual(before, after)
        # Only nvidia-smi is ever executed; no model import or inference happens.
        self.assertTrue(all(call[0] == "nvidia-smi" for call in self.calls))

    def test_grouped_catalog_and_preflight_use_measured_work(self) -> None:
        database = self.home / "catalog.sqlite3"
        source = self.home / "source"
        album = source / "docs"
        album.mkdir(parents=True)
        (album / "one.png").write_bytes(b"one")
        (source / "two.jpg").write_bytes(b"two")
        review_server.catalog.command_scan(SimpleNamespace(
            database=str(database), source=str(source), source_identity="fixture",
        ))
        manager = review_server.TaskManager({
            "windowsEntry": "image-library.ps1", "runtimeRoot": str(self.home),
            "database": str(database), "sourceIdentity": "fixture",
            "albums": [{"name": "文档", "path": "docs"}],
        })
        for _ in range(review_server.TIMING_MIN_SAMPLES):
            manager.timings.record_event({
                "type": "item", "unit": "processing", "task": "text-scan", "analysisKind": "text_safety_ocr",
                "seconds": 0.5, "status": "succeeded", "modelId": "fixture", "modelRevision": "1",
                "profileKey": "fixture", "provider": "CUDA",
            })
        specs = manager.task_catalog()
        core = [item for item in specs if not item["advanced"]]
        catalog_workers = {"apple-metadata-import", "reuse-analysis-by-sha256"}
        self.assertEqual(len([item for item in core if item["name"] not in catalog_workers]), 14)
        self.assertTrue(catalog_workers <= {item["name"] for item in core})
        self.assertEqual(core[0]["name"], "ingest")
        self.assertEqual(core[-1]["group"], "整理与诊断")
        by_name = {item["name"]: item for item in specs}
        self.assertEqual(by_name["text-scan"]["label"], "图片文字识别 · PP-OCR")
        self.assertEqual(by_name["text-scan"]["timing"]["itemsPerSecond"], 2)
        self.assertTrue(by_name["florence-tagger"]["allowFull"])
        self.assertTrue(by_name["vlm-safety-arbiter"]["advanced"])
        self.assertTrue(by_name["text-scan-install"]["advanced"])
        self.assertNotIn("text-scan-one", by_name)
        self.tasks = manager
        self._install_text_scan()
        checker = self.checker()
        for limit_value in (0, "", "100000"):
            report = checker.check("text-scan", {"album": "文档", "limit": limit_value}, include_plan=True)
            self.assertTrue(report["canStart"])
            self.assertEqual(report["pendingCount"], 1)
            self.assertEqual(report["plannedCount"], 1)
            self.assertEqual(report["estimatedSeconds"], 0.5)
        self.assertEqual(checker.check("classify", {"album": "文档"}, include_plan=True)["pendingCount"], 1)
        self.assertEqual(checker.check("color-spectrum", {"limit": 1}, include_plan=True)["pendingCount"], 2)
        self.assertEqual(checker.check("color-spectrum", {"limit": 1}, include_plan=True)["plannedCount"], 1)
        self.assertEqual(checker.check("ingest", {"limit": 1}, include_plan=True)["pendingCount"], 2)
        for task in ("text-scan", "color-spectrum", "classify", "vlm-safety-arbiter", "ingest", "scan"):
            for value, expected in (("", "0"), (0, "0"), ("100000", "100000")):
                with self.subTest(task=task, limit=value):
                    command = manager._command(task, {"limit": value})
                    flag = "-Limit" if "-Limit" in command else "--limit"
                    self.assertEqual(command[command.index(flag) + 1], expected)

        from ingest import main as ingest_main

        def worker(command, **_kwargs):
            if Path(command[2]).name == "catalog.py":
                phases.append("scan")
                self.assertIn("scan", command)
                return FakeCompleted(0)
            phases.append("index")
            selection = Path(command[command.index("--ingest-selection") + 1])
            self.assertEqual(len(json.loads(selection.read_text(encoding="utf-8"))), 1)
            selections.append(selection)
            return FakeCompleted(0)

        selections = []
        phases = []
        with mock.patch.object(sys, "argv", [
            "ingest", "--database", str(database), "--source-root", str(source),
            "--source-identity", "fixture", "--preview-root", str(self.home / "preview"), "--limit", "1",
        ]), mock.patch.object(subprocess, "run", side_effect=worker):
            self.assertEqual(ingest_main(), 0)
        self.assertEqual(phases, ["scan"] + ["index"] * 6)
        self.assertEqual(len(set(selections)), 1)
        self.assertFalse(selections[0].exists())

    def test_batch_limit_rejects_non_integer_values(self) -> None:
        for value in (-1, True, 1.9, "1.9", "-1", [], "1e5"):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "非负整数"):
                review_server.task_batch_limit(value)
        self.assertEqual(review_server.task_batch_limit("100000"), 100000)
        self.assertEqual(review_server.catalog.sqlite_limit(10 ** 30), -1)


if __name__ == "__main__":
    unittest.main()
