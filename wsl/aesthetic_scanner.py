#!/usr/bin/env python3
"""Batch Aesthetic Predictor V2.5 (SigLIP) + Technical Sharpness scanner.

Read-only with respect to original photo files. Prefers cached 480px previews
for high-throughput GPU batching while computing Laplacian sharpness and
exposure balance in parallel CPU worker threads.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
from rendered_pixels import visible_pixels
import sys
import time
from typing import Any

import numpy as np
from PIL import Image

try:
    import pillow_heif
    pillow_heif.register_heif_opener()
except Exception:
    pass

import catalog
from batch_prefetch import prefetch_batches
import hq_cache
from library_scope import worker_connection
from platform_compat import local_model, torch_device, torch_inference_dtype, worker_model_root
from worker_handoff import ResultBatches
import timing_events

ANALYSIS_KIND = "aesthetic_quality"
MODEL_ID = "discus0434/aesthetic-predictor-v2-5"
MODEL_REVISION = "v2.5-siglip-so400m-384"

IMAGE_EXTENSIONS = {
    ".jpg", ".jpeg", ".jpe", ".png", ".webp", ".heic", ".heif",
    ".bmp", ".tif", ".tiff", ".avif", ".gif",
}


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _resolve_image_path(row: dict[str, Any], preview_root: str) -> Path | None:
    sha = str(row["sha256"])
    linux_root = str(row.get("linux_root") or "")
    rel = str(row.get("relative_path") or "")
    original = Path(linux_root) / rel if linux_root and rel else None
    return hq_cache.resolve_image_path(
        sha, original, preview_root, prefer_preview=True,
    )


def _compute_technical_metrics(rgb: np.ndarray) -> dict[str, Any]:
    """Compute resolution-normalized Laplacian sharpness and exposure balance."""
    import cv2

    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    h, w = gray.shape[:2]
    max_side = max(h, w)
    if max_side > 480:
        scale = 480.0 / max_side
        gray = cv2.resize(gray, (max(1, int(w * scale)), max(1, int(h * scale))), interpolation=cv2.INTER_AREA)
    lap_var = float(cv2.Laplacian(gray, cv2.CV_64F).var())
    # Map laplacian variance smoothly onto 0..100 (typical sharp photo: 150-1500, blurry: < 35)
    sharpness = min(100.0, max(0.0, round(math.log1p(max(0.0, lap_var)) / math.log1p(1200.0) * 100.0, 1)))
    mean_luma = float(gray.mean())
    std_luma = float(gray.std())
    is_blurry = lap_var < 35.0 and std_luma > 12.0
    exposure = "normal"
    if mean_luma < 32.0:
        exposure = "underexposed"
    elif mean_luma > 232.0:
        exposure = "overexposed"
    return {
        "sharpnessScore": sharpness,
        "laplacianVar": round(lap_var, 2),
        "isBlurry": is_blurry,
        "exposure": exposure,
    }


def _decode_one(row: dict[str, Any], preview_root: str) -> tuple[dict[str, Any], Image.Image | None, dict[str, Any] | None, str | None]:
    path = _resolve_image_path(row, preview_root)
    if path is None:
        return row, None, None, "源文件或预览图不存在"
    try:
        with Image.open(path) as img:
            img = visible_pixels(img)
            rgb = np.asarray(img)
            tech = _compute_technical_metrics(rgb)
            return row, img, tech, None
    except Image.DecompressionBombError:
        return row, None, None, timing_events.IMAGE_TOO_LARGE
    except Exception as exc:
        return row, None, None, f"解码失败: {exc}"


def _aesthetic_tier(score: float) -> str:
    if score >= 6.2:
        return "masterpiece"
    if score >= 5.5:
        return "high"
    if score >= 4.5:
        return "normal"
    return "low"


def _select_candidates(
    connection: Any,
    source_id: int,
    limit: int,
    force: bool,
    scope: str,
    classification: str,
) -> list[dict[str, Any]]:
    ext_list = ",".join(f"'{e}'" for e in sorted(IMAGE_EXTENSIONS))
    scope_sql = catalog.organization_scope_condition(scope)
    cls_sql = catalog.classification_scope_condition(classification, "q")
    conditions = [
        scope_sql,
        cls_sql,
        f"LOWER(a.extension) IN ({ext_list})",
        "NOT EXISTS (SELECT 1 FROM live_photo_pairs lp WHERE lp.source_id = q.source_id AND lp.video_sha256 = q.sha256)",
    ]
    if not force:
        conditions.append(
            "NOT EXISTS (SELECT 1 FROM specialized_analysis sa "
            "WHERE sa.source_id = q.source_id AND sa.sha256 = q.sha256 "
            f"AND sa.analysis_kind = '{ANALYSIS_KIND}' AND sa.model_revision = '{MODEL_REVISION}' "
            "AND sa.status = 'succeeded')"
        )
    where_sql = " AND ".join(conditions)
    sql = f"""
        SELECT q.sha256, q.relative_path, s.linux_root
        FROM ({catalog.ORGANIZATION_PROJECTION_SQL}) q
        JOIN assets a ON a.source_id = q.source_id AND a.relative_path = q.relative_path
        JOIN sources s ON s.id = q.source_id
        WHERE {where_sql}
        ORDER BY a.mtime_ns DESC, q.sha256
        LIMIT ?
    """
    rows = connection.execute(sql, (source_id, source_id, catalog.sqlite_limit(limit))).fetchall()
    return [dict(r) for r in rows]


def run_analyze(args: argparse.Namespace) -> int:
    import torch
    from aesthetic_predictor_v2_5 import convert_v2_5_from_siglip

    connection = worker_connection(args.database, readonly=True)
    results = ResultBatches(connection, args.worker_run, ("specialized_analysis",))
    try:
        source_row = connection.execute(
            "SELECT id, linux_root FROM sources WHERE identity = ?",
            (args.source_identity,),
        ).fetchone()
        if source_row is None:
            print(f"Source not found: {args.source_identity}", file=sys.stderr)
            return 1
        source_id = int(source_row["id"])
        candidates = _select_candidates(
            connection, source_id, args.limit, args.force, args.scope, args.classification,
        )
        total = len(candidates)
        if total == 0:
            print("Aesthetic quality scan: 0 pending item(s); everything up to date.")
            return 0

        device = torch_device(torch)
        dtype = torch_inference_dtype(torch, device)

        timing_events.emit(
            type="stage", task="aesthetic-scan", analysisKind=ANALYSIS_KIND,
            modelId=MODEL_ID, modelRevision=MODEL_REVISION, stage="load", state="start",
        )
        t_load = time.perf_counter()
        model, preprocessor = convert_v2_5_from_siglip(
            predictor_name_or_path=worker_model_root() / "aesthetic/aesthetic_predictor_v2_5.pth",
            encoder_model_name=local_model("aesthetic/siglip", "google/siglip-so400m-patch14-384"),
            low_cpu_mem_usage=True,
            trust_remote_code=True,
        )
        model = model.to(device=device, dtype=dtype).eval()
        load_sec = time.perf_counter() - t_load
        timing_events.emit(
            type="stage", task="aesthetic-scan", analysisKind=ANALYSIS_KIND,
            modelId=MODEL_ID, modelRevision=MODEL_REVISION, provider=device,
            stage="load", state="end", seconds=round(load_sec, 4),
        )
        print(
            f"Aesthetic quality scan: {total} item(s); {MODEL_ID}; device={device}; "
            f"batch={args.batch_size}; workers={args.workers}; pace-ms={args.pace_ms}; source is read-only",
            flush=True,
        )

        succeeded = 0
        failed = 0
        processed = 0
        batch_size = max(1, int(args.batch_size))
        workers = max(1, int(args.workers))
        pace_sec = max(0.0, float(args.pace_ms) / 1000.0)

        for start, chunk, decoded in prefetch_batches(
            candidates, batch_size, lambda row: _decode_one(row, args.preview_root), workers=workers,
        ):
            t_batch = time.perf_counter()
            failed_before_batch = failed

            valid_items: list[tuple[dict[str, Any], Image.Image, dict[str, Any]]] = []
            now = now_iso()

            for row, img, tech, err in decoded:
                if err == timing_events.IMAGE_TOO_LARGE:
                    timing_events.skip_large_image(row["sha256"])
                    processed += 1
                    continue
                if err or img is None or tech is None:
                    failed += 1
                    processed += 1
                    with results.writing():
                        results.db.execute(
                            """
                            INSERT INTO specialized_analysis (
                                source_id, sha256, analysis_kind, model_id, model_revision,
                                preprocessing_version, result_schema_version, provider,
                                status, error, result_json, analyzed_at
                            ) VALUES (?, ?, ?, ?, ?, 1, 1, ?, 'error', ?, '{}', ?)
                            ON CONFLICT(source_id, sha256, analysis_kind, model_id, model_revision, preprocessing_version) DO UPDATE SET
                                analysis_kind=excluded.analysis_kind,
                                status='error', error=excluded.error,
                                analyzed_at=excluded.analyzed_at
                            """,
                            (source_id, row["sha256"], ANALYSIS_KIND, MODEL_ID, MODEL_REVISION, device, err or "decode failed", now),
                        )
                else:
                    valid_items.append((row, img, tech))

            rows_to_upsert = []
            if valid_items:
                images = [item[1] for item in valid_items]
                pixel_values = preprocessor(images=images, return_tensors="pt").pixel_values
                pixel_values = pixel_values.to(device=device, dtype=dtype)
                with torch.inference_mode():
                    logits = model(pixel_values).logits.squeeze(-1).float().cpu().tolist()
                if isinstance(logits, (int, float)):
                    logits = [float(logits)]

                for (row, img, tech), score_raw in zip(valid_items, logits):
                    score = round(float(score_raw), 3)
                    tier = _aesthetic_tier(score)
                    payload = {
                        "aestheticScore": score,
                        "aestheticTier": tier,
                        **tech,
                    }
                    rows_to_upsert.append((
                        source_id, row["sha256"], ANALYSIS_KIND, MODEL_ID, MODEL_REVISION,
                        1, 1, device, "succeeded", "", json.dumps(payload, ensure_ascii=False), now,
                    ))
                    succeeded += 1
                    processed += 1
                    img.close()

                for row in rows_to_upsert:
                    with results.writing():
                        results.db.execute(
                            """
                            INSERT INTO specialized_analysis (
                                source_id, sha256, analysis_kind, model_id, model_revision,
                                preprocessing_version, result_schema_version, provider,
                                status, error, result_json, analyzed_at
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            ON CONFLICT(source_id, sha256, analysis_kind, model_id, model_revision, preprocessing_version) DO UPDATE SET
                                analysis_kind=excluded.analysis_kind,
                                status='succeeded', error='', result_json=excluded.result_json,
                                analyzed_at=excluded.analyzed_at
                            """,
                            row,
                        )
            batch_failures = failed - failed_before_batch
            batch_successes = len(rows_to_upsert)
            if batch_failures:
                timing_events.item(
                    task="aesthetic-scan", analysis_kind=ANALYSIS_KIND,
                    model_id=MODEL_ID, model_revision=MODEL_REVISION, provider=device,
                    index=processed - batch_successes, total=total, status="failed",
                    seconds=None, item_count=batch_failures,
                )
            if batch_successes:
                timing_events.item(
                    task="aesthetic-scan", analysis_kind=ANALYSIS_KIND,
                    model_id=MODEL_ID, model_revision=MODEL_REVISION, provider=device,
                    index=processed, total=total, status="succeeded",
                    seconds=(time.perf_counter() - t_batch) / len(chunk),
                    item_count=batch_successes,
                )
                last_row = valid_items[-1][0]
                last_score = round(float(logits[-1]), 2)
                last_sharp = valid_items[-1][2]["sharpnessScore"]
                print(
                    f"[{processed}/{total}] {last_row['sha256'][:12]} aesthetic={last_score} "
                    f"sharpness={last_sharp} tier={_aesthetic_tier(last_score)}",
                    flush=True,
                )

            if pace_sec > 0 and start + batch_size < total:
                time.sleep(pace_sec)

        results.close(publish=True)
        print(f"Aesthetic quality complete: succeeded={succeeded}; failed={failed}", flush=True)
        return 0 if failed == 0 else 2
    finally:
        results.close(publish=False)
        connection.close()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Aesthetic Predictor V2.5 + Sharpness scanner")
    parser.add_argument("--database", required=True)
    parser.add_argument("--worker-run", required=True, type=Path)
    sub = parser.add_subparsers(dest="command", required=True)
    analyze = sub.add_parser("analyze")
    analyze.add_argument("--source-identity", required=True)
    analyze.add_argument("--preview-root", default="")
    analyze.add_argument("--limit", type=int, default=200)
    analyze.add_argument("--batch-size", type=int, default=32)
    analyze.add_argument("--workers", type=int, default=4)
    analyze.add_argument("--pace-ms", type=int, default=0)
    analyze.add_argument("--scope", choices=("active", "archived", "all"), default="active")
    analyze.add_argument("--classification", choices=catalog.CLASSIFICATION_SCOPES, default="all")
    analyze.add_argument("--force", action="store_true")
    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    if args.command == "analyze":
        if args.limit < 0:
            parser.error("--limit must be nonnegative")
        return run_analyze(args)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
