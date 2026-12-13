#!/usr/bin/env python3
"""Incremental Clipstral indexing for videos and native-aspect-ratio images."""

from __future__ import annotations

import argparse
import json
import os
import signal
import sqlite3
import subprocess
import sys
import time
from collections.abc import Mapping
from contextlib import closing, redirect_stdout
from pathlib import Path
from rendered_pixels import visible_pixels
from typing import TYPE_CHECKING

import catalog
from batch_prefetch import prefetch_batches
from library_scope import shared_sha_sql, worker_connection
from platform_compat import default_data_root, local_model, torch_device, torch_inference_dtype
from worker_handoff import ResultBatches
import semantic_index
import timing_events
from video_frames import VIDEO_EXTENSIONS, extract_video_frames

if TYPE_CHECKING:
    from PIL import Image

MODEL_ID = semantic_index.CLIPSTRAL_MODEL_ID
BATCH_TIMING_UNIT = "batch-processing"
MEDIA_MODES = ("videos", "long_images", "all")
_VIDEO_SQL = "a.media_kind = 'other' AND LOWER(a.extension) IN (" + ", ".join(
    f"'{extension}'" for extension in VIDEO_EXTENSIONS
) + ")"
_TIMING = {"analysis_kind": "clipstral_index", "task": "clipstral-index", "model_id": MODEL_ID}


def python_executable(worker_root=None) -> str:
    python = (worker_root or default_data_root()) / "venvs/blue-eye/bin/python"
    return str(python) if python.is_file() and os.access(python, os.X_OK) else sys.executable


def select_candidates(
    connection: sqlite3.Connection, source_id: int, media_mode: str = "videos", limit: int = 0,
    *, force: bool = False, scope: str = "active", classification: str = "all",
) -> list[dict]:
    candidates, _ = candidate_plan(
        connection, source_id, media_mode, limit, force=force, scope=scope, classification=classification,
    )
    return candidates


def candidate_plan(
    connection: sqlite3.Connection, source_id: int, media_mode: str = "videos", limit: int = 0,
    *, force: bool = False, scope: str = "active", classification: str = "all",
) -> tuple[list[dict], int]:
    filters = {
        "videos": f"({_VIDEO_SQL})",
        "long_images": """(a.media_kind = 'image' AND EXISTS (
            SELECT 1 FROM asset_metadata m
            WHERE m.source_id = a.source_id AND m.sha256 = a.sha256
              AND min(m.width, m.height) > 0 AND max(m.width, m.height) >= 2.0 * min(m.width, m.height)
        ))""",
        "all": f"(a.media_kind = 'image' OR ({_VIDEO_SQL}))",
    }
    if media_mode not in filters:
        raise ValueError("未知文件范围")
    if limit < 0:
        raise ValueError("处理数量不能小于零")
    shared = shared_sha_sql(getattr(connection, "sub_scope", ""), ":source_id", "a.sha256")
    cursor = connection.execute(
        f"""SELECT a.sha256, MAX(CASE WHEN ({_VIDEO_SQL}) THEN 1 ELSE 0 END) AS is_video,
                   {shared} AS shared
            FROM assets a
            WHERE a.source_id = :source_id AND {catalog.scope_condition(scope)}
              AND {catalog.classification_scope_condition(classification)}
              AND {filters[media_mode]}
              AND (:force OR NOT EXISTS (
                  SELECT 1 FROM asset_embeddings e
                  WHERE e.source_id = a.source_id AND e.sha256 = a.sha256 AND e.model_id = :model_id
              ))
            GROUP BY a.sha256 ORDER BY a.sha256""",
        {"source_id": source_id, "model_id": MODEL_ID, "force": force},
    )
    candidates = []
    skipped = 0
    for sha, video, shared_item in cursor:
        if shared_item:
            skipped += 1
        elif not limit or len(candidates) < limit:
            candidates.append({"sha256": sha, "is_video": bool(video)})
    return candidates, skipped


def clipstral_status(connection: sqlite3.Connection, source_id: int | None) -> dict:
    video_total, video_indexed, image_total, image_indexed = connection.execute(
        f"""SELECT COUNT(DISTINCT CASE WHEN ({_VIDEO_SQL}) THEN a.sha256 END),
                   COUNT(DISTINCT CASE WHEN ({_VIDEO_SQL}) THEN e.sha256 END),
                   COUNT(DISTINCT CASE WHEN a.media_kind = 'image' THEN a.sha256 END),
                   COUNT(DISTINCT CASE WHEN a.media_kind = 'image' THEN e.sha256 END)
            FROM assets a LEFT JOIN asset_embeddings e
              ON e.source_id = a.source_id AND e.sha256 = a.sha256 AND e.model_id = ?
            WHERE a.source_id = ? AND a.state = 'active'
              AND (a.media_kind = 'image' OR ({_VIDEO_SQL}))""",
        (MODEL_ID, source_id),
    ).fetchone()
    total_indexed = semantic_index.indexed_count(connection, source_id, MODEL_ID)
    return {
        "videoIndexed": video_indexed, "videoTotal": video_total,
        "imageIndexed": image_indexed, "imageTotal": image_total,
        "totalIndexed": total_indexed, "modelId": MODEL_ID, "ready": total_indexed > 0,
    }


class ClipstralEncoder:
    def __init__(self, model_id: str = MODEL_ID) -> None:
        if sys.platform == "darwin":
            # Unsupported MPS operators in the text encoder can run on CPU.
            os.environ.setdefault("PYTORCH_ENABLE_MPS_FALLBACK", "1")
        import torch
        from transformers import AutoImageProcessor, AutoModel, AutoProcessor, AutoTokenizer

        self.torch = torch
        self.device = torch_device(torch)
        self.dtype = torch_inference_dtype(torch, self.device)
        if model_id == MODEL_ID:
            model_id = local_model("clipstral", model_id)
        try:
            self.processor = AutoProcessor.from_pretrained(model_id, trust_remote_code=True)
        except ValueError:
            self.processor = None
        # The official checkpoint publishes separate image processor and tokenizer classes.
        self.image_processor = getattr(self.processor, "image_processor", None)
        self.tokenizer = getattr(self.processor, "tokenizer", None)
        if self.image_processor is None:
            self.image_processor = AutoImageProcessor.from_pretrained(
                model_id, trust_remote_code=True, use_cv2_resize=False,
            )
        if self.tokenizer is None:
            self.tokenizer = AutoTokenizer.from_pretrained(model_id, trust_remote_code=True)
        self.model = AutoModel.from_pretrained(
            model_id, torch_dtype=self.dtype, trust_remote_code=True,
        ).eval().to(self.device)

    def _move(self, value):
        if isinstance(value, (list, tuple)):
            return [self._move(item) for item in value]
        if self.torch.is_tensor(value):
            if value.is_floating_point():
                return value.to(device=self.device, dtype=self.dtype)
            return value.to(device=self.device)
        return value

    def _vectors(self, output, modality: str, attention_mask=None) -> list[list[float]]:
        torch = self.torch
        if not torch.is_tensor(output):
            for name in (f"{modality}_embeds", "pooler_output", "last_hidden_state"):
                feature = output.get(name) if isinstance(output, Mapping) else getattr(output, name, None)
                if feature is not None:
                    output = feature
                    break
            else:
                if isinstance(output, (tuple, list)) and output:
                    output = output[0]
        if not torch.is_tensor(output):
            raise ValueError("无法读取画面或文字的特征")
        output = output.float()
        if output.ndim == 3:
            if attention_mask is not None and attention_mask.shape == output.shape[:2]:
                mask = attention_mask.unsqueeze(-1)
                output = (output * mask).sum(dim=1) / mask.sum(dim=1).clamp_min(1)
            else:
                output = output.mean(dim=1)
        if output.ndim == 1:
            output = output.unsqueeze(0)
        if output.ndim != 2 or output.shape[1] != 1024 or not torch.isfinite(output).all():
            raise ValueError("画面或文字的特征格式有误")
        if (torch.linalg.vector_norm(output, dim=1) == 0).any():
            raise ValueError("画面或文字的特征为空")
        return torch.nn.functional.normalize(output, dim=-1).cpu().tolist()

    def _encode(self, features, modality: str) -> list[list[float]]:
        inputs = {name: self._move(value) for name, value in features.items()}
        method = getattr(self.model, f"get_{modality}_features", self.model)
        with self.torch.inference_mode():
            return self._vectors(method(**inputs), modality, inputs.get("attention_mask"))

    def encode_text(self, query: str) -> list[float]:
        tokens = self.tokenizer([query], padding=True, return_tensors="pt")
        return self._encode(tokens, "text")[0]

    def encode_images(self, images: list[Image.Image]) -> list[list[float]]:
        return self._encode(self.image_processor(images), "image")

    def encode_video(self, frames: list[Image.Image]) -> list[float]:
        if not frames:
            raise ValueError("视频没有可用的画面")
        native = getattr(self.model, "get_video_features", None)
        if native is not None:
            # Keep the native clip small enough for joint attention across eight frames.
            if len({frame.size for frame in frames}) == 1:
                try:
                    pixels = self.image_processor(frames, size=224)["pixel_values"]
                    video = self.torch.stack(list(self._move(pixels)))
                    with self.torch.inference_mode():
                        return self._vectors(native([video]), "video")[0]
                except (KeyError, TypeError, ValueError, NotImplementedError):
                    pass
        elif self.processor is not None:
            try:
                features = self.processor(videos=[frames], return_tensors="pt")
                if features:
                    return self._encode(features, "video")[0]
            except (TypeError, ValueError, NotImplementedError):
                pass
        # Encode in small groups so incompatible containers/processors still have a bounded fallback.
        vectors = []
        for start in range(0, len(frames), 2):
            vectors.extend(self.encode_images(frames[start:start + 2]))
        pooled = [sum(column) / len(vectors) for column in zip(*vectors)]
        if not any(pooled):
            raise ValueError("无法合成视频画面特征")
        return semantic_index.normalize_vector(pooled)


def _asset_path(
    connection: sqlite3.Connection, source_id: int, root: Path, sha: str, scope: str,
    *, video: bool, preview_root: str | None,
) -> Path | None:
    if not video:
        import hq_cache

        cached = hq_cache.resolve_image_path(sha, None)
        if cached is not None:
            return cached
    original = None
    for _, base, relative in catalog.content_path_candidates(connection, source_id, root, sha):
        if (scope == "active" and base != root) or (scope == "archived" and base == root):
            continue
        candidate = catalog.existing_content_path(base, relative)
        if candidate is not None and catalog.hash_file(candidate) == sha:
            original = candidate
            break
    if video:
        return original
    return hq_cache.resolve_image_path(sha, original, preview_root)


def _read_image(path: Path) -> Image.Image:
    from PIL import Image

    if path.suffix.lower() in catalog.HEIF_EXTENSIONS:
        import pillow_heif

        pillow_heif.register_heif_opener()
    with Image.open(path) as image:
        return visible_pixels(image)


def _index(args: argparse.Namespace, stopped) -> None:
    from PIL.Image import DecompressionBombError

    with closing(worker_connection(args.database, readonly=True)) as connection, ResultBatches(
        connection, args.worker_run, ("asset_embeddings", "zero_shot_prompt_cache")
    ) as results:
        connection.row_factory = sqlite3.Row
        source_id = catalog.get_source_id(connection, args.source_identity)
        root = Path(connection.execute("SELECT linux_root FROM sources WHERE id = ?", (source_id,)).fetchone()[0])
        candidates, skipped = candidate_plan(
            connection, source_id, args.media_mode, args.limit,
            force=args.force, scope=args.scope, classification=args.classification,
        )
        print(f"待处理 {len(candidates)} 项 · 作用域跳过 {skipped} 项", flush=True)
        if skipped:
            timing_events.item(status="skipped", seconds=None, item_count=skipped,
                               error_code="shared_sha_outside_scope", checked=False, **_TIMING)
        needs_prompts = semantic_index.cached_prompt_vectors(connection) is None
        if not candidates:
            timing_events.progress(0, total=0, written=0, skipped=skipped, failed=0)
            if not needs_prompts:
                return
        if stopped():
            return
        with timing_events.StageTimer(stage="load", **_TIMING):
            encoder = ClipstralEncoder()
        if needs_prompts:
            vectors_json = json.dumps(semantic_index.encode_prompts(encoder))
            with results.writing():
                results.db.execute("INSERT INTO zero_shot_prompt_cache VALUES (?, ?, ?)",
                                   (MODEL_ID, semantic_index.prompt_key(), vectors_json))
        pace = {"quiet": 0.08, "balanced": 0.03, "full": 0.0}[args.performance_tier]
        decoder = worker_connection(args.database, readonly=True, check_same_thread=False)
        decoder.row_factory = sqlite3.Row

        def decode(candidate):
            sha, video = candidate["sha256"], candidate["is_video"]
            try:
                path = _asset_path(decoder, source_id, root, sha, args.scope,
                                   video=video, preview_root=args.preview_root)
                if path is None:
                    return None, "missing_file"
                media = extract_video_frames(path, sha256=sha) if video else _read_image(path)
                return media, ""
            except (OSError, ValueError, RuntimeError, subprocess.SubprocessError, DecompressionBombError) as error:
                return None, type(error).__name__

        def image_vectors(images):
            if not images:
                return []
            try:
                vectors = encoder.encode_images(images)
                if len(vectors) != len(images):
                    raise ValueError("Unexpected image embedding count")
                return [(vector, "") for vector in vectors]
            except (OSError, ValueError, RuntimeError) as error:
                if len(images) == 1:
                    return [(None, type(error).__name__)]
            middle = len(images) // 2
            return image_vectors(images[:middle]) + image_vectors(images[middle:])

        try:
            batch_started = time.monotonic()
            for start, batch, decoded in prefetch_batches(candidates, args.batch_size, decode, stopped=stopped):
                images = [media for row, (media, _) in zip(batch, decoded, strict=True)
                          if media is not None and not row["is_video"]]
                vectors = iter(image_vectors(images))
                pending = []
                events = []
                for index, (row, (media, error_code)) in enumerate(
                    zip(batch, decoded, strict=True), start + 1,
                ):
                    vector = None
                    if media is not None:
                        try:
                            if row["is_video"]:
                                vector = encoder.encode_video(media)
                            else:
                                vector, error_code = next(vectors)
                        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
                            error_code = type(error).__name__
                    if vector is not None:
                        pending.append((index, row["sha256"], vector))
                    status = "succeeded" if vector is not None else (
                        "skipped" if error_code in {"missing_file", "DecompressionBombError"} else "failed"
                    )
                    events.append((index, status, error_code))
                indexed_at = catalog.utc_now()
                for _, sha, vector in pending:
                    with results.writing():
                        semantic_index.upsert_embeddings(results.db, source_id, MODEL_ID, [(sha, vector)], indexed_at)
                results.item(len(batch) - len(pending))
                # Decoding overlaps inference and a batch shares one model call.
                # Use elapsed time between commits to measure throughput.
                committed_at = time.monotonic()
                seconds = (committed_at - batch_started) / len(batch)
                batch_started = committed_at
                for index, status, error_code in events:
                    timing_events.item(
                        status=status, seconds=seconds if status != "skipped" else None,
                        unit=BATCH_TIMING_UNIT,
                        index=index, total=len(candidates), error_code=error_code,
                        sha256=candidates[index - 1]["sha256"], **_TIMING,
                    )
                print(f"{events[-1][0]} / {len(candidates)}; saved {len(pending)}", flush=True)
                if pace and not stopped():
                    time.sleep(pace * len(batch))
        finally:
            if stopped():
                results.close(publish=False)
            decoder.close()


def _query_worker() -> int:
    encoder = None
    for line in sys.stdin:
        try:
            query = json.loads(line)
            with redirect_stdout(sys.stderr):
                if encoder is None:
                    encoder = ClipstralEncoder()
                response = {"ready": True} if query is None else {"vector": encoder.encode_text(query)}
        except Exception as error:
            print(f"视频与长图搜索暂不可用：{error}", file=sys.stderr, flush=True)
            response = {"error": "视频与长图搜索暂不可用"}
        print(json.dumps(response, ensure_ascii=False), flush=True)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="为视频和原生比例图片建立搜索索引")
    parser.add_argument("--query-worker", action="store_true")
    parser.add_argument("--database")
    parser.add_argument("--worker-run", type=Path)
    parser.add_argument("--source-identity")
    parser.add_argument("--preview-root")
    parser.add_argument("--media-mode", choices=MEDIA_MODES, default="videos")
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--batch-size", type=int, default=2 if sys.platform == "darwin" else 8)
    parser.add_argument("--performance-tier", choices=("balanced", "full", "quiet"), default="balanced")
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--scope", choices=("active", "archived", "all"), default="active")
    parser.add_argument("--classification", choices=catalog.CLASSIFICATION_SCOPES, default="all")
    args = parser.parse_args(argv)
    if args.query_worker:
        return _query_worker()
    if not args.database or not args.source_identity or not args.worker_run:
        parser.error("请指定图片库数据库和来源")
    if args.limit < 0 or args.batch_size < 1:
        parser.error("处理数量不能小于零，批量大小必须大于零")

    stop_requested = False

    def request_stop(_signum, _frame):
        nonlocal stop_requested
        stop_requested = True

    signal.signal(signal.SIGTERM, request_stop)
    signal.signal(signal.SIGINT, request_stop)
    begun = time.monotonic()
    status = "failed"
    try:
        _index(args, lambda: stop_requested)
        status = "stopped" if stop_requested else "succeeded"
    finally:
        timing_events.run(status=status, total_seconds=time.monotonic() - begun, **_TIMING)
    return 130 if stop_requested else 0


if __name__ == "__main__":
    raise SystemExit(main())
