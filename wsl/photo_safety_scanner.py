#!/usr/bin/env python3
"""Independent local safety evidence for non-artwork images.

The two supported models intentionally keep separate catalog rows. This module
does not fuse their scores or mutate the primary classification.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import random
import re
import sqlite3
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from rendered_pixels import visible_pixels
from typing import Any

from platform_compat import fast_temp_dir, torch_device, torch_inference_dtype

try:
    import catalog
except ImportError:  # pragma: no cover
    from . import catalog
try:
    import heif_decode
except ImportError:  # pragma: no cover
    from . import heif_decode
try:
    import hq_cache
except ImportError:  # pragma: no cover
    from . import hq_cache
from PIL import Image

from library_scope import worker_connection
from worker_handoff import ResultBatches

try:
    import timing_events
except ImportError:  # pragma: no cover
    from . import timing_events


MARQO_MODEL_ID = "Marqo/nsfw-image-detection-384"
MARQO_MODEL_REVISION = "0c26ec22111b83f106d72a55f611ec35962bcb65"
PREPROCESSING_VERSION = 1
RESULT_SCHEMA_VERSION = 1
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")

def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def compact_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def normalize_relative_path(value: str) -> str:
    normalized = str(value or "").replace("\\", "/").strip("/")
    if normalized and any(part in {"", ".", ".."} for part in normalized.split("/")):
        raise ValueError("relative path is unsafe")
    return normalized


def normalize_extensions(values: list[str]) -> list[str]:
    result: list[str] = []
    for raw in values:
        extension = "." + raw.strip().lstrip(".").lower()
        if not re.fullmatch(r"\.[a-z0-9]{1,8}", extension):
            raise ValueError("invalid file extension")
        if extension not in result:
            result.append(extension)
    return result


def source_record(connection: sqlite3.Connection, identity: str) -> sqlite3.Row:
    row = connection.execute(
        "SELECT id, linux_root FROM sources WHERE identity = ?", (identity,)
    ).fetchone()
    if row is None:
        raise ValueError("catalog source does not exist; run catalog-scan first")
    return row


def model_spec(kind: str) -> tuple[str, str, str]:
    if kind == "marqo":
        return "nsfw_image_classifier", MARQO_MODEL_ID, MARQO_MODEL_REVISION
    raise ValueError("unsupported safety model")


def select_candidates(
    connection: sqlite3.Connection, source_id: int, arguments: argparse.Namespace,
    analysis_kind: str, model_id: str, model_revision: str, *, media_filter: str = "a.media_kind = 'image'",
) -> list[sqlite3.Row]:
    manual = bool(arguments.sha256)
    conditions = [
        "a.source_id = ?",
        (catalog.scope_condition(getattr(arguments, "scope", "active")) if not manual else "1 = 1"),
        (catalog.classification_scope_condition(
            getattr(arguments, "classification", "uncategorized"), "a"
        ) if not manual else "1 = 1"),
        media_filter,
        "a.sha256 IS NOT NULL",
    ]
    parameters: list[Any] = [source_id]
    if not arguments.all_content:
        conditions.append(
            "NOT (COALESCE(a.content_type, 'unknown') = 'artwork' "
            "OR COALESCE(a.visual_medium, 'unknown') IN "
            "('illustration','painting','manga','3d_render') "
            "OR COALESCE(a.artwork_candidate, 0) = 1)"
        )
    relative_filter = normalize_relative_path(arguments.input_path or arguments.album)
    if relative_filter:
        escaped = relative_filter.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        conditions.append("(a.relative_path = ? OR a.relative_path LIKE ? ESCAPE '\\')")
        parameters.extend([relative_filter, escaped + "/%"])
    extensions = normalize_extensions(arguments.extension or [])
    if extensions:
        conditions.append(f"a.extension IN ({','.join('?' for _ in extensions)})")
        parameters.extend(extensions)
    if arguments.sha256:
        digest = arguments.sha256.lower()
        if not SHA256_RE.fullmatch(digest):
            raise ValueError("invalid SHA-256")
        conditions.append("a.sha256 = ?")
        parameters.append(digest)
    if not arguments.force:
        conditions.append(
            "NOT EXISTS (SELECT 1 FROM specialized_analysis sa "
            "WHERE sa.source_id = a.source_id AND sa.sha256 = a.sha256 "
            "AND sa.analysis_kind = ? AND sa.model_id = ? AND sa.model_revision = ? "
            "AND sa.preprocessing_version = ? AND sa.status = 'succeeded')"
        )
        parameters.extend([analysis_kind, model_id, model_revision, PREPROCESSING_VERSION])
    rows = connection.execute(
        "SELECT a.sha256, MIN(a.relative_path) AS relative_path FROM assets a WHERE "
        + " AND ".join(conditions)
        + " GROUP BY a.sha256 ORDER BY MIN(a.relative_path) COLLATE NOCASE",
        parameters,
    ).fetchall()
    if arguments.random:
        random.SystemRandom().shuffle(rows)
    if arguments.limit:
        rows = rows[: arguments.limit]
    return rows


def resolve_source_file(root: Path, relative_path: str, expected_sha256: str) -> Path:
    unresolved = root / relative_path
    path = unresolved.resolve(strict=True)
    if unresolved.is_symlink() or path == root or not path.is_relative_to(root) or not path.is_file():
        raise ValueError("catalog path escaped the read-only source root")
    if file_sha256(path) != expected_sha256:
        raise ValueError("source bytes changed after catalog scan")
    return path


def open_rgb(path: Path):
    from PIL import Image
    try:
        with Image.open(path) as source:
            source.load()
            return visible_pixels(source)
    except Image.DecompressionBombError:
        raise
    except Exception as pillow_error:
        if path.suffix.casefold() in {".heic", ".heif"}:
            try:
                with tempfile.TemporaryDirectory(
                    prefix="image-library-heif-",
                    dir=fast_temp_dir(),
                ) as directory:
                    decoded_path = Path(directory) / "frame.png"
                    if heif_decode.decode_heif(path, decoded_path):
                        with Image.open(decoded_path) as source:
                            source.load()
                            return visible_pixels(source)
            except (FileNotFoundError, OSError, subprocess.SubprocessError):
                pass
        process = subprocess.run(
            ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-i", str(path),
             "-frames:v", "1", "-map_metadata", "-1", "-f", "image2pipe", "-vcodec", "png", "-"],
            capture_output=True, check=False, timeout=90,
        )
        if process.returncode != 0 or not process.stdout:
            raise RuntimeError("image decode failed") from pillow_error
        with Image.open(io.BytesIO(process.stdout)) as source:
            source.load()
            return visible_pixels(source)


class MarqoEngine:
    analysis_kind = "nsfw_image_classifier"
    model_id = MARQO_MODEL_ID
    model_revision = MARQO_MODEL_REVISION

    def __init__(self, model_dir: Path, gpu_memory_limit_mib: int) -> None:
        os.environ["HF_HUB_OFFLINE"] = "1"
        os.environ["TRANSFORMERS_OFFLINE"] = "1"
        import torch
        import timm
        from safetensors.torch import load_file
        self.torch = torch
        self.model_dir = model_dir.expanduser().resolve(strict=True)
        config = json.loads((self.model_dir / "config.json").read_text(encoding="utf-8"))
        if config.get("label_names") != ["NSFW", "SFW"]:
            raise RuntimeError("unexpected Marqo label order")
        self.device = torch_device(torch)
        self.dtype = torch_inference_dtype(torch, self.device)
        if self.device == "cuda":
            total_mib = torch.cuda.get_device_properties(0).total_memory / (1024 * 1024)
            torch.cuda.set_per_process_memory_fraction(min(0.9, gpu_memory_limit_mib / total_mib), 0)
        self.model = timm.create_model(str(config["architecture"]), pretrained=False, num_classes=2)
        self.model.load_state_dict(load_file(str(self.model_dir / "model.safetensors")), strict=True)
        self.model.eval().to(self.device)
        self.provider = f"PyTorch-{self.device.upper()}"

    @staticmethod
    def prepare_array(path: Path):
        from PIL import Image
        import numpy as np

        image = open_rgb(path)
        scale = 384.0 / min(image.size)
        resized = image.resize(
            (max(384, round(image.width * scale)), max(384, round(image.height * scale))),
            Image.Resampling.BICUBIC,
        )
        left = (resized.width - 384) // 2
        top = (resized.height - 384) // 2
        cropped = resized.crop((left, top, left + 384, top + 384))
        array = np.asarray(cropped, dtype=np.float32).transpose(2, 0, 1) / 255.0
        return (array - 0.5) / 0.5

    def analyze_batch(self, arrays: list[Any]) -> list[dict[str, Any]]:
        import numpy as np

        batch_np = np.stack(arrays, axis=0)
        tensor = self.torch.from_numpy(batch_np).to(self.device, non_blocking=True)
        with self.torch.inference_mode(), self.torch.amp.autocast(
            self.device, dtype=self.dtype, enabled=self.device != "cpu",
        ):
            probabilities = self.torch.softmax(self.model(tensor), dim=1).float().cpu().tolist()
        threshold = 0.5
        results: list[dict[str, Any]] = []
        for probs in probabilities:
            nsfw_score, sfw_score = map(float, probs)
            results.append({
                "label": "nsfw" if nsfw_score >= threshold else "sfw",
                "nsfwCandidate": nsfw_score >= threshold,
                "nsfwScore": round(nsfw_score, 7),
                "sfwScore": round(sfw_score, 7),
                "threshold": threshold,
            })
        return results

    def analyze(self, path: Path) -> dict[str, Any]:
        return self.analyze_batch([self.prepare_array(path)])[0]


def save_result(
    connection: sqlite3.Connection, source_id: int, sha256: str, engine: Any,
    result: dict[str, Any] | None, error: str | None,
) -> None:
    artifacts: dict[str, Any] = {
        "modelId": engine.model_id, "modelRevision": engine.model_revision,
    }
    connection.execute(
        """
        INSERT INTO specialized_analysis(
          source_id, sha256, model_id, model_revision, preprocessing_version, provider,
          status, analyzed_at, error, analysis_kind, result_schema_version,
          result_json, artifact_versions_json
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(source_id, sha256, analysis_kind, model_id, model_revision, preprocessing_version)
        DO UPDATE SET provider = excluded.provider, status = excluded.status,
          analyzed_at = excluded.analyzed_at, error = excluded.error,
          analysis_kind = excluded.analysis_kind,
          result_schema_version = excluded.result_schema_version,
          result_json = excluded.result_json,
          artifact_versions_json = excluded.artifact_versions_json
        """,
        (
            source_id, sha256, engine.model_id, engine.model_revision,
            PREPROCESSING_VERSION, engine.provider, "error" if error else "succeeded",
            utc_now(), error, engine.analysis_kind, RESULT_SCHEMA_VERSION,
            None if result is None else compact_json(result), compact_json(artifacts),
        ),
    )


def create_engine(arguments: argparse.Namespace):
    return MarqoEngine(Path(arguments.model_dir), arguments.gpu_memory_limit_mib)


def command_doctor(arguments: argparse.Namespace) -> int:
    engine = create_engine(arguments)
    print(compact_json({
        "analysisKind": engine.analysis_kind, "modelId": engine.model_id,
        "modelRevision": engine.model_revision, "provider": engine.provider,
        "fusion": "disabled", "sourceAccess": "read-only",
    }))
    return 0


def command_analyze(arguments: argparse.Namespace) -> int:
    analysis_kind, model_id, model_revision = model_spec(arguments.model)
    connection = worker_connection(arguments.database, readonly=True, check_same_thread=False)
    connection.row_factory = sqlite3.Row
    output = ResultBatches(connection, arguments.worker_run, ("specialized_analysis",))
    try:
        source = source_record(connection, arguments.source_identity)
        source_id = int(source["id"])
        root = Path(str(source["linux_root"])).resolve(strict=True)
        candidates = select_candidates(connection, source_id, arguments, analysis_kind, model_id, model_revision)
        timing_events.stage(
            analysis_kind=analysis_kind, stage="load", state="start",
            task=f"{arguments.model}-scan", model_id=model_id, model_revision=model_revision,
        )
        load_started = time.monotonic()
        engine = create_engine(arguments)
        if engine.analysis_kind != analysis_kind:
            raise RuntimeError("model analysis kind mismatch")
        timing_events.stage(
            analysis_kind=analysis_kind, stage="load", state="end",
            seconds=time.monotonic() - load_started, task=f"{arguments.model}-scan",
            model_id=model_id, model_revision=model_revision,
            provider=getattr(engine, "provider", ""),
        )
        preview_root_raw = str(getattr(arguments, "preview_root", "") or "").strip()
        thumbs_dir = (Path(preview_root_raw).expanduser().resolve() / "thumbs") if preview_root_raw else None
        batch_size = max(1, int(getattr(arguments, "batch_size", 64) or 64))
        workers = max(1, int(getattr(arguments, "workers", 8) or 8))
        pace_ms = max(0, int(getattr(arguments, "pace_ms", 0) or 0))
        print(
            f"Photo safety: {len(candidates)} item(s); {model_id}@{model_revision[:12]}; "
            f"provider={engine.provider}; batch={batch_size}; workers={workers}; "
            f"thumbs={'on' if thumbs_dir else 'off'}; fusion=disabled; source is read-only"
        )
        succeeded = failed = 0
        if arguments.model == "marqo" and len(candidates) > 1:
            total = len(candidates)

            def load_one(row: sqlite3.Row) -> tuple[str, Any, str | None]:
                sha = str(row["sha256"])
                try:
                    cached = hq_cache.hq_cache_path(sha)
                    if cached.is_file() and cached.stat().st_size > 0:
                        return sha, MarqoEngine.prepare_array(cached), None
                    thumb = (thumbs_dir / f"{sha}.jpg") if thumbs_dir else None
                    if thumb is not None and thumb.is_file() and thumb.stat().st_size > 100:
                        return sha, MarqoEngine.prepare_array(thumb), None
                    path = catalog.resolve_content_file(root, str(row["relative_path"]), sha, connection, source_id)
                    return sha, MarqoEngine.prepare_array(path), None
                except Exception as error:
                    return sha, None, f"{type(error).__name__}:{str(error)[:900]}"

            with ThreadPoolExecutor(max_workers=workers) as pool:
                for start in range(0, total, batch_size):
                    chunk = candidates[start:start + batch_size]
                    batch_t0 = time.monotonic()
                    loaded = list(pool.map(load_one, chunk))
                    ok_items = [(sha, arr) for sha, arr, err in loaded if err is None and arr is not None]
                    err_items = [(sha, err) for sha, arr, err in loaded if err is not None or arr is None]
                    results_map: dict[str, dict[str, Any]] = {}
                    if ok_items:
                        batch_results = engine.analyze_batch([arr for _, arr in ok_items])
                        for (sha, _), res in zip(ok_items, batch_results):
                            results_map[sha] = res
                    batch_skips = 0
                    for offset_i, row in enumerate(chunk, start=1):
                        idx = start + offset_i
                        sha = str(row["sha256"])
                        if sha in results_map:
                            res = results_map[sha]
                            with output.writing():
                                save_result(output.db, source_id, sha, engine, res, None)
                            succeeded += 1
                            if offset_i == len(chunk) or idx <= 5 or idx % 50 == 0:
                                print(f"[{idx}/{total}] {sha[:12]} label={res['label']} nsfw={res['nsfwScore']:.3f}", flush=True)
                        else:
                            err_msg = next((e for s, e in err_items if s == sha), "decode failed")
                            if err_msg.startswith(timing_events.IMAGE_TOO_LARGE + ":"):
                                timing_events.skip_large_image(sha)
                                batch_skips += 1
                                continue
                            with output.writing():
                                save_result(output.db, source_id, sha, engine, None, err_msg)
                            failed += 1
                            print(f"[{idx}/{total}] {sha[:12]} ERROR {err_msg}", file=sys.stderr, flush=True)
                    per_item_sec = (time.monotonic() - batch_t0) / len(chunk)
                    batch_successes = len(results_map)
                    batch_failures = len(chunk) - batch_successes - batch_skips
                    if batch_failures:
                        timing_events.item(
                            analysis_kind=analysis_kind, task="marqo-nsfw",
                            model_id=model_id, model_revision=model_revision, provider=engine.provider,
                            index=None if batch_successes else start + len(chunk), total=total,
                            status="failed", seconds=None, item_count=batch_failures,
                        )
                    if batch_successes:
                        timing_events.item(
                            analysis_kind=analysis_kind, task="marqo-nsfw",
                            model_id=model_id, model_revision=model_revision, provider=engine.provider,
                            index=start + len(chunk), total=total, status="succeeded",
                            seconds=per_item_sec, item_count=batch_successes,
                        )
                    if pace_ms > 0:
                        time.sleep(pace_ms / 1000.0)
        else:
            for index, row in enumerate(candidates, start=1):
                sha256 = str(row["sha256"])
                with timing_events.ItemTimer(
                    analysis_kind=analysis_kind, task=f"{arguments.model}-scan",
                    model_id=model_id, model_revision=model_revision,
                    provider=getattr(engine, "provider", ""),
                    index=index, total=len(candidates),
                ) as timer:
                    try:
                        cached = hq_cache.hq_cache_path(sha256)
                        if cached.is_file() and cached.stat().st_size > 0:
                            path = cached
                        else:
                            thumb = (thumbs_dir / f"{sha256}.jpg") if (thumbs_dir and arguments.model == "marqo") else None
                            if thumb is not None and thumb.is_file() and thumb.stat().st_size > 100:
                                path = thumb
                            else:
                                path = catalog.resolve_content_file(root, str(row["relative_path"]), sha256, connection, source_id)
                        result = engine.analyze(path)
                        with output.writing():
                            save_result(output.db, source_id, sha256, engine, result, None)
                        succeeded += 1
                        timer.succeed()
                        summary = f"label={result['label']} nsfw={result['nsfwScore']:.3f}"
                        print(f"[{index}/{len(candidates)}] {sha256[:12]} {summary}")
                    except Image.DecompressionBombError:
                        timing_events.skip_large_image(sha256, counted_by_progress=True)
                        timer.skip(timing_events.IMAGE_TOO_LARGE)
                    except Exception as error:
                        failed += 1
                        message = f"{type(error).__name__}:{str(error)[:900]}"
                        timer.fail(type(error).__name__)
                        with output.writing():
                            save_result(output.db, source_id, sha256, engine, None, message)
                        print(f"[{index}/{len(candidates)}] {sha256[:12]} ERROR {message}", file=sys.stderr)
        output.close(publish=True)
        print(f"Photo safety complete: model={arguments.model}; succeeded={succeeded}; failed={failed}")
        return 2 if failed else 0
    except KeyboardInterrupt:
        print("Photo safety stopped safely; completed result batches were published", file=sys.stderr)
        return 130
    finally:
        output.close(publish=False)
        connection.close()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Independent local photo safety evidence")
    parser.add_argument("--database")
    parser.add_argument("--worker-run", type=Path)
    parser.add_argument("--model", choices=("marqo",), required=True)
    parser.add_argument("--model-dir", required=True)
    parser.add_argument("--gpu-memory-limit-mib", type=int, default=4096)
    subparsers = parser.add_subparsers(dest="command", required=True)
    doctor = subparsers.add_parser("doctor")
    doctor.set_defaults(handler=command_doctor)
    analyze = subparsers.add_parser("analyze")
    analyze.add_argument("--source-identity", required=True)
    analyze.add_argument("--album", default="")
    analyze.add_argument("--input-path", default="")
    analyze.add_argument("--extension", action="append")
    analyze.add_argument("--sha256")
    analyze.add_argument("--limit", type=int, default=20)
    analyze.add_argument("--preview-root", default="")
    analyze.add_argument("--batch-size", type=int, default=64)
    analyze.add_argument("--workers", type=int, default=8)
    analyze.add_argument("--pace-ms", type=int, default=0)
    analyze.add_argument("--random", action="store_true")
    analyze.add_argument("--force", action="store_true")
    analyze.add_argument("--scope", choices=("active", "archived", "all"), default="active")
    analyze.add_argument("--classification", choices=catalog.CLASSIFICATION_SCOPES, default="uncategorized")
    analyze.add_argument("--all-content", action="store_true")
    analyze.set_defaults(handler=command_analyze)
    return parser


def main() -> int:
    catalog.enable_line_buffered_stdio()
    parser = build_parser()
    arguments = parser.parse_args()
    if arguments.command == "analyze" and not (arguments.database and arguments.worker_run):
        parser.error("analyze requires --database and --worker-run")
    if not 1 <= arguments.gpu_memory_limit_mib <= 14336:
        parser.error("--gpu-memory-limit-mib must be between 1 and 14336")
    if getattr(arguments, "limit", 0) < 0:
        parser.error("--limit must be nonnegative")
    if getattr(arguments, "album", "") and getattr(arguments, "input_path", ""):
        parser.error("--album and --input-path are mutually exclusive")
    try:
        return int(arguments.handler(arguments))
    except Exception as error:
        print(f"Photo safety error: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
