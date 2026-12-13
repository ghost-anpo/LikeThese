#!/usr/bin/env python3
"""Small structured timing events shared by every analysis worker.

Workers emit one compact JSON object per line on stdout, prefixed with
``EVENT_PREFIX``.  The review server parses only these dedicated lines for
timing statistics; ordinary log text can never masquerade as a timing sample.

The child process measures durations with :func:`time.monotonic`, so the first
item and single-image runs are recorded exactly like every other item.  Events
never carry OCR text, summaries, tokens, or private paths.
"""

from __future__ import annotations

import json
import sys
import time
from typing import Any

EVENT_PREFIX = "@@image-library-timing@@"
SCHEMA_VERSION = 1

# Honest units: "processing" wraps the whole per-item work (decode + model +
# database writes); "inference" is only used when the timer wraps a model call.
UNIT_PROCESSING = "processing"
UNIT_INFERENCE = "inference"

_STATUSES = {"succeeded", "failed", "skipped"}


def _compact(payload: dict[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def emit(**fields: Any) -> None:
    """Write one prefixed event line and flush it immediately."""
    payload = {"v": SCHEMA_VERSION}
    payload.update(fields)
    stream = getattr(sys, "stdout", None)
    if stream is None:
        return
    try:
        stream.write(EVENT_PREFIX + " " + _compact(payload) + "\n")
        stream.flush()
    except (BrokenPipeError, ValueError, OSError):
        pass


def _identity(
    *, analysis_kind: str, task: str, model_id: str, model_revision: str,
    profile_key: str, provider: str,
) -> dict[str, Any]:
    return {
        "type": "item",
        "analysisKind": str(analysis_kind),
        "task": str(task),
        "modelId": str(model_id),
        "modelRevision": str(model_revision),
        "profileKey": str(profile_key),
        "provider": str(provider),
    }


def item(
    *,
    analysis_kind: str,
    status: str,
    seconds: float | None,
    task: str = "",
    model_id: str = "",
    model_revision: str = "",
    profile_key: str = "",
    provider: str = "",
    unit: str = UNIT_PROCESSING,
    index: int | None = None,
    total: int | None = None,
    error_code: str = "",
    item_count: int = 1,
    sha256: str = "",
    checked: bool = True,
) -> None:
    if status not in _STATUSES:
        status = "failed"
    fields = _identity(
        analysis_kind=analysis_kind, task=task, model_id=model_id,
        model_revision=model_revision, profile_key=profile_key, provider=provider,
    )
    fields.update({"status": status, "unit": str(unit)})
    if item_count > 1:
        fields["itemCount"] = item_count
    if sha256:
        fields["sha256"] = sha256
    if not checked:
        fields["checked"] = False
    if seconds is not None:
        fields["seconds"] = round(float(seconds), 4)
    if index is not None:
        fields["index"] = int(index)
    if total is not None:
        fields["total"] = int(total)
    if error_code:
        fields["errorCode"] = str(error_code)[:120]
    emit(**fields)


IMAGE_TOO_LARGE = "DecompressionBombError"


def skip_large_image(sha256: str, *, counted_by_progress: bool = False) -> None:
    emit(type="sample" if counted_by_progress else "item", status="skipped",
         sha256=sha256, errorCode=IMAGE_TOO_LARGE)


def progress(checked, *, total=None, written=None, skipped=None, failed=None, written_by_type=None):
    emit(type="progress", current=checked, total=total, written=written, skipped=skipped,
         failed=failed, writtenByType=written_by_type)



def stage(
    *,
    analysis_kind: str,
    stage: str,
    state: str,
    seconds: float | None = None,
    task: str = "",
    model_id: str = "",
    model_revision: str = "",
    profile_key: str = "",
    provider: str = "",
) -> None:
    if state not in {"start", "end"}:
        return
    fields = _identity(
        analysis_kind=analysis_kind, task=task, model_id=model_id,
        model_revision=model_revision, profile_key=profile_key, provider=provider,
    )
    fields.update({"type": "stage", "stage": str(stage), "state": state})
    if seconds is not None:
        fields["seconds"] = round(float(seconds), 4)
    emit(**fields)


def run(
    *,
    analysis_kind: str,
    status: str,
    total_seconds: float | None,
    task: str = "",
    model_id: str = "",
    model_revision: str = "",
    profile_key: str = "",
    provider: str = "",
) -> None:
    if status not in {"succeeded", "failed", "stopped"}:
        status = "failed"
    fields = _identity(
        analysis_kind=analysis_kind, task=task, model_id=model_id,
        model_revision=model_revision, profile_key=profile_key, provider=provider,
    )
    fields.update({"type": "run", "status": status})
    if total_seconds is not None:
        fields["totalSeconds"] = round(float(total_seconds), 4)
    emit(**fields)


class ItemTimer:
    """Context manager that measures wall time and emits one item event."""

    def __init__(
        self, *, analysis_kind: str, task: str = "", model_id: str = "",
        model_revision: str = "", profile_key: str = "", provider: str = "",
        unit: str = UNIT_PROCESSING, index: int | None = None, total: int | None = None,
    ) -> None:
        self.analysis_kind = analysis_kind
        self.task = task
        self.model_id = model_id
        self.model_revision = model_revision
        self.profile_key = profile_key
        self.provider = provider
        self.unit = unit
        self.index = index
        self.total = total
        self.started = 0.0
        self.status = "failed"
        self.error_code = ""

    def __enter__(self) -> "ItemTimer":
        self.started = time.monotonic()
        return self

    def succeed(self) -> None:
        self.status = "succeeded"

    def skip(self, error_code: str = "") -> None:
        self.status = "skipped"
        self.error_code = error_code

    def fail(self, error_code: str = "") -> None:
        self.status = "failed"
        self.error_code = error_code

    def __exit__(self, exc_type: Any, exc: Any, traceback: Any) -> bool:
        seconds = time.monotonic() - self.started
        if exc_type is not None:
            self.status = "failed"
            if not self.error_code:
                self.error_code = getattr(exc_type, "__name__", "error")
        if self.status == "skipped":
            seconds_value: float | None = None
        else:
            seconds_value = seconds
        item(
            analysis_kind=self.analysis_kind, status=self.status, seconds=seconds_value,
            task=self.task, model_id=self.model_id, model_revision=self.model_revision,
            profile_key=self.profile_key, provider=self.provider, unit=self.unit,
            index=self.index, total=self.total, error_code=self.error_code,
        )
        return False


class StageTimer:
    """Emit stage start/end events around a slow phase such as model loading."""

    def __init__(
        self, *, analysis_kind: str, stage: str, task: str = "", model_id: str = "",
        model_revision: str = "", profile_key: str = "", provider: str = "",
    ) -> None:
        self.analysis_kind = analysis_kind
        self.stage = stage
        self.task = task
        self.model_id = model_id
        self.model_revision = model_revision
        self.profile_key = profile_key
        self.provider = provider
        self.started = 0.0

    def __enter__(self) -> "StageTimer":
        self.started = time.monotonic()
        stage(
            analysis_kind=self.analysis_kind, stage=self.stage, state="start",
            task=self.task, model_id=self.model_id, model_revision=self.model_revision,
            profile_key=self.profile_key, provider=self.provider,
        )
        return self

    def __exit__(self, exc_type: Any, exc: Any, traceback: Any) -> bool:
        stage(
            analysis_kind=self.analysis_kind, stage=self.stage, state="end",
            seconds=time.monotonic() - self.started, task=self.task,
            model_id=self.model_id, model_revision=self.model_revision,
            profile_key=self.profile_key, provider=self.provider,
        )
        return False
