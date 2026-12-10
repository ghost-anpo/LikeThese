"""Persistent timing samples and estimates from review task workers."""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import Any

import timing_events
from catalog import utc_now


TIMING_MIN_SAMPLES = 10
TIMING_WINDOW = 50
TIMING_MAX_SAMPLES = 200


def valid_timing_seconds(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)) and 0 < float(value) < 3600:
        return round(float(value), 3)
    return None


def timing_item_count(event: dict[str, Any]) -> int:
    """A batch event can report one mean duration for several items."""
    count = event.get("itemCount")
    return count if type(count) is int and count > 0 else 1


class TaskTimings:
    """Persistent per-item durations keyed by exact model identity.

    New samples come from dedicated structured worker events.  The previous
    task-keyed ``analysis-timings.json`` stays readable: those samples are
    exposed as legacy line-interval estimates and are never folded into the
    identity-keyed samples or used for ETA.
    """

    def __init__(self, path: Path) -> None:
        self.path = path
        self.lock = threading.Lock()
        self.entries: dict[str, dict[str, Any]] = {}
        self.legacy: dict[str, dict[str, Any]] = {}
        self._load()

    def _empty_entry(self) -> dict[str, Any]:
        return {
            "analysisKind": "", "modelId": "", "modelRevision": "", "profileKey": "",
            "provider": "", "unit": timing_events.UNIT_PROCESSING,
            "pipelineDepth": 1,
            "samples": [], "failures": [], "items": 0, "successes": 0,
            "failureCount": 0, "skippedCount": 0, "runs": 0,
            "totalSeconds": 0.0, "updatedAt": "", "taskAliases": [],
            "unknownIdentity": False,
        }

    def _empty_legacy(self) -> dict[str, Any]:
        return {"samples": [], "runs": 0, "items": 0, "totalSeconds": 0.0, "updatedAt": ""}

    def _load(self) -> None:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if not isinstance(raw, dict):
            return
        try:
            version = int(raw.get("version", 0) or 0)
        except (TypeError, ValueError):
            version = 0
        if version >= 2 and isinstance(raw.get("entries"), dict):
            for key, value in raw["entries"].items():
                if isinstance(value, dict):
                    entry = self._empty_entry()
                    entry.update(value)
                    self.entries[str(key)] = entry
            legacy = raw.get("legacy")
            if isinstance(legacy, dict):
                for key, value in legacy.items():
                    if isinstance(value, dict):
                        self.legacy[str(key)] = value
            return
        # Old task-keyed file: keep it only as legacy line-interval estimates.
        for name, value in raw.items():
            if isinstance(value, dict):
                self.legacy[str(name)] = value

    def _save_locked(self) -> None:
        payload = {"version": 2, "entries": self.entries, "legacy": self.legacy}
        temporary = self.path.with_suffix(self.path.suffix + ".tmp")
        temporary.parent.mkdir(parents=True, exist_ok=True)
        temporary.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        os.replace(temporary, self.path)

    def record_item(self, task: str, seconds: float) -> None:
        """Legacy direct sampling; kept for old callers and compatibility tests."""
        if valid_timing_seconds(seconds) is None:
            return
        with self.lock:
            entry = self.legacy.setdefault(task, self._empty_legacy())
            samples = entry.setdefault("samples", [])
            samples.append(round(float(seconds), 3))
            entry["samples"] = samples[-TIMING_MAX_SAMPLES:]
            entry["items"] = int(entry.get("items", 0)) + 1
            entry["totalSeconds"] = round(float(entry.get("totalSeconds", 0)) + float(seconds), 3)
            entry["updatedAt"] = utc_now()
            self._save_locked()

    def record_run(self, task: str) -> None:
        with self.lock:
            entry = self.legacy.setdefault(task, self._empty_legacy())
            entry["runs"] = int(entry.get("runs", 0)) + 1
            entry["updatedAt"] = utc_now()
            self._save_locked()

    @staticmethod
    def event_key(event: dict[str, Any]) -> tuple[str, bool]:
        kind = str(event.get("analysisKind", "")).strip()
        if not kind:
            return "unknown", True
        parts = [
            kind,
            str(event.get("modelId", "")).strip(),
            str(event.get("modelRevision", "")).strip(),
            str(event.get("profileKey", "")).strip(),
            str(event.get("provider", "")).strip(),
            str(event.get("unit", timing_events.UNIT_PROCESSING)).strip() or timing_events.UNIT_PROCESSING,
            str(TaskTimings.pipeline_depth(event)),
        ]
        return "|".join(parts), False

    @staticmethod
    def pipeline_depth(event: dict[str, Any]) -> int:
        """Parallel pipeline depth; wall latency at depth > 1 is not serial."""
        try:
            return max(1, int(event.get("pipelineDepth", 1) or 1))
        except (TypeError, ValueError):
            return 1

    def record_event(self, event: dict[str, Any]) -> str | None:
        if str(event.get("type", "")).strip() != "item":
            return None
        key, unknown = self.event_key(event)
        status = str(event.get("status", "")).strip()
        seconds = valid_timing_seconds(event.get("seconds"))
        task = str(event.get("task", "")).strip()
        count = timing_item_count(event)
        with self.lock:
            entry = self.entries.setdefault(key, self._empty_entry())
            entry["analysisKind"] = str(event.get("analysisKind", "")).strip()
            entry["modelId"] = str(event.get("modelId", "")).strip()
            entry["modelRevision"] = str(event.get("modelRevision", "")).strip()
            entry["profileKey"] = str(event.get("profileKey", "")).strip()
            entry["provider"] = str(event.get("provider", "")).strip()
            entry["unit"] = str(event.get("unit", timing_events.UNIT_PROCESSING)).strip() or timing_events.UNIT_PROCESSING
            entry["pipelineDepth"] = self.pipeline_depth(event)
            entry["unknownIdentity"] = bool(entry.get("unknownIdentity")) or unknown
            if task and task not in entry.get("taskAliases", []):
                entry.setdefault("taskAliases", []).append(task)
            entry["items"] = int(entry.get("items", 0)) + count
            if status == "succeeded":
                entry["successes"] = int(entry.get("successes", 0)) + count
                if seconds is not None:
                    samples = entry.setdefault("samples", [])
                    samples.extend([seconds] * min(count, TIMING_MAX_SAMPLES))
                    entry["samples"] = samples[-TIMING_MAX_SAMPLES:]
                    entry["totalSeconds"] = round(float(entry.get("totalSeconds", 0)) + seconds * count, 3)
            elif status == "failed":
                entry["failureCount"] = int(entry.get("failureCount", 0)) + count
                if seconds is not None:
                    failures = entry.setdefault("failures", [])
                    failures.extend([seconds] * min(count, TIMING_MAX_SAMPLES))
                    entry["failures"] = failures[-TIMING_MAX_SAMPLES:]
            else:
                entry["skippedCount"] = int(entry.get("skippedCount", 0)) + count
            entry["updatedAt"] = utc_now()
            self._save_locked()
        return key

    def record_run_key(self, key: str) -> None:
        if not key:
            return
        with self.lock:
            if key in self.entries:
                entry = self.entries[key]
                entry["runs"] = int(entry.get("runs", 0)) + 1
                entry["updatedAt"] = utc_now()
            else:
                legacy = self.legacy.setdefault(key, self._empty_legacy())
                legacy["runs"] = int(legacy.get("runs", 0)) + 1
                legacy["updatedAt"] = utc_now()
            self._save_locked()

    def _valid_samples(self, entry: dict[str, Any]) -> list[float]:
        return [
            float(value) for value in entry.get("samples", [])
            if valid_timing_seconds(value) is not None
        ]

    def _window_estimate(self, samples: list[float], entry: dict[str, Any]) -> dict[str, Any] | None:
        if len(samples) < TIMING_MIN_SAMPLES:
            return None
        window = samples[-TIMING_WINDOW:]
        avg = sum(window) / len(window)
        return {
            "averageSeconds": round(avg, 2),
            "itemsPerSecond": round(1.0 / avg, 2) if avg > 0 else None,
            "windowSize": len(window),
            "sampleCount": len(samples),
            "runs": int(entry.get("runs", 0)),
            "items": int(entry.get("items", 0)),
        }

    def estimate(self, key: str) -> dict[str, Any] | None:
        with self.lock:
            entry = self.entries.get(key)
            if entry is not None:
                entry = dict(entry)
            else:
                legacy = self.legacy.get(key)
                if legacy is None:
                    return None
                samples = [float(v) for v in legacy.get("samples", []) if valid_timing_seconds(v) is not None]
                estimate = self._window_estimate(samples, legacy)
                if estimate is None:
                    return None
                return {**estimate, "legacy": True}
        samples = self._valid_samples(entry)
        estimate = self._window_estimate(samples, entry)
        if estimate is None:
            return None
        return {
            **estimate,
            "legacy": False,
            "analysisKind": str(entry.get("analysisKind", "")),
            "modelId": str(entry.get("modelId", "")),
            "modelRevision": str(entry.get("modelRevision", "")),
            "profileKey": str(entry.get("profileKey", "")),
            "provider": str(entry.get("provider", "")),
            "unit": str(entry.get("unit", timing_events.UNIT_PROCESSING)),
            "unknownIdentity": bool(entry.get("unknownIdentity")),
            "pipelineDepth": int(entry.get("pipelineDepth", 1) or 1),
            "parallel": int(entry.get("pipelineDepth", 1) or 1) > 1,
        }

    def _entry_snapshot(self, key: str, entry: dict[str, Any]) -> dict[str, Any]:
        samples = self._valid_samples(entry)
        estimate = self._window_estimate(samples, entry)
        failures = [
            float(v) for v in entry.get("failures", []) if valid_timing_seconds(v) is not None
        ]
        return {
            "key": key,
            "analysisKind": str(entry.get("analysisKind", "")),
            "modelId": str(entry.get("modelId", "")),
            "modelRevision": str(entry.get("modelRevision", "")),
            "profileKey": str(entry.get("profileKey", "")),
            "provider": str(entry.get("provider", "")),
            "unit": str(entry.get("unit", timing_events.UNIT_PROCESSING)),
            "unknownIdentity": bool(entry.get("unknownIdentity")),
            "pipelineDepth": int(entry.get("pipelineDepth", 1) or 1),
            "parallel": int(entry.get("pipelineDepth", 1) or 1) > 1,
            "taskAliases": list(entry.get("taskAliases", [])),
            "sampleCount": len(samples),
            "successes": int(entry.get("successes", 0)),
            "failureCount": int(entry.get("failureCount", 0)),
            "skippedCount": int(entry.get("skippedCount", 0)),
            "items": int(entry.get("items", 0)),
            "runs": int(entry.get("runs", 0)),
            "totalSeconds": round(float(entry.get("totalSeconds", 0)), 3),
            "averageSeconds": estimate["averageSeconds"] if estimate else None,
            "itemsPerSecond": estimate["itemsPerSecond"] if estimate else None,
            "windowSize": estimate["windowSize"] if estimate else 0,
            "updatedAt": str(entry.get("updatedAt", "")),
            "legacy": False,
        }

    def _legacy_snapshot(self, name: str, entry: dict[str, Any]) -> dict[str, Any]:
        samples = [
            float(v) for v in entry.get("samples", []) if valid_timing_seconds(v) is not None
        ]
        estimate = self._window_estimate(samples, entry)
        return {
            "sampleCount": len(samples),
            "averageSeconds": estimate["averageSeconds"] if estimate else None,
            "windowSize": estimate["windowSize"] if estimate else 0,
            "items": int(entry.get("items", 0)),
            "runs": int(entry.get("runs", 0)),
            "updatedAt": str(entry.get("updatedAt", "")),
            "legacy": True,
        }

    def snapshot(self) -> dict[str, Any]:
        with self.lock:
            entries = {key: dict(value) for key, value in self.entries.items()}
            legacy = {key: dict(value) for key, value in self.legacy.items()}
        result_entries = {
            key: self._entry_snapshot(key, entry) for key, entry in entries.items()
        }
        result_legacy = {
            name: self._legacy_snapshot(name, entry) for name, entry in legacy.items()
        }
        by_kind: dict[str, dict[str, Any]] = {}
        for snapshot in result_entries.values():
            kind = str(snapshot.get("analysisKind", ""))
            if not kind or snapshot.get("unknownIdentity"):
                continue
            current = by_kind.get(kind)
            if current is None or str(snapshot.get("updatedAt", "")) > str(current.get("updatedAt", "")):
                by_kind[kind] = snapshot
        by_task: dict[str, dict[str, Any]] = {}
        for snapshot in result_entries.values():
            for alias in snapshot.get("taskAliases", []):
                current = by_task.get(alias)
                if current is None or str(snapshot.get("updatedAt", "")) > str(current.get("updatedAt", "")):
                    by_task[alias] = snapshot
        return {
            "version": 2,
            "minSamples": TIMING_MIN_SAMPLES,
            "entries": result_entries,
            "legacy": result_legacy,
            "byKind": by_kind,
            "byTask": by_task,
        }
