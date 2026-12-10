#!/usr/bin/env python3
"""Second general-purpose image safety classifier backed by Freepik."""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

try:
    import catalog
    import timing_events
    from photo_safety_scanner import (
        PREPROCESSING_VERSION,
        RESULT_SCHEMA_VERSION,
        compact_json,
        open_rgb,
        select_candidates,
        source_record,
        utc_now,
    )
except ImportError:  # pragma: no cover
    from . import catalog, timing_events
    from .photo_safety_scanner import (
        PREPROCESSING_VERSION,
        RESULT_SCHEMA_VERSION,
        compact_json,
        open_rgb,
        select_candidates,
        source_record,
        utc_now,
    )


MODEL_ID = "Freepik/nsfw_image_detector"
MODEL_REVISION = "main"
ANALYSIS_KIND = "nsfw_secondary_classifier"
LABELS = ("neutral", "low", "medium", "high")
TIER_SETTINGS = {
    "quiet": {"batch_size": 12, "workers": 4, "pace_ms": 40},
    "balanced": {"batch_size": 24, "workers": 8, "pace_ms": 0},
    "full": {"batch_size": 32, "workers": 12, "pace_ms": 0},
}


def build_payload(probabilities: list[float], labels: list[str] | tuple[str, ...] = LABELS) -> dict[str, Any]:
    """Normalize model output into the stable catalog payload."""
    if len(probabilities) != len(labels):
        raise ValueError("label and score counts differ")
    scores = {str(label).lower(): round(float(score), 7) for label, score in zip(labels, probabilities)}
    if set(scores) != set(LABELS):
        raise ValueError("unexpected Freepik labels")
    label = max(LABELS, key=lambda item: scores[item])
    return {
        "label": label,
        "scores": {item: scores[item] for item in LABELS},
        "nsfwScore": round(scores["medium"] + scores["high"], 7),
        "suggestiveScore": scores["low"],
        "tags": [f"freepik:{label}"],
    }


def save_result(
    connection: sqlite3.Connection,
    source_id: int,
    sha256: str,
    *,
    result: dict[str, Any] | None,
    error: str | None,
    provider: str = "PyTorch-CUDA",
    model_revision: str = MODEL_REVISION,
    commit: bool = True,
) -> None:
    rating = str(result["label"]) if result else None
    connection.execute(
        """
        INSERT INTO specialized_analysis(
          source_id, sha256, model_id, model_revision, preprocessing_version, provider,
          status, analyzed_at, error, analysis_kind, result_schema_version, rating,
          result_json, artifact_versions_json
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(source_id, sha256, model_id, model_revision, preprocessing_version)
        DO UPDATE SET provider = excluded.provider, status = excluded.status,
          analyzed_at = excluded.analyzed_at, error = excluded.error,
          analysis_kind = excluded.analysis_kind, result_schema_version = excluded.result_schema_version,
          rating = excluded.rating, result_json = excluded.result_json,
          artifact_versions_json = excluded.artifact_versions_json
        """,
        (
            source_id, sha256, MODEL_ID, model_revision, PREPROCESSING_VERSION, provider,
            "error" if error else "succeeded", utc_now(), error, ANALYSIS_KIND,
            RESULT_SCHEMA_VERSION, rating, None if result is None else compact_json(result),
            compact_json({"modelId": MODEL_ID, "modelRevision": model_revision}),
        ),
    )
    if commit:
        connection.commit()


class FreepikEngine:
    analysis_kind = ANALYSIS_KIND
    model_id = MODEL_ID

    def __init__(self, gpu_memory_limit_mib: int) -> None:
        import torch
        from transformers import AutoImageProcessor, AutoModelForImageClassification

        if not torch.cuda.is_available():
            raise RuntimeError("PyTorch CUDA is unavailable")
        total_mib = torch.cuda.get_device_properties(0).total_memory / (1024 * 1024)
        torch.cuda.set_per_process_memory_fraction(min(0.9, gpu_memory_limit_mib / total_mib), 0)
        self.torch = torch
        self.dtype = torch.float16
        self.processor = AutoImageProcessor.from_pretrained(MODEL_ID)
        self.model = AutoModelForImageClassification.from_pretrained(
            MODEL_ID, torch_dtype=self.dtype,
        ).eval().cuda()
        id2label = {int(key): str(value).lower() for key, value in self.model.config.id2label.items()}
        self.labels = [id2label[index] for index in range(len(id2label))]
        if tuple(self.labels) != LABELS:
            raise RuntimeError("unexpected Freepik label order")
        self.model_revision = str(getattr(self.model.config, "_commit_hash", "") or MODEL_REVISION)
        self.provider = "PyTorch-CUDA-FP16"

    def analyze_batch(self, images: list[Any]) -> list[dict[str, Any]]:
        inputs = self.processor(images=images, return_tensors="pt")
        inputs = {key: value.cuda(non_blocking=True) for key, value in inputs.items()}
        with self.torch.inference_mode(), self.torch.amp.autocast("cuda", dtype=self.dtype):
            probabilities = self.torch.softmax(self.model(**inputs).logits, dim=-1).float().cpu().tolist()
        return [build_payload(row, self.labels) for row in probabilities]


def command_analyze(arguments: argparse.Namespace) -> int:
    connection, _ = catalog.connect_database(arguments.database)
    try:
        source = source_record(connection, arguments.source_identity)
        source_id = int(source["id"])
        root = Path(str(source["linux_root"])).resolve(strict=True)
        candidates = select_candidates(connection, source_id, arguments, MODEL_ID, MODEL_REVISION)
        tier = TIER_SETTINGS[arguments.performance_tier]
        timing_events.stage(
            analysis_kind=ANALYSIS_KIND, stage="load", state="start",
            task="freepik-nsfw", model_id=MODEL_ID, model_revision=MODEL_REVISION,
        )
        started = time.monotonic()
        engine = FreepikEngine(arguments.gpu_memory_limit_mib)
        timing_events.stage(
            analysis_kind=ANALYSIS_KIND, stage="load", state="end",
            seconds=time.monotonic() - started, task="freepik-nsfw",
            model_id=MODEL_ID, model_revision=engine.model_revision, provider=engine.provider,
        )
        preview_root = str(arguments.preview_root or "").strip()
        thumbs_dir = (Path(preview_root).expanduser().resolve() / "thumbs") if preview_root else None
        total = len(candidates)
        succeeded = failed = 0

        def load_one(item: tuple[str, Path | None, str | None]) -> tuple[str, Any | None, str | None]:
            sha256, path, resolution_error = item
            if path is None:
                return sha256, None, resolution_error or "image path unavailable"
            try:
                return sha256, open_rgb(path), None
            except Exception as error:
                return sha256, None, f"{type(error).__name__}:{str(error)[:900]}"

        print(
            f"Freepik safety: {total} item(s); tier={arguments.performance_tier}; "
            f"batch={tier['batch_size']}; workers={tier['workers']}; source is read-only"
        )
        with ThreadPoolExecutor(max_workers=tier["workers"]) as pool:
            for start in range(0, total, tier["batch_size"]):
                chunk = candidates[start:start + tier["batch_size"]]
                batch_started = time.monotonic()
                resolved: list[tuple[str, Path | None, str | None]] = []
                for row in chunk:
                    sha256 = str(row["sha256"])
                    try:
                        preview = thumbs_dir / f"{sha256}.jpg" if thumbs_dir else None
                        if preview is not None and preview.is_file() and preview.stat().st_size > 100:
                            path = preview
                        else:
                            path = catalog.resolve_content_file(
                                root, str(row["relative_path"]), sha256, connection, source_id,
                            )
                        resolved.append((sha256, path, None))
                    except Exception as error:
                        resolved.append((sha256, None, f"{type(error).__name__}:{str(error)[:900]}"))
                loaded = list(pool.map(load_one, resolved))
                ready = [(sha, image) for sha, image, error in loaded if image is not None and error is None]
                errors = {sha: error or "image decode failed" for sha, image, error in loaded if image is None or error}
                try:
                    results = engine.analyze_batch([image for _, image in ready]) if ready else []
                except Exception as error:
                    message = f"{type(error).__name__}:{str(error)[:900]}"
                    errors.update({sha: message for sha, _ in ready})
                    ready = []
                    results = []
                result_by_sha = {sha: result for (sha, _), result in zip(ready, results)}
                for offset, row in enumerate(chunk, 1):
                    sha256 = str(row["sha256"])
                    result = result_by_sha.get(sha256)
                    if result is not None:
                        save_result(
                            connection, source_id, sha256, result=result, error=None,
                            provider=engine.provider, model_revision=MODEL_REVISION, commit=False,
                        )
                        succeeded += 1
                    else:
                        save_result(
                            connection, source_id, sha256, result=None, error=errors.get(sha256, "inference failed"),
                            provider=engine.provider, model_revision=MODEL_REVISION, commit=False,
                        )
                        failed += 1
                    if start + offset <= 5 or start + offset == total or (start + offset) % 50 == 0:
                        summary = f"label={result['label']} nsfw={result['nsfwScore']:.3f}" if result else f"ERROR {errors.get(sha256, 'inference failed')}"
                        print(f"[{start + offset}/{total}] {sha256[:12]} {summary}", flush=True)
                connection.commit()
                elapsed = (time.monotonic() - batch_started) / max(1, len(chunk))
                if result_by_sha:
                    timing_events.item(
                        analysis_kind=ANALYSIS_KIND, task="freepik-nsfw", model_id=MODEL_ID,
                        model_revision=MODEL_REVISION, provider=engine.provider,
                        index=start + len(chunk), total=total, status="succeeded",
                        seconds=elapsed, item_count=len(result_by_sha),
                    )
                if errors:
                    timing_events.item(
                        analysis_kind=ANALYSIS_KIND, task="freepik-nsfw", model_id=MODEL_ID,
                        model_revision=MODEL_REVISION, provider=engine.provider,
                        index=None, total=total, status="failed", seconds=None, item_count=len(errors),
                    )
                if tier["pace_ms"]:
                    time.sleep(tier["pace_ms"] / 1000)
        print(f"Freepik safety complete: succeeded={succeeded}; failed={failed}")
        return 2 if failed else 0
    except KeyboardInterrupt:
        print("Freepik safety stopped safely; completed results were committed", file=sys.stderr)
        return 130
    finally:
        connection.close()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Freepik image safety review")
    parser.add_argument("--database", default="~/.local/share/image-library/catalog.sqlite3")
    parser.add_argument("--gpu-memory-limit-mib", type=int, default=4096)
    parser.add_argument("--performance-tier", choices=tuple(TIER_SETTINGS), default="balanced")
    parser.add_argument("--source-identity", required=True)
    parser.add_argument("--preview-root", default="")
    parser.add_argument("--album", default="")
    parser.add_argument("--input-path", default="")
    parser.add_argument("--extension", action="append")
    parser.add_argument("--sha256")
    parser.add_argument("--limit", type=int, default=20)
    parser.add_argument("--scope", choices=("active", "archived", "all"), default="active")
    parser.add_argument("--classification", choices=catalog.CLASSIFICATION_SCOPES, default="uncategorized")
    parser.add_argument("--all-content", action="store_true")
    parser.add_argument("--random", action="store_true")
    parser.add_argument("--force", action="store_true")
    parser.set_defaults(handler=command_analyze)
    return parser


def main() -> int:
    catalog.enable_line_buffered_stdio()
    parser = build_parser()
    arguments = parser.parse_args()
    if arguments.limit < 0:
        parser.error("--limit must be nonnegative")
    if not 512 <= arguments.gpu_memory_limit_mib <= 14336:
        parser.error("--gpu-memory-limit-mib must be between 512 and 14336")
    if arguments.album and arguments.input_path:
        parser.error("--album and --input-path are mutually exclusive")
    try:
        return int(arguments.handler(arguments))
    except Exception as error:
        print(f"Freepik safety error: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
