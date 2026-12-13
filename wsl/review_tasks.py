from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import signal
import sqlite3
import statistics
import subprocess
import threading
import time
import uuid
import blue_eye_scanner
import catalog
import clipstral_index
import apple_metadata_importer
import ocr_semantic_index
import worker_handoff
import semantic_index
import text_scanner
import hq_cache
import timing_events
from contextlib import closing
from pathlib import Path
from typing import Any
from ai_tool_registry import CatalogToolSpec, TOOLS
from ai_tool_runner import upgrade_options
from task_commands import TaskDefinitions, build_command, normalize_relative_path, task_batch_limit
from library_scope import ScopeConnection, restrict
from platform_compat import default_data_root, to_wsl_path, worker_executable
from catalog import utc_now
from task_history import TaskHistory, TaskQueue, task_target_key
from task_timings import TaskTimings, timing_item_count, valid_timing_seconds
from review_common import (
    SHA256_RE,
    WD_MODEL_KEY,
    MARQO_MODEL_REVISION,
    specialized_model_specs,
    _normalize_linux_runtime_path,
    load_album_registry,
)


class TaskManager(TaskDefinitions):
    _marqo_model_revision = MARQO_MODEL_REVISION
    _wd_model_key = WD_MODEL_KEY

    def __init__(self, config: dict[str, Any]) -> None:
        self.windows_entry = str(config["windowsEntry"])
        self.windows_powershell = str(config.get("windowsPowerShell", "pwsh.exe"))
        self.windows_runtime_root = str(config["runtimeRoot"])
        self.runtime_root = _normalize_linux_runtime_path(self.windows_runtime_root)
        self.distribution = str(config.get("distribution", "Ubuntu"))
        self.wsl_prefix = ["wsl.exe", "-d", self.distribution, "--exec"] if os.name == "nt" and config.get("wslHome") else []
        self.worker_home = (
            Path(f"\\\\wsl.localhost\\{self.distribution}" + config["wslHome"].replace("/", "\\"))
            if self.wsl_prefix else Path.home()
        )
        self.database = str(config["database"])
        self.data_root = Path(self.database).expanduser().resolve().parent
        if self.wsl_prefix:
            self.worker_install = self.worker_home / ".local/share/image-library"
        else:
            self.worker_install = self.data_root if (self.data_root / "venvs").is_dir() else default_data_root()
        self.clipstral_python = (str(self.worker_install / "venvs/blue-eye/bin/python") if self.wsl_prefix
                                 else clipstral_index.python_executable(self.worker_install))
        self.ollama_uri = str(config.get("ollamaUri", "http://127.0.0.1:11434")).rstrip("/")
        registry_value = str(config.get("albumRegistryPath", "")).strip()
        self.album_registry_path = Path(registry_value) if registry_value else None
        self.albums = {
            str(item["name"]): str(item.get("path", "")) for item in config.get("albums", [])
        }
        self.scoped_library = bool(config.get("scopedLibrary"))
        self.sub_scope = config.get("subScope", "")
        self.source_id = config.get("sourceId")
        self.windows_library = str(config.get("libraryName") or "default")
        self.ocr_index_path = Path(config["ocrIndexPath"]).expanduser() if config.get("ocrIndexPath") else None
        self.hq_cache_root = Path(config.get("hqCacheRoot", hq_cache.DEFAULT_CACHE_ROOT)).expanduser().resolve()
        self.source_identity = str(config["sourceIdentity"])
        self.preview_root = str(config.get("previewRoot", Path(self.runtime_root) / "preview"))
        self.specialized_models = {item["key"]: item for item in specialized_model_specs(self.worker_install, self.worker_executable)}
        state_root = Path(config.get("taskStateRoot", self.runtime_root))
        self.timings = TaskTimings(state_root / "analysis-timings.json")
        self.history = TaskHistory(state_root / "task-history.json")
        self.worker_run_root = (self.data_root if self.wsl_prefix else state_root.resolve()) / "worker-runs"
        self.worker_pid_file = None
        self.handoff = None
        self.retry_plan_root = state_root / "retry-plans"
        self.retry_plan_root.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.other_running = lambda: None
        self.organizer = None
        self.resolve_target = lambda: None
        self.on_available = self._advance_locked
        self.process: subprocess.Popen[str] | None = None
        self.queue = TaskQueue()
        self._shutting_down = False
        self.collector = None
        self.stopping = threading.Event()
        self.job: dict[str, Any] | None = None
        self._job_started_monotonic: float | None = None
        self._pipeline_step_started: float | None = None
        self._pipeline_typical: list[float] = []
        self._seen_item_events: set[tuple[Any, ...]] = set()

    def worker_executable(self, path):
        return worker_executable(path, self.wsl_prefix)

    def _refresh_albums(self) -> None:
        if self.album_registry_path is None:
            return
        self.albums = {
            item["name"]: item["path"]
            for item in load_album_registry(self.album_registry_path, self.source_identity)
        }

    def task_pending_count(self, name: str, parameters: dict[str, Any], *, details=None) -> int | None:
        if name in self.NO_LIMIT_TASKS or name in {"scan"}:
            return None
        album_name = str(parameters.get("album", "")).strip()
        album = ""
        if album_name and name in self.ALBUM_TASKS:
            self._refresh_albums()
            if album_name not in self.albums:
                raise ValueError("相册名称未注册")
            album = normalize_relative_path(self.albums[album_name])
        extensions = [item.strip() for item in str(parameters.get("extension", "")).split(",") if item.strip()]
        classification = self._classification(parameters)
        scope = self._scope(parameters)
        force = parameters.get("force") is True
        arguments = argparse.Namespace(
            album=album, input_path="", extension=extensions, scope=scope, classification=classification,
            force=force, sha256="", limit=0, random=False, all_content=True,
        )
        database = Path(self.database).expanduser().resolve().as_uri()
        with closing(sqlite3.connect(database + "?mode=ro", uri=True, timeout=4, factory=ScopeConnection)) as connection:
            connection.row_factory = sqlite3.Row
            source_id = catalog.get_source_id(connection, self.source_identity)
            if self.sub_scope:
                restrict(connection, source_id, self.sub_scope)
            if name == "ingest":
                from ingest import pending_shas

                root = connection.execute("SELECT linux_root FROM sources WHERE id = ?", (source_id,)).fetchone()[0]
                return len(pending_shas(connection, source_id, Path(root), Path(self.preview_root)))
            if name == "text-scan":
                arguments.ocr_selection = parameters.get("ocrSelection", "all")
                rules_file = Path(__file__).resolve().parent.parent / "config/text_scan_rules.json"
                rules, rules_sha = text_scanner.load_rules(rules_file)
                signature = text_scanner.scan_signature(
                    rules, parameters.get("orientationMode", "auto"), parameters.get("inputQuality", "auto"),
                )
                revision = text_scanner.analysis_revision(signature, rules_sha)
                return len(text_scanner.select_candidates(connection, source_id, arguments, revision))
            if spec := TOOLS.get(name):
                if isinstance(spec, CatalogToolSpec):
                    if name == apple_metadata_importer.REUSE and details is not None:
                        _, report = apple_metadata_importer.reuse_plan(connection, source_id)
                        details.update(report)
                        return report["matched"]
                    return spec.plan(connection, source_id, parameters)
                classification = catalog.normalize_classification_scope(
                    parameters.get("classification"), spec.default_classification,
                )
                return len(spec.pending(connection, source_id, classification, *upgrade_options(parameters)))
            if name == "hq-cache-build":
                return sum(1 for _ in hq_cache.pending_images(
                    connection, source_id, cache_root=self.hq_cache_root,
                    extensions=hq_cache._extensions(extensions), force=force, scope=scope, classification=classification,
                ))
            if name == "clipstral-index":
                candidates, skipped = clipstral_index.candidate_plan(
                    connection, source_id, parameters.get("mediaMode", "all"),
                    force=force, scope=scope,
                    classification=self._classification({"classification": "all", **parameters}),
                )
                if details is not None:
                    details["scopeSkippedCount"] = skipped
                return len(candidates)
            if name == "ocr-semantic-index":
                state = ocr_semantic_index.index_work_plan(
                    connection, source_id, self.ocr_index_path or ocr_semantic_index.DEFAULT_INDEX_DB, force=force,
                )
                if details is not None:
                    details.update(state)
                return state["pendingCount"]
            if name == "zero-shot-triage":
                return connection.execute(
                    """SELECT COUNT(DISTINCT a.sha256) FROM assets a JOIN asset_embeddings e
                       ON e.source_id = a.source_id AND e.sha256 = a.sha256 AND e.model_id = ?
                       WHERE a.source_id = ? AND a.state = 'active' AND a.media_kind = 'image'
                         AND a.classification_status = 'pending'""",
                    (semantic_index.CLIPSTRAL_MODEL_ID, source_id),
                ).fetchone()[0]
            if name == "preview":
                return connection.execute(
                    "SELECT COUNT(*) FROM assets WHERE source_id = ? AND state = 'active' AND classification_status = 'classified'",
                    (source_id,),
                ).fetchone()[0]
            if name == "wd-tagger":
                from wd_tagger import select_candidates
                return len(select_candidates(connection, source_id, arguments))
            if name in {"aesthetic-scan", "face-scan"}:
                if name == "aesthetic-scan":
                    from aesthetic_scanner import _select_candidates
                    return len(_select_candidates(connection, source_id, 0, force, scope, classification))
                from face_scanner import _select_candidates
                return len(_select_candidates(connection, source_id, 0, force, scope, classification, False))
            if name == "blue-eye-nsfw":
                arguments.videos_only = parameters.get("videosOnly") is True
                arguments.include_videos = parameters.get("includeVideos") is True
                return len(blue_eye_scanner.select_candidates(connection, source_id, arguments))
            if name == "marqo-nsfw":
                import photo_safety_scanner as safety

                return len({row["sha256"] for row in safety.select_candidates(
                    connection, source_id, arguments, *safety.model_spec("marqo"))})
        return None

    _command = build_command

    @staticmethod
    def _reject_internal_parameters(parameters: dict[str, Any]) -> None:
        """Refuse client-supplied internal control fields.

        The public task API must never accept internal keys such as
        ``_retryShaFile``; those are only injected by the server through the
        trusted :meth:`start_retry_plan` path.  Rejecting (rather than silently
        dropping) makes a forged request fail closed.
        """
        reserved = sorted(str(key) for key in parameters if str(key).startswith("_"))
        if reserved:
            raise ValueError(f"任务参数不接受内部字段：{', '.join(reserved)}")

    def _write_retry_plan_locked(self, shas: list[str]) -> Path:
        """Write a content-addressed retry plan inside the task lock.

        The file name is derived from the exact SHA set, so a default retry and
        an ``includeRisky`` retry can never overwrite each other's plan even
        when they share a preview fingerprint.
        """
        payload = "\n".join(sorted(shas)) + "\n"
        content_key = hashlib.sha256(payload.encode("utf-8")).hexdigest()[:32]
        plan_path = self.retry_plan_root / f"plan-{content_key}.sha256"
        temporary = plan_path.with_suffix(plan_path.suffix + ".tmp")
        temporary.write_text(payload, encoding="utf-8")
        os.replace(temporary, plan_path)
        return plan_path

    def start(self, name: str, parameters: Any, *, enqueue: bool = False) -> dict[str, Any]:
        if not isinstance(parameters, dict):
            raise ValueError("任务参数必须是对象")
        self._reject_internal_parameters(parameters)
        with self.lock:
            if self._shutting_down or self.stopping.is_set():
                raise ValueError("复核服务正在关闭")
            if enqueue and name == "scan" and parameters == {"limit": 0, "organize": True}:
                # A lost HTTP response can send the same first-import request twice.
                if self.process is not None and self.job.get("initialScan") and not self.job.get("stopRequested"):
                    return self.snapshot()
                queued = self.queue.find({"scan"}, parameters)
                if queued:
                    return queued
            automatic = self.organizer and self.organizer.running
            if not automatic and (not enqueue or (self.process is None and not self.other_running())):
                return self._launch(name, parameters, None)
            self.queue.check_capacity()
            target = self.resolve_target()
            command = self._command(name, parameters)
            entry = self.queue.enqueue(name, self.TASK_LABELS[name], parameters, command, target=target)
            if automatic:
                self.organizer.yield_to_manual()
            return entry

    def remove_queued(self, job_id: str | None = None) -> dict[str, Any]:
        with self.lock:
            if job_id is None:
                self.queue.clear()
            else:
                self.queue.remove(job_id)
            return {"queue": self.queue.snapshot()}

    def jobs_snapshot(self, *, include_raw=True) -> dict[str, Any]:
        with self.lock:
            current = self.snapshot(include_timing=include_raw)
            return {
                "current": current,
                "occupiedBy": self.other_running(),
                "queue": self.queue.snapshot(),
                "history": [
                    {key: value for key, value in entry.items() if key != "parameters"}
                    | {"canReplay": entry.get("parameters") is not None and entry.get("target") is not None}
                    for entry in self.history.snapshot()["entries"] if entry["status"] != "running"
                ],
            }

    def _advance_locked(self) -> None:
        while (entry := self.queue.pop_next()) is not None:
            try:
                self._launch(entry["name"], entry["parameters"], None, queued=entry)
            except (OSError, ValueError) as error:
                if self.job is None or self.job.get("id") != entry["id"]:
                    now = utc_now()
                    job = {"id": entry["id"], "name": entry["name"], "label": entry["label"],
                           "target": entry.get("target"), "startedAt": now, "finishedAt": now,
                           "status": "failed", "error": str(error)}
                    self.history.start(job, entry["parameters"], replayable=False)
                    self.history.finalize(job)
                    self.job = job
                continue
            return

    def start_retry_plan(self, name: str, parameters: Any, shas: Any) -> dict[str, Any]:
        """Trusted internal entry point for a previewed failure-set retry.

        Only the server calls this with SHAs it derived from its own preview.
        The bounded plan file is written and consumed inside the same task lock,
        so two selections can never race over a shared file, and no
        client-supplied path is accepted.
        """
        if not isinstance(parameters, dict):
            raise ValueError("任务参数必须是对象")
        self._reject_internal_parameters(parameters)
        if not isinstance(shas, (list, tuple, set)):
            raise ValueError("内部续跑计划必须是 SHA-256 列表")
        cleaned: list[str] = []
        for value in shas:
            token = str(value).strip().lower()
            if not SHA256_RE.fullmatch(token):
                raise ValueError("内部续跑计划包含无效 SHA-256")
            if token not in cleaned:
                cleaned.append(token)
        if not cleaned:
            raise ValueError("内部续跑计划为空")
        return self._launch(name, parameters, cleaned)

    def _pipeline_estimate(self, target, parameters):
        limit = task_batch_limit(parameters.get("limit"))
        durations = []
        for entry in self.history.snapshot()["entries"]:
            if (entry["name"] != "ingest" or entry["status"] != "succeeded" or entry.get("partial")
                    or task_target_key(entry.get("target")) != task_target_key(target)
                    or not isinstance(entry.get("parameters"), dict)
                    or task_batch_limit(entry["parameters"].get("limit")) != limit):
                continue
            steps = [step for step in entry.get("steps") or [] if step.get("name") != "color_index"]
            if len(steps) == 4 and all(valid_timing_seconds(step.get("seconds")) for step in steps):
                durations.append([step["seconds"] for step in steps])
            if len(durations) == 5:
                break
        return [statistics.median(samples) for samples in zip(*durations)] if len(durations) >= 3 else []

    def _launch(
        self, name: str, parameters: dict[str, Any], retry_shas: list[str] | None,
        *, queued: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        with self.lock:
            if self._shutting_down or self.stopping.is_set():
                raise ValueError("复核服务正在关闭")
            if self.process is not None or self.other_running():
                raise ValueError("已有任务正在运行")
            target = self.resolve_target()
            if queued and task_target_key(queued.get("target")) != task_target_key(target):
                raise ValueError("排队任务的目标目录已改变，无法启动")
            retry_plan_path = (
                self._write_retry_plan_locked(retry_shas) if retry_shas else None
            )
            command = self._command(name, parameters, retry_plan_path)
            now = utc_now()
            self.job = {
                "id": queued["id"] if queued else uuid.uuid4().hex,
                "name": name,
                "label": self.TASK_LABELS[name],
                "status": "running",
                "startedAt": now,
                "initialScan": name == "scan" and parameters == {"limit": 0, "organize": True},
                "organize": name == "scan" and parameters.get("organize") is True,
                "finishedAt": None,
                "exitCode": None,
                "stopRequested": False,
                "log": [],
                "progress": None,
                "timing": None,
                "timingKey": None,
                "stage": None,
                "totalSeconds": None,
                "workerTotalSeconds": None,
                "target": target,
            }
            if name.startswith("library-transfer"):
                self.job["transferId"] = parameters["transferId"]
            environment = dict(os.environ)
            environment["NO_COLOR"] = "1"
            environment["PYTHONUNBUFFERED"] = "1"
            if target:
                environment.update(
                    IMAGE_LIBRARY_REVIEW_SOURCE_ID=str(target["sourceId"]),
                    IMAGE_LIBRARY_REVIEW_IDENTITY=target["identity"],
                    IMAGE_LIBRARY_REVIEW_CATALOG=str(Path(self.database).expanduser().resolve()),
                    IMAGE_LIBRARY_REVIEW_TARGET=target["directory"],
                )
                if self.sub_scope and name != "scan":
                    environment["IMAGE_LIBRARY_REVIEW_SUB_SCOPE"] = self.sub_scope
            self._seen_item_events = set()
            self._pipeline_step_started = None
            self._pipeline_typical = self._pipeline_estimate(target, parameters) if name == "ingest" else []
            self._job_started_monotonic = time.monotonic()
            self.history.start(self.job, parameters, replayable=not retry_shas and not name.startswith("library-transfer"))
            self.handoff = None
            self.worker_pid_file = None
            if name == "face-scan":
                environment["IMAGE_LIBRARY_FACE_CROP_ROOT"] = str(
                    (self.data_root if self.wsl_prefix else self.worker_install) / "faces",
                )
            if self.wsl_prefix:
                environment.update(
                    IMAGE_LIBRARY_HQ_CACHE_ROOT=str(self.hq_cache_root),
                    IMAGE_LIBRARY_VIDEO_FRAME_CACHE=str(self.data_root / "video-frames-v1"),
                )
            try:
                if name in worker_handoff.TASKS:
                    environment["HF_HUB_OFFLINE"] = "1"
                    environment["IMAGE_LIBRARY_WORKER_ROOT"] = str(self.worker_install)
                    if name == "color-spectrum":
                        from ai_tool_runner import prepare_tool_catalog
                        prepare_tool_catalog(self.database, TOOLS[name])
                    if name == "face-scan":
                        from face_scanner import ensure_face_tables
                        # Detections are published by the model process. Clustering is a core step.
                        with closing(sqlite3.connect(Path(self.database).expanduser())) as db:
                            ensure_face_tables(db)
                    self.handoff = worker_handoff.WorkerHandoff(
                        self.database, self.worker_run_root / self.job["id"],
                        source_id=target["sourceId"] if target else None, scope=self.sub_scope,
                        hq_cache_root=self.hq_cache_root, cross_platform=bool(self.wsl_prefix),
                        index_database=(self.ocr_index_path or ocr_semantic_index.DEFAULT_INDEX_DB)
                        if name == "ocr-semantic-index" else None,
                    )
                    command, environment = self.handoff.prepare(command, environment)
                    if self.wsl_prefix:
                        command = self._wsl_command(command, environment)
                # Native Windows tasks inherit these variables directly, without POSIX env/nice.
                if os.name == "nt" and command[0] in {"env", "nice"}:
                    command = command[command.index("env") + 1:]
                    while "=" in command[0]:
                        key, value = command.pop(0).split("=", 1)
                        environment[key] = value
                self.process = subprocess.Popen(
                    command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                    text=True, encoding="utf-8", errors="replace", bufsize=1,
                    start_new_session=os.name != "nt",
                    creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0,
                    env=environment,
                )
            except (OSError, ValueError, sqlite3.Error) as error:
                if self.handoff:
                    self.handoff.resources.close()
                self.process = None
                self.job["status"] = "failed"
                self.job["finishedAt"] = utc_now()
                self.job["totalSeconds"] = round(time.monotonic() - self._job_started_monotonic, 3)
                self.job["error"] = f"{type(error).__name__}: {error}"
                self.history.finalize(self.job)
                raise ValueError(f"无法启动本地任务进程：{type(error).__name__}") from error
            process = self.process
            job_id = str(self.job["id"])
            task_name = str(self.job["name"])
            self.collector = threading.Thread(
                target=self._run_collector, args=(process, job_id, task_name), daemon=True
            )
            self.collector.start()
            result = json.loads(json.dumps(self.job, ensure_ascii=False))
        return result

    def _wsl_command(self, command, environment):
        self.worker_pid_file = self.handoff.directory / "pid"
        worker_environment = []
        for key, value in environment.items():
            if key.startswith("IMAGE_LIBRARY_") or key in {"PYTHONUNBUFFERED", "NO_COLOR", "HF_HUB_OFFLINE"}:
                worker_environment.append(f"{key}={to_wsl_path(value)}")
        command = [to_wsl_path(value) for value in command]
        if self.job["name"] in {"text-scan", "text-scan-one", "text-pipeline-one"}:
            lock = self.worker_install / "locks/text-scan.lock"
            lock.parent.mkdir(parents=True, exist_ok=True)
            command = ["flock", "-n", to_wsl_path(lock), *command]
        return [
            *self.wsl_prefix, "setsid", "--wait", "bash", "-c",
            'echo $$ > "$1"; shift; exec "$@"', "_", to_wsl_path(self.worker_pid_file),
            "env", *worker_environment, *command,
        ]

    def _signal_task(self, process, sig):
        with self.lock:
            if self.process is not process or process.poll() is not None:
                return True
            pid_file = self.worker_pid_file
        # External control commands must not hold the shared library lock.
        try:
            if pid_file is not None:
                pid = pid_file.read_text(encoding="ascii").strip()
                if not pid.isdecimal() or int(pid) <= 1:
                    return False
                command = [*self.wsl_prefix, "kill", "-s", sig, "--", f"-{pid}"]
            elif os.name == "nt" and sig != "INT":
                command = ["taskkill", "/PID", str(process.pid), "/T", "/F"]
            elif os.name == "nt":
                process.send_signal(signal.CTRL_BREAK_EVENT)
                return True
            else:
                os.killpg(process.pid, getattr(signal, f"SIG{sig}"))
                return True
            return subprocess.run(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                  check=False, timeout=3).returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            return False

    def _run_collector(
        self, process: subprocess.Popen[str], job_id: str, task_name: str,
    ) -> None:
        """Run ``_collect`` but never let a background exception wedge the job.

        If the collector raises (for example a metadata serialization error),
        the job would otherwise stay ``running`` forever.  Capture the error,
        surface it in the job log and finalize the job as failed.
        """
        try:
            self._collect(process, job_id, task_name)
        except Exception as error:  # noqa: BLE001 - collector must not die silently
            message = f"{type(error).__name__}: {error}"
            with self.lock:
                if self.job is not None and self.job.get("id") == job_id:
                    self.job.setdefault("log", []).append(f"采集线程异常：{message}")
                    self.job["collectorError"] = message
            exit_code: Any = process.poll()
            if exit_code is None:
                try:
                    exit_code = process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    self._signal_task(process, "KILL")
                    exit_code = process.wait()
            with self.lock:
                self._finalize_locked(
                    int(exit_code) if isinstance(exit_code, int) else -1, process, job_id,
                )

    def _live_timing_locked(self) -> dict[str, Any] | None:
        if self.job is None:
            return None
        key = self.job.get("timingKey")
        if not key:
            return None
        estimate = self.timings.estimate(str(key))
        if not estimate:
            return None
        stage = self.job.get("stage")
        result: dict[str, Any] = {
            **estimate,
            "stage": stage,
            "totalSeconds": self.job.get("totalSeconds"),
        }
        progress_value = self.job.get("progress")
        loading = bool(stage) and stage.get("state") == "running"
        if progress_value and progress_value.get("total") is not None:
            remaining = max(0, int(progress_value["total"]) - int(progress_value["current"]))
            result["remaining"] = remaining
            # Parallel pipeline depth makes the stored wall latency overlap, so it
            # cannot be multiplied by the remaining count as serial throughput.
            if not loading and not estimate.get("parallel"):
                result["etaSeconds"] = round(estimate["averageSeconds"] * remaining, 1)
        return result

    def _record_progress_event(self, event):
        job = self.job
        kind = event.get("type")
        if kind == "pipeline":
            step = {"name": event["step"], "index": event["index"], "total": event["total"],
                    "state": event["state"], "exitCode": event.get("exitCode"), "seconds": event.get("seconds")}
            steps = job.setdefault("steps", [])
            if step["state"] == "start":
                steps.append(step)
                job["pipelineStep"] = step
                self._pipeline_step_started = time.monotonic()
                job["progress"] = job["stage"] = job["timing"] = job["timingKey"] = None
            elif steps and steps[-1]["name"] == step["name"]:
                steps[-1].update(step)
                if step["state"] == "failed":
                    job.setdefault("failureStage", step["name"])
                    job.setdefault("error", f"{step['name']}: 退出码 {step['exitCode']}")
            return
        step = job.get("pipelineStep")
        outcome = step if step is not None else job.setdefault("counts", {})
        if kind == "progress":
            for field, key in (("checked", "current"), ("written", "written"), ("failed", "failed"), ("skipped", "skipped")):
                value = event.get(key)
                if type(value) is int and value >= 0:
                    outcome[field] = value
            if isinstance(event.get("writtenByType"), dict):
                outcome["writtenByType"] = {key: value for key, value in event["writtenByType"].items()
                                            if type(value) is int and value >= 0}
            if type(event.get("current")) is int:
                job["progress"] = {"current": event["current"], "total": event.get("total")}
        elif kind == "item":
            status = event.get("status")
            count = timing_item_count(event)
            field = {"succeeded": "written", "failed": "failed", "skipped": "skipped"}.get(status)
            if field is not None:
                for key in ("checked", "written", "failed", "skipped"):
                    outcome.setdefault(key, 0)
                outcome[field] += count
                if event.get("checked", True):
                    outcome["checked"] += count
        if outcome.get("failed"):
            failure_stage = step["name"] if step else (job.get("stage") or {}).get("name") or "process"
            job.setdefault("failureStage", failure_stage)
        if event.get("status") == "failed" and event.get("errorCode"):
            job.setdefault("error", str(event["errorCode"])[:120])
        sha = event.get("sha256")
        if isinstance(sha, str) and SHA256_RE.fullmatch(sha):
            sample = {"sha256": sha, "status": event.get("status"), "errorCode": str(event.get("errorCode", ""))[:120]}
            samples = job.setdefault("samples", [])
            samples[:] = [item for item in samples if item["sha256"] != sha]
            samples.append(sample)
            for status, cap in (("failed", 8), ("succeeded", 4), ("skipped", 4)):
                subset = [item for item in samples if item["status"] == status]
                if len(subset) > cap:
                    samples.remove(subset[0])
        if step is not None:
            job["outcome"] = {key: sum(item.get(key, 0) for item in job["steps"])
                              for key in ("checked", "written", "failed", "skipped")
                              if any(key in item for item in job["steps"])}
        else:
            job["outcome"] = outcome

    def _handle_timing_event(
        self, raw: str, process: subprocess.Popen[str], job_id: str,
    ) -> None:
        try:
            event = json.loads(raw)
        except ValueError:
            return
        if not isinstance(event, dict):
            return
        etype = str(event.get("type", ""))
        with self.lock:
            if self.process is not process or self.job is None or self.job.get("id") != job_id:
                return
            if etype == "item":
                dedupe = (
                    str(event.get("analysisKind", "")), event.get("index"),
                    event.get("total"), str(event.get("task", "")),
                )
                if event.get("index") is not None and dedupe in self._seen_item_events:
                    return
                if event.get("index") is not None:
                    self._seen_item_events.add(dedupe)
                self._record_progress_event(event)
                key = self.timings.record_event(event)
                self.history.record_event(job_id, event)
                if key:
                    self.job["timingKey"] = key
                index, total = event.get("index"), event.get("total")
                if type(index) is int:
                    self.job["progress"] = {"current": index, "total": total}
                self.job["lastItemStatus"] = str(event.get("status", ""))
                self.job["timing"] = self._live_timing_locked()
            elif etype in {"progress", "pipeline", "sample"}:
                self._record_progress_event(event)
            elif etype == "stage":
                stage = str(event.get("stage", ""))
                state = str(event.get("state", ""))
                if state == "start":
                    self.job["stage"] = {"name": stage, "state": "running", "startedAt": utc_now()}
                elif state == "end":
                    self.job["stage"] = {
                        "name": stage, "state": "done", "seconds": event.get("seconds"),
                        "finishedAt": utc_now(),
                    }
                    self.history.record_stage(job_id, stage, state, event.get("seconds"))
                    if stage == "load" and self.job.get("pipelineStep") is not None:
                        self.job["pipelineStep"]["modelLoadSeconds"] = event.get("seconds")
                self.job["timing"] = self._live_timing_locked()
            elif etype == "run":
                self.job["workerTotalSeconds"] = event.get("totalSeconds")

    def _collect(self, process: subprocess.Popen[str], job_id: str, task_name: str) -> None:
        if self.handoff:
            with self.handoff.collecting():
                exit_code = self._collect_output(process, job_id)
            if task_name == "face-scan":
                from face_scanner import cluster_pending_faces

                result = cluster_pending_faces(self.handoff.database, self.source_identity)
                if result:
                    with self.lock:
                        self.job["log"].append(
                            f"Face clustering complete: faces={result['faces']}; clusters={result['clusters']}"
                        )
            if task_name == "clipstral-index":
                semantic_index.zero_shot_triage(
                    self.handoff.database, self.source_identity, indexed_since=self.job["startedAt"],
                )
        else:
            exit_code = self._collect_output(process, job_id)
        with self.lock:
            self._finalize_locked(exit_code, process, job_id)

    def _collect_output(self, process: subprocess.Popen[str], job_id: str) -> int:
        ansi = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
        progress = re.compile(r"\[(\d+)\s*/\s*(\d+)\]")
        for line in process.stdout or ():
            cleaned = ansi.sub("", line.rstrip("\r\n"))
            structured = cleaned.startswith(timing_events.EVENT_PREFIX)
            if structured:
                self._handle_timing_event(
                    cleaned[len(timing_events.EVENT_PREFIX):].strip(), process, job_id
                )
            match = progress.search(cleaned)
            with self.lock:
                if self.process is process and self.job is not None and self.job.get("id") == job_id:
                    detailed = self.job.setdefault("detailedLog", self.job["log"].copy())
                    detailed.append(cleaned)
                    del detailed[:-1200]
                    if structured:
                        continue
                    if self.job["name"] == "zero-shot-triage" and cleaned.startswith('{"status": "complete", "triaged":'):
                        counts = json.loads(cleaned)["counts"]
                        cleaned = " · ".join(
                            f"{catalog.MAIN_CATEGORY_LABELS[category]} {count}"
                            for category, count in sorted(counts.items(), key=lambda pair: -pair[1]) if count
                        )
                        self.job["triageSummary"] = cleaned
                        if not cleaned:
                            continue
                    self.job["log"].append(cleaned)
                    del self.job["log"][:-1200]
                    if match:
                        current = int(match.group(1))
                        total = int(match.group(2))
                        if total > 0 and 0 < current <= total:
                            self.job["progress"] = {"current": current, "total": total}
                            self.job["timing"] = self._live_timing_locked()
        exit_code = process.wait()
        close_stream = getattr(process.stdout, "close", None)
        if callable(close_stream):
            try:
                close_stream()
            except (OSError, ValueError):
                pass
        return exit_code

    def _finalize_locked(
        self, exit_code: int, process: subprocess.Popen[str] | None = None,
        job_id: str | None = None,
    ) -> None:
        if (
            self.job is None or self.job.get("status") != "running"
            or (process is not None and self.process is not process)
            or (job_id is not None and self.job.get("id") != job_id)
        ):
            return
        self.job["exitCode"] = exit_code
        self.job["finishedAt"] = utc_now()
        self.job["status"] = (
            "failed" if self.job.get("collectorError") else
            "stopped" if self.job["stopRequested"] else
            "succeeded" if exit_code == 0 else "failed"
        )
        if self._job_started_monotonic is not None:
            self.job["totalSeconds"] = round(time.monotonic() - self._job_started_monotonic, 3)
        outcome = self.job.get("outcome") or {}
        self.job["partial"] = bool((outcome.get("failed") and self.job["status"] == "succeeded")
                                   or (outcome.get("written") and self.job["status"] == "failed"))
        if self.job.get("pipelineStep", {}).get("state") == "start":
            self.job["pipelineStep"]["state"] = self.job["status"]
            if self.job["status"] == "failed":
                self.job.setdefault("failureStage", self.job["pipelineStep"]["name"])
        if exit_code and not self.job["stopRequested"]:
            self.job.setdefault("error", f"任务进程退出码 {exit_code}")
        try:
            self.timings.record_run_key(str(self.job.get("timingKey") or ""))
        except OSError as error:
            self.job.setdefault("log", []).append(f"耗时统计保存失败：{error}")
        try:
            self.history.finalize(self.job)
            if self.history.last_error:
                self.job.setdefault("log", []).append(f"任务历史写入失败：{self.history.last_error}")
        finally:
            self.process = None
            self.on_available()

    def _escalate_cancel(self, process, job_id):
        for sig in ("INT", "TERM", "KILL"):
            deadline = time.monotonic() + 5
            sent = False
            while time.monotonic() < deadline:
                with self.lock:
                    if self.process is not process or self.job["id"] != job_id or process.poll() is not None:
                        return
                # WSL may still be starting and have no PID file yet.
                if not sent:
                    sent = self._signal_task(process, sig)
                if sent and sig == "KILL":
                    return
                time.sleep(0.25)

    def snapshot(self, *, include_timing: bool = False) -> dict[str, Any]:
        with self.lock:
            if self.job is None:
                return {"status": "idle", "log": []}
            result = json.loads(json.dumps(self.job, ensure_ascii=False))
            step = result.get("pipelineStep")
            if result["status"] == "running" and step and self._pipeline_typical and self._pipeline_step_started is not None:
                index = step["index"] - 1
                elapsed = time.monotonic() - self._pipeline_step_started
                remaining = sum(self._pipeline_typical[index + 1:])
                if step["state"] == "start":
                    remaining += max(0, self._pipeline_typical[index] - elapsed)
                if remaining:
                    result["overallEtaSeconds"] = round(remaining, 1)
            detailed = result.pop("detailedLog", None)
            if include_timing and detailed is not None:
                result["log"] = detailed
            return result

    def cancel(self) -> dict[str, Any]:
        with self.lock:
            process = self.process
            if process is None or self.job is None or self.job.get("stopRequested"):
                return self.snapshot()
            if self.handoff:
                try:
                    self.handoff.stop()
                except OSError as error:
                    self.job.setdefault("log", []).append(f"停止标记写入失败：{error}")
            self.job["stopRequested"] = True
            job_id = str(self.job["id"])
            threading.Thread(target=self._escalate_cancel, args=(process, job_id), daemon=True).start()
        return self.snapshot()

    def shutdown(self) -> None:
        with self.lock:
            self._shutting_down = True
            self.queue.clear()
            self.cancel()
