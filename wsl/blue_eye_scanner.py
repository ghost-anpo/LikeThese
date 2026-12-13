#!/usr/bin/env python3
"""High-resolution image and video safety review backed by Blue-Eye."""

from __future__ import annotations

import argparse
import importlib.util
import json
import sqlite3
import sys
import tempfile
import time
from pathlib import Path
from rendered_pixels import visible_pixels
from typing import Any

from platform_compat import fast_temp_dir, torch_device, torch_inference_dtype, worker_model_root

try:
    import catalog
    import heif_decode
    import hq_cache
    import timing_events
    from batch_prefetch import prefetch_batches
    from library_scope import worker_connection
    from worker_handoff import ResultBatches
    from video_frames import BLUE_EYE_FRAMES, VIDEO_EXTENSIONS, extract_video_frames
    from photo_safety_scanner import (
        PREPROCESSING_VERSION,
        RESULT_SCHEMA_VERSION,
        compact_json,
        open_rgb,
        select_candidates as select_safety_candidates,
        source_record,
        utc_now,
    )
except ImportError:  # pragma: no cover
    from . import catalog, heif_decode, hq_cache, timing_events
    from .batch_prefetch import prefetch_batches
    from .library_scope import worker_connection
    from .worker_handoff import ResultBatches
    from .video_frames import BLUE_EYE_FRAMES, VIDEO_EXTENSIONS, extract_video_frames
    from .photo_safety_scanner import (
        PREPROCESSING_VERSION,
        RESULT_SCHEMA_VERSION,
        compact_json,
        open_rgb,
        select_candidates as select_safety_candidates,
        source_record,
        utc_now,
    )



try:
    import pillow_heif as _pillow_heif
    _pillow_heif.register_heif_opener()
except Exception:
    _pillow_heif = None


def fast_open_rgb(path: Path):
    """Decode image in-memory first (including HEIC via pillow-heif) to avoid slow heif-convert subprocesses."""
    from PIL import Image
    try:
        with Image.open(path) as img:
            return visible_pixels(img)
    except Image.DecompressionBombError:
        raise
    except Exception:
        return open_rgb(path)

MODEL_ID = "pp1618/Blue-Eye"
MODEL_REVISION = "main"
INSTALL_REVISION = "49ce39641247eb2859a9ad1e472988bd4f67c8e3"
ANALYSIS_KIND = "nsfw_blue_eye_classifier"
LABELS = ("safe", "suggestive", "explicit")
LABEL_TEXT = {"safe": "常规", "suggestive": "偏敏感", "explicit": "高敏感"}
DEFAULT_VIDEO_FRAMES = BLUE_EYE_FRAMES
VIDEO_ASSET_SQL = "(a.media_kind = 'other' AND LOWER(a.extension) IN (" + ", ".join(
    f"'{extension}'" for extension in VIDEO_EXTENSIONS
) + "))"
TIER_SETTINGS = {
    "quiet": {"batch_size": 6, "workers": 4, "pace_ms": 40},
    "balanced": {"batch_size": 10, "workers": 8, "pace_ms": 0},
    "full": {"batch_size": 16, "workers": 12, "pace_ms": 0},
}


def build_payload(
    probabilities: list[float], labels: list[str] | tuple[str, ...] = LABELS,
) -> dict[str, Any]:
    """Normalize official class probabilities into the catalog payload."""
    if len(probabilities) != len(labels):
        raise ValueError("label and score counts differ")
    scores = {
        str(label).lower(): round(float(score), 7)
        for label, score in zip(labels, probabilities)
    }
    if set(scores) != set(LABELS):
        raise ValueError("unexpected Blue-Eye labels")
    label = max(LABELS, key=lambda item: scores[item])
    return {
        "label": label,
        "scores": {item: scores[item] for item in LABELS},
        "explicitScore": scores["explicit"],
        "suggestiveScore": scores["suggestive"],
        "nsfwScore": round(scores["explicit"] + scores["suggestive"], 7),
        "tags": [f"blue_eye:{label}"],
    }


def select_candidates(
    connection: sqlite3.Connection, source_id: int, arguments: argparse.Namespace,
) -> list[sqlite3.Row]:
    media_filter = "a.media_kind = 'image'"
    if arguments.videos_only:
        media_filter = VIDEO_ASSET_SQL
    elif arguments.include_videos:
        media_filter = f"({media_filter} OR {VIDEO_ASSET_SQL})"
    return select_safety_candidates(
        connection, source_id, arguments, ANALYSIS_KIND, MODEL_ID, MODEL_REVISION, media_filter=media_filter,
    )


def aggregate_video_frames(results: list[dict[str, Any]]) -> dict[str, Any]:
    worst = max(results, key=lambda result: (LABELS.index(result["label"]), result["nsfwScore"]))
    return {
        **worst,
        "mediaKind": "video",
        "framesSampled": len(results),
        "tags": [*worst["tags"], "blue_eye:video"],
    }


def save_result(
    connection: sqlite3.Connection,
    source_id: int,
    sha256: str,
    *,
    result: dict[str, Any] | None,
    error: str | None,
    provider: str = "PyTorch-CUDA-BF16",
    model_revision: str = MODEL_REVISION,
    commit: bool = True,
    keep_success: bool = False,
) -> None:
    rating = str(result["label"]) if result else None
    connection.execute(
        """
        INSERT INTO specialized_analysis(
          source_id, sha256, model_id, model_revision, preprocessing_version, provider,
          status, analyzed_at, error, analysis_kind, result_schema_version, rating,
          result_json, artifact_versions_json
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(source_id, sha256, analysis_kind, model_id, model_revision, preprocessing_version)
        DO UPDATE SET provider = excluded.provider, status = excluded.status,
          analyzed_at = excluded.analyzed_at, error = excluded.error,
          analysis_kind = excluded.analysis_kind, result_schema_version = excluded.result_schema_version,
          rating = excluded.rating, result_json = excluded.result_json,
          artifact_versions_json = excluded.artifact_versions_json
        WHERE NOT (? AND excluded.status = 'error' AND specialized_analysis.status = 'succeeded')
        """,
        (
            source_id, sha256, MODEL_ID, model_revision, PREPROCESSING_VERSION, provider,
            "error" if error else "succeeded", utc_now(), error, ANALYSIS_KIND,
            RESULT_SCHEMA_VERSION, rating, None if result is None else compact_json(result),
            compact_json({"modelId": MODEL_ID, "modelRevision": model_revision}),
            keep_success,
        ),
    )
    if commit:
        connection.commit()


def _load_modeling_module(snapshot: Path):
    module_path = snapshot / "modeling.py"
    spec = importlib.util.spec_from_file_location("blue_eye_release_modeling", module_path)
    if spec is None or spec.loader is None:
        raise RuntimeError("Blue-Eye 模型代码无法加载")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _open_source_rgb(path: Path) -> Any:
    """Decode HEIC/HEIF directly in a worker; leave source bytes untouched."""
    if path.suffix.casefold() in {".heic", ".heif"}:
        try:
            with tempfile.TemporaryDirectory(
                prefix="image-library-blue-eye-heif-",
                dir=fast_temp_dir(),
            ) as directory:
                decoded_path = Path(directory) / "frame.png"
                if heif_decode.decode_heif(path, decoded_path):
                    return fast_open_rgb(decoded_path)
        except (OSError, RuntimeError):
            pass
    return fast_open_rgb(path)


class BlueEyeEngine:
    analysis_kind = ANALYSIS_KIND
    model_id = MODEL_ID

    def __init__(self, gpu_memory_limit_mib: int) -> None:
        import numpy as np
        import torch
        from huggingface_hub import snapshot_download

        self.device = torch_device(torch)
        self.dtype = torch_inference_dtype(torch, self.device)
        if self.device == "cuda":
            total_mib = torch.cuda.get_device_properties(0).total_memory / (1024 * 1024)
            torch.cuda.set_per_process_memory_fraction(min(0.9, gpu_memory_limit_mib / total_mib), 0)
        snapshot = worker_model_root() / "blue-eye" / INSTALL_REVISION
        if not snapshot.is_dir():
            snapshot = Path(snapshot_download(
                MODEL_ID,
                revision=MODEL_REVISION,
                allow_patterns=["config.json", "model.safetensors", "modeling.py"],
            ))
        modeling = _load_modeling_module(snapshot)
        self.torch = torch
        self.np = np
        self.preprocess_uint8 = modeling.preprocess_uint8
        self.normalize = modeling.normalize
        self.model = modeling.BlueEyeClassifier.from_pretrained(str(snapshot), device=self.device)
        self.labels = [str(label).lower() for label in self.model.labels]
        if tuple(self.labels) != LABELS:
            raise RuntimeError("Blue-Eye 返回了无法识别的复核类别")
        self.model_revision = snapshot.name if len(snapshot.name) == 40 else MODEL_REVISION
        precision = {torch.bfloat16: "BF16", torch.float16: "FP16", torch.float32: "FP32"}
        self.provider = f"PyTorch-{self.device.upper()}-{precision[self.dtype]}"

    def preprocess(self, image: Any) -> Any:
        return self.preprocess_uint8(image, self.model.config)

    def analyze_batch(self, arrays: list[Any]) -> list[dict[str, Any]]:
        batch = self.torch.from_numpy(self.np.stack(arrays)).to(self.device, non_blocking=True)
        pixels = self.normalize(batch, self.model.config)
        with self.torch.inference_mode():
            probabilities = self.model.predict_proba(
                pixels, autocast_dtype=self.dtype if self.device != "cpu" else None,
            ).cpu().tolist()
        return [build_payload(row, self.labels) for row in probabilities]


def command_analyze(arguments: argparse.Namespace) -> int:
    database_path = arguments.database
    connection = worker_connection(database_path, readonly=True)
    decoder = worker_connection(database_path, readonly=True, check_same_thread=False)
    decoder.row_factory = sqlite3.Row
    output = ResultBatches(connection, arguments.worker_run, ("specialized_analysis",))
    try:
        source = source_record(connection, arguments.source_identity)
        source_id = int(source["id"])
        root = Path(str(source["linux_root"])).resolve(strict=True)
        candidates = select_candidates(connection, source_id, arguments)
        tier = TIER_SETTINGS[arguments.performance_tier]
        timing_events.stage(
            analysis_kind=ANALYSIS_KIND, stage="load", state="start",
            task="blue-eye-nsfw", model_id=MODEL_ID, model_revision=MODEL_REVISION,
        )
        started = time.monotonic()
        engine = BlueEyeEngine(arguments.gpu_memory_limit_mib)
        timing_events.stage(
            analysis_kind=ANALYSIS_KIND, stage="load", state="end",
            seconds=time.monotonic() - started, task="blue-eye-nsfw",
            model_id=MODEL_ID, model_revision=engine.model_revision, provider=engine.provider,
        )
        preview_root = str(arguments.preview_root or "").strip()
        thumbs_dir = (Path(preview_root).expanduser().resolve() / "thumbs") if preview_root else None
        total = len(candidates)
        succeeded = failed = 0

        def load_one(
            item: tuple[str, Path | None, bool, str | None],
        ) -> tuple[str, list[Any], str | None]:
            sha256, path, video, resolution_error = item
            if path is None:
                return sha256, [], resolution_error or "找不到文件"
            try:
                frames = (
                    extract_video_frames(path, num_frames=arguments.video_frames, max_side=640, sha256=sha256)
                    if video else [_open_source_rgb(path)]
                )
                if not frames:
                    raise ValueError("无法读取视频画面")
                return sha256, [engine.preprocess(frame) for frame in frames], None
            except Exception as error:
                return sha256, [], f"{type(error).__name__}:{str(error)[:900]}"

        print(f"Blue-Eye 开始复核，共 {total} 项。")
        def resolve_and_load(row):
            sha = str(row["sha256"])
            relative_path = str(row["relative_path"])
            video = Path(relative_path).suffix.casefold() in VIDEO_EXTENSIONS
            try:
                if not video:
                    cached = hq_cache.hq_cache_path(sha)
                    if cached.is_file() and cached.stat().st_size > 0:
                        return load_one((sha, cached, video, None))
                path = catalog.resolve_content_file(root, relative_path, sha, decoder, source_id)
                return load_one((sha, path, video, None))
            except FileNotFoundError as error:
                preview = thumbs_dir / f"{sha}.jpg" if thumbs_dir else None
                if not video and preview is not None and preview.is_file():
                    return load_one((sha, preview, video, None))
                return sha, [], f"{type(error).__name__}:{str(error)[:900]}"
            except Exception as error:
                return sha, [], f"{type(error).__name__}:{str(error)[:900]}"

        for start, chunk, loaded in prefetch_batches(
            candidates, tier["batch_size"], resolve_and_load, workers=tier["workers"],
        ):
            batch_started = time.monotonic()
            video_shas = {str(row["sha256"]) for row in chunk
                          if Path(str(row["relative_path"])).suffix.casefold() in VIDEO_EXTENSIONS}
            ready = [(sha, array) for sha, arrays, error in loaded if not error for array in arrays]
            errors = {sha: error for sha, _, error in loaded if error}
            frame_results: dict[str, list[dict[str, Any]]] = {}
            for frame_start in range(0, len(ready), tier["batch_size"]):
                frames = ready[frame_start:frame_start + tier["batch_size"]]
                try:
                    results = engine.analyze_batch([array for _, array in frames])
                    for (sha, _), result in zip(frames, results, strict=True):
                        frame_results.setdefault(sha, []).append(result)
                except Exception as error:
                    message = f"{type(error).__name__}:{str(error)[:900]}"
                    errors.update({sha: message for sha, _ in frames})
            result_by_sha = {
                sha: aggregate_video_frames(results) if sha in video_shas else results[0]
                for sha, results in frame_results.items() if sha not in errors
            }
            for offset, row in enumerate(chunk, 1):
                sha256 = str(row["sha256"])
                if errors.get(sha256, "").startswith(timing_events.IMAGE_TOO_LARGE + ":"):
                    timing_events.skip_large_image(sha256)
                    del errors[sha256]
                    continue
                result = result_by_sha.get(sha256)
                with output.writing():
                    if result is not None:
                        save_result(
                            output.db, source_id, sha256, result=result, error=None,
                            provider=engine.provider, model_revision=MODEL_REVISION, commit=False,
                        )
                        succeeded += 1
                    else:
                        prior_success = sha256 in video_shas and connection.execute(
                            """SELECT 1 FROM specialized_analysis
                               WHERE source_id=? AND sha256=? AND analysis_kind=? AND model_id=? AND model_revision=?
                                 AND preprocessing_version=? AND status='succeeded'""",
                            (source_id, sha256, ANALYSIS_KIND, MODEL_ID, MODEL_REVISION, PREPROCESSING_VERSION),
                        ).fetchone()
                        if not prior_success:
                            save_result(
                                output.db, source_id, sha256, result=None,
                                error=errors.get(sha256, "未能完成复核"), provider=engine.provider,
                                model_revision=MODEL_REVISION, commit=False,
                            )
                        failed += 1
                if start + offset <= 5 or start + offset == total or (start + offset) % 50 == 0:
                    summary = (
                        f"{LABEL_TEXT[result['label']]}，敏感合计 {result['nsfwScore']:.1%}"
                        if result else f"复核失败：{errors.get(sha256, '未能完成复核')}"
                    )
                    print(f"[{start + offset}/{total}] {sha256[:12]} {summary}", flush=True)
            output.close(publish=True)
            elapsed = (time.monotonic() - batch_started) / max(1, len(chunk))
            if result_by_sha:
                timing_events.item(
                    analysis_kind=ANALYSIS_KIND, task="blue-eye-nsfw", model_id=MODEL_ID,
                    model_revision=MODEL_REVISION, provider=engine.provider,
                    index=start + len(chunk), total=total, status="succeeded",
                    seconds=elapsed, item_count=len(result_by_sha),
                )
            if errors:
                timing_events.item(
                    analysis_kind=ANALYSIS_KIND, task="blue-eye-nsfw", model_id=MODEL_ID,
                    model_revision=MODEL_REVISION, provider=engine.provider,
                    index=None, total=total, status="failed", seconds=None,
                    item_count=len(errors),
                )
            if tier["pace_ms"]:
                time.sleep(tier["pace_ms"] / 1000)
        print(f"Blue-Eye 复核结束，成功 {succeeded} 项，失败 {failed} 项。")
        return 2 if failed else 0
    except KeyboardInterrupt:
        print("Blue-Eye 复核已停止，已完成的结果已保存。", file=sys.stderr)
        return 130
    finally:
        output.close(publish=False)
        decoder.close()
        connection.close()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Blue-Eye 图片和视频安全复核")
    parser.add_argument("--database", required=True)
    parser.add_argument("--worker-run", required=True, type=Path)
    parser.add_argument("--gpu-memory-limit-mib", type=int, default=12288)
    parser.add_argument("--performance-tier", choices=tuple(TIER_SETTINGS), default="balanced")
    parser.add_argument("--source-identity", required=True)
    parser.add_argument("--preview-root", default="")
    parser.add_argument("--album", default="")
    parser.add_argument("--input-path", default="")
    parser.add_argument("--extension", action="append")
    parser.add_argument("--include-videos", action="store_true", help="同时复核图片和视频")
    parser.add_argument("--videos-only", action="store_true", help="仅复核视频")
    parser.add_argument("--video-frames", type=int, default=DEFAULT_VIDEO_FRAMES, help="每段视频抽取的画面数")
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
    if not 4096 <= arguments.gpu_memory_limit_mib <= 14336:
        parser.error("显存上限必须在 4096 到 14336 之间")
    if arguments.album and arguments.input_path:
        parser.error("相册和文件路径只能选一个")
    if arguments.video_frames < 1:
        parser.error("每段视频抽取的画面数必须大于零")
    try:
        return int(arguments.handler(arguments))
    except Exception as error:
        print(f"Blue-Eye 复核失败：{error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
