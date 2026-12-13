"""Persistent run history and the in-memory review task queue."""

from __future__ import annotations

import json
import os
import re
import threading
import uuid
from pathlib import Path
from typing import Any

from catalog import utc_now
from task_timings import timing_item_count, valid_timing_seconds


TASK_HISTORY_MAX = 50
_TASK_HISTORY_FIELDS = (
    "id", "name", "label", "status", "startedAt", "finishedAt", "exitCode",
    "totalSeconds", "workerTotalSeconds", "loadSeconds", "processingSeconds",
    "processingSecondsKind", "pipelineDepth",
    "successCount", "failureCount", "skippedCount", "countsKnown",
    "classification", "scope", "album", "extension", "modelKey",
    "profileKey", "modelId", "modelRevision", "stage", "failureStage",
    "summary", "partial", "reconciled", "parameters", "eventSummary", "target", "error",
    "checkedCount", "writtenByType", "steps", "samples", "rawLogAvailable",
)
_TASK_REPLAY_PARAMETERS = frozenset("""
    album batchId classification depth disputeMode extension force gpuLimit inputQuality itemIds
    includeVideos limit manifestPaths mediaMode modelKey ocrMaxSide ocrSelection orientationMode path performance
    performanceMode previewLimit previewTotal processedWidth organize random retry scope sha256 sourceTier videosOnly
""".split())


def task_target_key(target):
    return tuple(target.get(key) for key in ("sourceId", "identity", "subScope", "directory")) if target else None


class TaskHistory:
    """Bounded, atomic metadata history of the most recent local jobs.

    Store replay inputs and structured summaries. Raw worker output is
    retrieved separately on request. A corrupt file degrades to an empty
    history, and a job left ``running`` by a previous process is shown as
    interrupted/unverified instead of a fabricated success.
    """

    def __init__(self, path: Path, *, reconcile: bool = True) -> None:
        self.path = path
        self.lock = threading.Lock()
        self.entries: list[dict[str, Any]] = []
        self.last_error = ""
        self._load()
        if reconcile:
            self._mark_interrupted_locked()

    def _load(self) -> None:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if not isinstance(raw, dict) or not isinstance(raw.get("entries"), list):
            return
        for value in raw["entries"]:
            if not isinstance(value, dict) or not value.get("id"):
                continue
            entry = {field: value.get(field) for field in _TASK_HISTORY_FIELDS}
            self.entries.append(entry)
        self.entries = self.entries[:TASK_HISTORY_MAX]

    @staticmethod
    def _serializable(entry: dict[str, Any]) -> dict[str, Any]:
        """Coerce every stored field to a JSON primitive.

        The server may attach ``Mock`` values in tests, and a future caller
        could pass an unexpected object; the history must never crash the
        collector thread or persist a non-serializable value.
        """
        text_fields = {
            "id", "name", "label", "status", "startedAt", "finishedAt",
            "classification", "scope", "album", "extension", "modelKey",
            "profileKey", "modelId", "modelRevision", "stage", "failureStage", "summary",
            "processingSecondsKind", "error",
        }
        number_fields = {
            "totalSeconds", "workerTotalSeconds", "loadSeconds", "processingSeconds",
            "successCount", "failureCount", "skippedCount", "pipelineDepth", "checkedCount",
        }
        bool_fields = {"countsKnown", "partial", "reconciled", "rawLogAvailable"}
        safe: dict[str, Any] = {}
        for field in _TASK_HISTORY_FIELDS:
            value = entry.get(field)
            try:
                if field in text_fields:
                    safe[field] = value if value is None else str(value)
                elif field in number_fields:
                    safe[field] = value if isinstance(value, (int, float)) and not isinstance(value, bool) else None
                elif field in bool_fields:
                    safe[field] = bool(value)
                elif field == "exitCode":
                    safe[field] = value if isinstance(value, int) and not isinstance(value, bool) else None
                elif field in {"parameters", "target", "writtenByType"}:
                    safe[field] = value if isinstance(value, dict) else None
                elif field in {"eventSummary", "steps", "samples"}:
                    safe[field] = value if isinstance(value, list) else None
                else:
                    safe[field] = value if value is None or isinstance(value, (str, int, float, bool)) else None
            except Exception:
                safe[field] = None
        return safe

    def _save_locked(self) -> None:
        payload = {
            "version": 1,
            "entries": [self._serializable(entry) for entry in self.entries[:TASK_HISTORY_MAX]],
        }
        temporary = self.path.with_suffix(self.path.suffix + ".tmp")
        try:
            temporary.parent.mkdir(parents=True, exist_ok=True)
            temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(temporary, self.path)
            self.last_error = ""
        except Exception as error:  # noqa: BLE001 - persistence must never wedge the job
            # A history write failure must never crash the collector or hold the
            # job in ``running``; record it so the caller can surface it.
            self.last_error = f"{type(error).__name__}: {error}"
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass

    def _mark_interrupted_locked(self) -> None:
        changed = False
        for entry in self.entries:
            if str(entry.get("status")) == "running":
                entry["status"] = "interrupted"
                entry["reconciled"] = False
                entry["summary"] = "中断：服务曾重启，状态待核实；已完成项不重复分析"
                changed = True
        if changed:
            self._save_locked()

    @staticmethod
    def _entry_id(job_id: Any) -> str:
        return str(job_id or "")

    @staticmethod
    def _replay_parameters(parameters: dict[str, Any]) -> dict[str, Any] | None:
        replay = {}
        for key in _TASK_REPLAY_PARAMETERS.intersection(parameters):
            value = parameters[key]
            if type(value) in (str, int, float, bool, type(None)):
                replay[key] = value
            elif key == "itemIds" and isinstance(value, list) and all(type(item) in (str, int) for item in value):
                replay[key] = value.copy()
            else:
                return None
        return replay

    def start(self, job: dict[str, Any], parameters: dict[str, Any], replayable: bool = True) -> None:
        entry = {field: None for field in _TASK_HISTORY_FIELDS}
        entry.update({
            "id": self._entry_id(job.get("id")),
            "name": str(job.get("name", "")),
            "label": str(job.get("label", "")),
            "status": "running",
            "startedAt": job.get("startedAt"),
            "target": job.get("target"),
            "successCount": 0, "failureCount": 0, "skippedCount": 0,
            "countsKnown": False, "partial": False, "reconciled": False,
            "processingSecondsKind": "cumulative-item",
            "pipelineDepth": parameters.get("depth"),
            "classification": parameters.get("classification") or "",
            "scope": parameters.get("scope") or "",
            "album": parameters.get("album") or "",
            "extension": parameters.get("extension") or "",
            "modelKey": parameters.get("modelKey") or "",
            "summary": "正在运行",
            "parameters": self._replay_parameters(parameters) if replayable else None,
        })
        with self.lock:
            self.entries = [entry, *[value for value in self.entries if value.get("id") != entry["id"]]]
            self.entries = self.entries[:TASK_HISTORY_MAX]
            self._save_locked()

    def _find_locked(self, job_id: str) -> dict[str, Any] | None:
        return next((value for value in self.entries if str(value.get("id")) == job_id), None)

    def record_event(self, job_id: str, event: dict[str, Any]) -> None:
        if str(event.get("type", "")).strip() != "item":
            return
        status = str(event.get("status", "")).strip()
        count = timing_item_count(event)
        with self.lock:
            entry = self._find_locked(self._entry_id(job_id))
            if entry is None:
                return
            entry["countsKnown"] = True
            if status == "succeeded":
                entry["successCount"] = int(entry.get("successCount") or 0) + count
            elif status == "failed":
                entry["failureCount"] = int(entry.get("failureCount") or 0) + count
            else:
                entry["skippedCount"] = int(entry.get("skippedCount") or 0) + count
            seconds = valid_timing_seconds(event.get("seconds"))
            if seconds is not None and status in {"succeeded", "failed"}:
                entry["processingSeconds"] = round(
                    float(entry.get("processingSeconds") or 0) + seconds * count, 3
                )
            for source, target in (
                ("profileKey", "profileKey"), ("modelId", "modelId"),
                ("modelRevision", "modelRevision"),
            ):
                value = str(event.get(source, "")).strip()
                if value:
                    entry[target] = value
            self._save_locked()

    def record_stage(self, job_id: str, stage: str, state: str, seconds: Any) -> None:
        if stage != "load" or state != "end":
            return
        with self.lock:
            entry = self._find_locked(self._entry_id(job_id))
            if entry is None:
                return
            value = valid_timing_seconds(seconds)
            if value is not None:
                entry["loadSeconds"] = value
            self._save_locked()

    def finalize(self, job: dict[str, Any]) -> None:
        job_id = self._entry_id(job.get("id"))
        status = str(job.get("status", ""))
        with self.lock:
            entry = self._find_locked(job_id)
            if entry is None:
                return
            entry["status"] = status
            entry["finishedAt"] = job.get("finishedAt")
            entry["exitCode"] = job.get("exitCode")
            entry["totalSeconds"] = job.get("totalSeconds")
            entry["workerTotalSeconds"] = job.get("workerTotalSeconds")
            entry["error"] = job.get("error") or job.get("collectorError")
            entry["stage"] = str((job.get("stage") or {}).get("name") or "") or None
            outcome = job.get("outcome") or {}
            for field, key in (("checkedCount", "checked"), ("successCount", "written"),
                               ("failureCount", "failed"), ("skippedCount", "skipped"),
                               ("writtenByType", "writtenByType")):
                if outcome.get(key) is not None:
                    entry[field] = outcome[key]
            if any(outcome.get(key) is not None for key in ("written", "failed", "skipped")):
                entry["countsKnown"] = True
            entry["steps"] = job.get("steps")
            entry["samples"] = job.get("samples")
            entry["rawLogAvailable"] = self._save_log(job)
            success = int(entry.get("successCount") or 0)
            failure = int(entry.get("failureCount") or 0)
            skipped = int(entry.get("skippedCount") or 0)
            known = bool(entry.get("countsKnown"))
            entry["failureStage"] = job.get("failureStage") or (entry["stage"] if failure or status == "failed" else None)
            entry["partial"] = (failure > 0 and status == "succeeded") or (success > 0 and status == "failed")
            entry["reconciled"] = not job.get("collectorError")
            entry["summary"] = (self._summary(status, known, success, failure, skipped)
                                if entry["reconciled"] else "结果收尾失败，请核实已写入的批次")
            entry["eventSummary"] = [
                *([f"模型加载 {entry['loadSeconds']:.2f} 秒"] if entry.get("loadSeconds") is not None else []),
                entry["summary"],
                *([job["triageSummary"]] if job.get("triageSummary") else []),
                *([f"退出码 {entry['exitCode']}"] if type(entry["exitCode"]) is int else []),
            ]
            self._save_locked()

    def _save_log(self, job):
        lines = job.get("detailedLog") or job.get("log")
        if not isinstance(lines, list) or not lines or not re.fullmatch(r"[0-9a-f]{32}", str(job.get("id", ""))):
            return False
        directory = self.path.parent / "task-logs"
        target = directory / (job["id"] + ".log")
        try:
            directory.mkdir(mode=0o700, exist_ok=True)
            with target.open("w", encoding="utf-8") as stream:
                for line in lines[-1200:]:
                    stream.write(str(line)[:2048] + "\n")
            return True
        except OSError:
            return False

    def read_log(self, job_id):
        with self.lock:
            entry = self._find_locked(job_id)
            if not re.fullmatch(r"[0-9a-f]{32}", job_id) or not entry or not entry.get("rawLogAvailable"):
                raise ValueError("此任务没有可回查的原始日志")
            return (self.path.parent / "task-logs" / (job_id + ".log")).read_text(encoding="utf-8")

    @staticmethod
    def _summary(status: str, known: bool, success: int, failure: int, skipped: int) -> str:
        if not known:
            return {
                "succeeded": "已完成（未采集逐项明细）",
                "failed": "任务失败",
                "stopped": "已停止",
                "interrupted": "中断：状态待核实",
            }.get(status, "已结束（明细未知）")
        detail = f"已写入 {success} 条"
        if failure:
            detail += f"，失败 {failure} 项"
        if skipped:
            detail += f"，跳过 {skipped} 项"
        if status == "succeeded" and failure == 0:
            return f"已完成：{detail}"
        if status == "succeeded" and failure > 0:
            return f"部分完成：{detail}"
        if status == "stopped":
            return f"已停止：{detail}"
        return f"收尾失败：{detail}" if success or failure else "任务失败"

    def snapshot(self) -> dict[str, Any]:
        with self.lock:
            return {
                "version": 1,
                "entries": [self._serializable(value) for value in self.entries],
            }

    def replay(self, job_id: str, *, target=None, require_target=False) -> tuple[str, dict[str, Any]]:
        with self.lock:
            entry = self._find_locked(job_id)
            if entry is None or entry["status"] == "running" or not isinstance(entry.get("parameters"), dict):
                raise ValueError("此记录没有可复用的任务参数")
            if require_target and not entry.get("target"):
                raise ValueError("旧历史缺少可核实的目标目录")
            if entry.get("target") is not None and task_target_key(entry["target"]) != task_target_key(target):
                raise ValueError("历史任务的目标目录已改变，无法重跑")
            return str(entry["name"]), dict(entry["parameters"])


class TaskQueue:
    """FIFO of pending jobs, accessed under the task manager's lock."""

    def __init__(self) -> None:
        self._entries: list[dict[str, Any]] = []

    def check_capacity(self) -> None:
        if len(self._entries) >= 100:
            raise ValueError("待跑队列已满")

    def enqueue(
        self, name: str, label: str, parameters: dict[str, Any], command: list[str], *, target=None,
    ) -> dict[str, Any]:
        entry = {
            "id": uuid.uuid4().hex, "name": name, "label": label,
            "status": "queued", "queuedAt": utc_now(), "parameters": dict(parameters),
            "command": command, "target": target,
        }
        self._entries.append(entry)
        return self._public_item(entry)

    @staticmethod
    def _public_item(entry: dict[str, Any]) -> dict[str, Any]:
        item = {key: entry[key] for key in ("id", "name", "label", "status", "queuedAt")}
        item["limit"] = entry["parameters"].get("limit")
        if entry["target"] is not None:
            item["target"] = entry["target"]
        return item

    def find(self, names, parameters):
        return next((self._public_item(entry) for entry in self._entries
                     if entry["name"] in names and all(entry["parameters"].get(key) == value
                                                      for key, value in parameters.items())), None)

    def remove(self, job_id: str) -> None:
        for index, entry in enumerate(self._entries):
            if entry["id"] == job_id:
                self._entries.pop(index)
                return
        raise ValueError("任务已开始或不在待跑队列中")

    def clear(self) -> None:
        self._entries.clear()

    def snapshot(self) -> list[dict[str, Any]]:
        return [self._public_item(entry) for entry in self._entries]

    def next_at(self):
        return self._entries[0]["queuedAt"] if self._entries else None

    def next_name(self) -> str | None:
        return self._entries[0]["name"] if self._entries else None

    def pop_next(self) -> dict[str, Any] | None:
        return self._entries.pop(0) if self._entries else None
