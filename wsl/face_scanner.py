#!/usr/bin/env python3
"""Offline Face Detection & DBSCAN People Clustering via InsightFace (buffalo_l).

Read-only with respect to original photo files. Detects faces via SCRFD +
extracts 512-dim ArcFace embeddings on CUDA ONNXRuntime, saves square face
avatar crops to runtime cache, and clusters recurring people with DBSCAN.
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sqlite3
import sys
import time
from typing import Any

import numpy as np
from PIL import Image, ImageOps

try:
    import pillow_heif
    pillow_heif.register_heif_opener()
except Exception:
    pass

import catalog
import hq_cache
import timing_events

ANALYSIS_KIND = "face_detection"
MODEL_ID = "insightface/buffalo_l"
MODEL_REVISION = "buffalo_l-scrfd-arcface-v1"

IMAGE_EXTENSIONS = {
    ".jpg", ".jpeg", ".jpe", ".png", ".webp", ".heic", ".heif",
    ".bmp", ".tif", ".tiff", ".avif",
}


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def ensure_face_tables(connection: sqlite3.Connection) -> None:
    connection.executescript(
        """
        CREATE TABLE IF NOT EXISTS face_clusters (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            source_id INTEGER NOT NULL REFERENCES sources(id),
            name TEXT NOT NULL,
            is_named INTEGER NOT NULL DEFAULT 0,
            face_count INTEGER NOT NULL DEFAULT 0,
            cover_face_id INTEGER,
            centroid BLOB,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS face_cluster_pending (
            source_id INTEGER PRIMARY KEY REFERENCES sources(id),
            generation INTEGER NOT NULL
        );
        CREATE INDEX IF NOT EXISTS face_clusters_source_idx
            ON face_clusters(source_id, face_count DESC);

        CREATE TABLE IF NOT EXISTS face_detections (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            source_id INTEGER NOT NULL REFERENCES sources(id),
            sha256 TEXT NOT NULL,
            face_index INTEGER NOT NULL,
            bbox_json TEXT NOT NULL,
            det_score REAL NOT NULL,
            age INTEGER,
            gender TEXT,
            embedding BLOB NOT NULL,
            crop_relpath TEXT NOT NULL DEFAULT '',
            cluster_id INTEGER REFERENCES face_clusters(id) ON DELETE SET NULL,
            updated_at TEXT NOT NULL,
            UNIQUE(source_id, sha256, face_index)
        );
        CREATE INDEX IF NOT EXISTS face_detections_source_sha_idx
            ON face_detections(source_id, sha256);
        CREATE INDEX IF NOT EXISTS face_detections_source_cluster_idx
            ON face_detections(source_id, cluster_id);
        """
    )
    catalog.ensure_face_cluster_preferences(connection)


def _resolve_image_path(row: dict[str, Any], preview_root: str) -> Path | None:
    # Prefer preview for speed when available (480px is plenty for portraits/selfies);
    # fall back to original when preview is missing.
    sha = str(row["sha256"])
    linux_root = str(row.get("linux_root") or "")
    rel = str(row.get("relative_path") or "")
    original = Path(linux_root) / rel if linux_root and rel else None
    return hq_cache.resolve_image_path(
        sha, original, preview_root, prefer_preview=True,
    )


def _decode_bgr(row: dict[str, Any], preview_root: str, max_side: int = 960) -> tuple[dict[str, Any], np.ndarray | None, str | None]:
    import cv2

    path = _resolve_image_path(row, preview_root)
    if path is None:
        return row, None, "源文件或预览图不存在"
    try:
        with Image.open(path) as img:
            img = ImageOps.exif_transpose(img).convert("RGB")
            w, h = img.size
            if max(w, h) > max_side:
                scale = max_side / float(max(w, h))
                img = img.resize((max(1, int(w * scale)), max(1, int(h * scale))), Image.Resampling.BILINEAR)
            rgb = np.asarray(img)
            bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
            return row, bgr, None
    except Exception as exc:
        return row, None, f"解码失败: {exc}"


def _save_face_crop(bgr: np.ndarray, bbox: list[float], crop_path: Path) -> bool:
    import cv2

    try:
        h, w = bgr.shape[:2]
        x1, y1, x2, y2 = bbox
        bw = max(1.0, x2 - x1)
        bh = max(1.0, y2 - y1)
        cx = (x1 + x2) / 2.0
        cy = (y1 + y2) / 2.0
        side = max(bw, bh) * 1.45
        nx1 = max(0, int(round(cx - side / 2.0)))
        ny1 = max(0, int(round(cy - side / 2.0)))
        nx2 = min(w, int(round(cx + side / 2.0)))
        ny2 = min(h, int(round(cy + side / 2.0)))
        if nx2 <= nx1 + 4 or ny2 <= ny1 + 4:
            return False
        crop = bgr[ny1:ny2, nx1:nx2]
        crop = cv2.resize(crop, (160, 160), interpolation=cv2.INTER_AREA)
        crop_path.parent.mkdir(parents=True, exist_ok=True)
        cv2.imwrite(str(crop_path), crop, [int(cv2.IMWRITE_JPEG_QUALITY), 88])
        return True
    except Exception:
        return False


def _select_candidates(
    connection: sqlite3.Connection,
    source_id: int,
    limit: int,
    force: bool,
    scope: str,
    classification: str,
    photos_only: bool,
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
    if photos_only:
        conditions.append("q.category IN ('photo', 'other', 'figure')")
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


def run_clustering(
    connection: sqlite3.Connection,
    source_id: int,
    eps: float = 0.45,
    min_samples: int = 3,
) -> dict[str, int]:
    """Cluster all face embeddings for source_id with DBSCAN while preserving custom names."""
    ensure_face_tables(connection)
    pending = connection.execute(
        "SELECT generation FROM face_cluster_pending WHERE source_id = ?", (source_id,),
    ).fetchone()
    rows = connection.execute(
        "SELECT id, sha256, det_score, embedding FROM face_detections WHERE source_id = ? ORDER BY id",
        (source_id,),
    ).fetchall()
    if not rows:
        with connection:
            connection.execute("BEGIN IMMEDIATE")
            if connection.execute("SELECT 1 FROM face_detections WHERE source_id = ?", (source_id,)).fetchone():
                raise RuntimeError("New face detections arrived during clustering; retry")
            connection.execute("DELETE FROM face_clusters WHERE source_id = ?", (source_id,))
            connection.execute("DELETE FROM face_cluster_pending WHERE source_id = ?", (source_id,))
        return {"faces": 0, "clusters": 0}

    from sklearn.cluster import DBSCAN

    face_ids = [int(r["id"]) for r in rows]
    det_scores = [float(r["det_score"]) for r in rows]
    vectors = np.vstack([np.frombuffer(r["embedding"], dtype=np.float32) for r in rows])
    norms = np.linalg.norm(vectors, axis=1, keepdims=True)
    norms = np.where(norms == 0, 1.0, norms)
    vectors = vectors / norms

    clustering = DBSCAN(eps=float(eps), min_samples=max(2, int(min_samples)), metric="cosine", n_jobs=-1)
    labels = clustering.fit_predict(vectors)

    connection.execute("BEGIN IMMEDIATE")
    if connection.execute("SELECT generation FROM face_cluster_pending WHERE source_id = ?",
                          (source_id,)).fetchone() != pending:
        connection.rollback()
        raise RuntimeError("Face detections changed during clustering; retry")
    existing_people = connection.execute(
        """SELECT id, name, is_named, is_pinned, is_hidden, centroid FROM face_clusters
           WHERE source_id = ? AND (is_named OR is_pinned OR is_hidden) AND centroid IS NOT NULL""",
        (source_id,),
    ).fetchall()
    saved_centroids = []
    for r in existing_people:
        vec = np.frombuffer(r["centroid"], dtype=np.float32)
        if vec.size == 512:
            norm = np.linalg.norm(vec)
            if norm > 0:
                saved_centroids.append((r, vec / norm))

    # Reset clusters for this source cleanly
    connection.execute("UPDATE face_detections SET cluster_id = NULL WHERE source_id = ?", (source_id,))
    connection.execute("DELETE FROM face_clusters WHERE source_id = ?", (source_id,))

    grouped: dict[int, list[int]] = {}
    for idx, lbl in enumerate(labels):
        lbl_int = int(lbl)
        if lbl_int < 0:
            continue
        grouped.setdefault(lbl_int, []).append(idx)

    # Sort clusters largest-first
    sorted_groups = sorted(grouped.values(), key=lambda idxs: -len(idxs))
    now = now_iso()
    used_ids: set[int] = set()
    used_names = {str(row["name"]) for row in existing_people if row["is_named"]}
    auto_idx = 1
    cluster_count = 0

    for idxs in sorted_groups:
        centroid = vectors[idxs].mean(axis=0)
        cnorm = float(np.linalg.norm(centroid))
        if cnorm > 0:
            centroid = centroid / cnorm
        # Pick highest-confidence detection as avatar cover
        best_idx = max(idxs, key=lambda i: det_scores[i])
        cover_face_id = face_ids[best_idx]

        matched = None
        best_sim = 0.62
        for previous, vector in saved_centroids:
            if previous["id"] in used_ids:
                continue
            sim = float(np.dot(centroid, vector))
            if sim > best_sim:
                best_sim = sim
                matched = previous

        if matched is not None:
            used_ids.add(matched["id"])
        if matched is not None and matched["is_named"]:
            name = matched["name"]
        else:
            while f"人物 {auto_idx}" in used_names:
                auto_idx += 1
            name = f"人物 {auto_idx}"
            auto_idx += 1

        cur = connection.execute(
            """
            INSERT INTO face_clusters
              (id, source_id, name, is_named, is_pinned, is_hidden, face_count, cover_face_id, centroid, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (matched["id"] if matched is not None else None, source_id, name,
             matched["is_named"] if matched is not None else 0,
             matched["is_pinned"] if matched is not None else 0,
             matched["is_hidden"] if matched is not None else 0,
             len(idxs), cover_face_id, centroid.astype(np.float32).tobytes(), now),
        )
        cid = int(cur.lastrowid)
        connection.executemany(
            "UPDATE face_detections SET cluster_id = ? WHERE id = ?",
            [(cid, face_ids[i]) for i in idxs],
        )
        cluster_count += 1

    connection.execute("DELETE FROM face_cluster_pending WHERE source_id = ?", (source_id,))
    connection.commit()
    return {"faces": len(rows), "clusters": cluster_count}


def run_analyze(args: argparse.Namespace) -> int:
    connection, _ = catalog.connect_database(args.database)
    try:
        ensure_face_tables(connection)
        source_row = connection.execute(
            "SELECT id, linux_root FROM sources WHERE identity = ?",
            (args.source_identity,),
        ).fetchone()
        if source_row is None:
            print(f"Source not found: {args.source_identity}", file=sys.stderr)
            return 1
        source_id = int(source_row["id"])

        if args.cluster_only:
            stats = run_clustering(connection, source_id, eps=args.eps, min_samples=args.min_samples)
            print(f"Face clustering complete: faces={stats['faces']}; clusters={stats['clusters']}", flush=True)
            return 0

        candidates = _select_candidates(
            connection, source_id, args.limit, args.force, args.scope, args.classification, args.photos_only,
        )
        total = len(candidates)
        pending_clusters = connection.execute(
            "SELECT 1 FROM face_cluster_pending WHERE source_id = ?", (source_id,),
        ).fetchone() is not None
        if total == 0:
            if pending_clusters:
                run_clustering(connection, source_id, eps=args.eps, min_samples=args.min_samples)
            print("Face scan: 0 pending item(s).", flush=True)
            return 0

        import onnxruntime as ort
        try:
            ort.preload_dlls()
        except Exception:
            pass
        from insightface.app import FaceAnalysis

        model_dir = Path(args.model_dir).expanduser()
        model_dir.mkdir(parents=True, exist_ok=True)
        crop_root = Path(args.crop_root).expanduser()
        crop_root.mkdir(parents=True, exist_ok=True)

        timing_events.emit(
            type="stage", task="face-scan", analysisKind=ANALYSIS_KIND,
            modelId=MODEL_ID, modelRevision=MODEL_REVISION, stage="load", state="start",
        )
        t_load = time.perf_counter()
        app = FaceAnalysis(
            name="buffalo_l",
            root=str(model_dir),
            providers=["CUDAExecutionProvider", "CPUExecutionProvider"],
        )
        app.prepare(ctx_id=0, det_size=(640, 640), det_thresh=float(args.det_thresh))
        load_sec = time.perf_counter() - t_load
        timing_events.emit(
            type="stage", task="face-scan", analysisKind=ANALYSIS_KIND,
            modelId=MODEL_ID, modelRevision=MODEL_REVISION, provider="CUDAExecutionProvider",
            stage="load", state="end", seconds=round(load_sec, 4),
        )
        print(
            f"Face scan: {total} item(s); {MODEL_ID}; workers={args.workers}; "
            f"pace-ms={args.pace_ms}; det-thresh={args.det_thresh}; source is read-only",
            flush=True,
        )

        succeeded = 0
        failed = 0
        faces_found = 0
        processed = 0
        faces_changed = pending_clusters
        workers = max(1, int(args.workers))
        pace_sec = max(0.0, float(args.pace_ms) / 1000.0)
        chunk_size = max(8, workers * 4)

        with ThreadPoolExecutor(max_workers=workers) as pool:
            for start in range(0, total, chunk_size):
                chunk = candidates[start : start + chunk_size]
                decoded = list(pool.map(lambda r: _decode_bgr(r, args.preview_root), chunk))
                now = now_iso()

                for row, bgr, err in decoded:
                    t_item = time.perf_counter()
                    sha = str(row["sha256"])
                    if err or bgr is None:
                        failed += 1
                        processed += 1
                        connection.execute(
                            """
                            INSERT INTO specialized_analysis (
                                source_id, sha256, analysis_kind, model_id, model_revision,
                                preprocessing_version, result_schema_version, provider,
                                status, error, result_json, analyzed_at
                            ) VALUES (?, ?, ?, ?, ?, 1, 1, 'CUDAExecutionProvider', 'error', ?, '{}', ?)
                            ON CONFLICT(source_id, sha256, model_id, model_revision, preprocessing_version) DO UPDATE SET
                                analysis_kind=excluded.analysis_kind,
                                status='error', error=excluded.error,
                                analyzed_at=excluded.analyzed_at
                            """,
                            (source_id, sha, ANALYSIS_KIND, MODEL_ID, MODEL_REVISION, err or "decode failed", now),
                        )
                        continue

                    faces = app.get(bgr)
                    prior_faces = connection.execute(
                        "SELECT face_index, bbox_json, det_score, age, gender, embedding, crop_relpath "
                        "FROM face_detections WHERE source_id = ? AND sha256 = ? ORDER BY face_index",
                        (source_id, sha),
                    ).fetchall()
                    detection_rows = []
                    face_summaries = []
                    h, w = bgr.shape[:2]
                    for idx, face in enumerate(faces):
                        det_score = float(getattr(face, "det_score", 0.0))
                        emb = getattr(face, "normed_embedding", None)
                        if emb is None:
                            raw_emb = getattr(face, "embedding", None)
                            if raw_emb is None:
                                continue
                            norm = float(np.linalg.norm(raw_emb))
                            emb = raw_emb / norm if norm > 0 else raw_emb
                        emb_arr = np.asarray(emb, dtype=np.float32)
                        if emb_arr.size != 512:
                            continue
                        bbox = [round(float(v), 1) for v in face.bbox.tolist()]
                        # Skip tiny background noise faces (< 24px)
                        if (bbox[2] - bbox[0]) < 24 or (bbox[3] - bbox[1]) < 24:
                            continue
                        age = int(getattr(face, "age", 0)) if getattr(face, "age", None) is not None else None
                        gender_raw = getattr(face, "gender", None)
                        gender = "M" if gender_raw == 1 else ("F" if gender_raw == 0 else "")
                        crop_rel = f"{sha[:2]}/{sha}_{idx}.jpg"
                        detection_rows.append((
                            idx, json.dumps([round(bbox[0] / w, 4), round(bbox[1] / h, 4),
                                             round(bbox[2] / w, 4), round(bbox[3] / h, 4)]),
                            round(det_score, 4), age, gender, emb_arr.tobytes(), crop_rel,
                        ))
                        _save_face_crop(bgr, bbox, crop_root / crop_rel)
                        face_summaries.append({
                            "index": idx, "detScore": round(det_score, 3),
                            "age": age, "gender": gender,
                        })
                        faces_found += 1

                    if [tuple(row) for row in prior_faces] != detection_rows:
                        connection.execute(
                            "DELETE FROM face_detections WHERE source_id = ? AND sha256 = ?",
                            (source_id, sha),
                        )
                        connection.executemany(
                            """INSERT INTO face_detections (
                                source_id, sha256, face_index, bbox_json, det_score,
                                age, gender, embedding, crop_relpath, updated_at
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                            [(source_id, sha, *row, now) for row in detection_rows],
                        )
                        connection.execute(
                            """INSERT INTO face_cluster_pending VALUES (?, 1)
                               ON CONFLICT(source_id) DO UPDATE SET generation = generation + 1""",
                            (source_id,),
                        )
                        faces_changed = True

                    payload = {
                        "faceCount": len(face_summaries),
                        "faces": face_summaries,
                    }
                    connection.execute(
                        """
                        INSERT INTO specialized_analysis (
                            source_id, sha256, analysis_kind, model_id, model_revision,
                            preprocessing_version, result_schema_version, provider,
                            status, error, result_json, analyzed_at
                        ) VALUES (?, ?, ?, ?, ?, 1, 1, 'CUDAExecutionProvider', 'succeeded', '', ?, ?)
                        ON CONFLICT(source_id, sha256, model_id, model_revision, preprocessing_version) DO UPDATE SET
                            analysis_kind=excluded.analysis_kind,
                            status='succeeded', error='', result_json=excluded.result_json,
                            analyzed_at=excluded.analyzed_at
                        """,
                        (source_id, sha, ANALYSIS_KIND, MODEL_ID, MODEL_REVISION, json.dumps(payload, ensure_ascii=False), now),
                    )
                    succeeded += 1
                    processed += 1
                    item_sec = time.perf_counter() - t_item
                    if processed % 16 == 0 or processed == total or len(face_summaries) > 0:
                        print(f"[{processed}/{total}] {sha[:12]} faces={len(face_summaries)}", flush=True)
                    timing_events.emit(
                        type="item", task="face-scan", analysisKind=ANALYSIS_KIND,
                        modelId=MODEL_ID, modelRevision=MODEL_REVISION, provider="CUDAExecutionProvider",
                        index=processed, total=total, status="succeeded",
                        unit="processing", seconds=round(item_sec, 4),
                    )
                    if pace_sec > 0 and processed < total:
                        time.sleep(pace_sec)

                connection.commit()

        summary = ""
        if faces_changed:
            stats = run_clustering(connection, source_id, eps=args.eps, min_samples=args.min_samples)
            summary = f"; total-faces={stats['faces']}; clusters={stats['clusters']}"
        print(
            f"Face scan complete: succeeded={succeeded}; failed={failed}; detected-faces={faces_found}{summary}",
            flush=True,
        )
        return 0 if failed == 0 else 2
    finally:
        connection.close()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="InsightFace buffalo_l face detection & DBSCAN clustering")
    parser.add_argument("--database", default=str(Path.home() / ".local/share/image-library/catalog.sqlite3"))
    parser.add_argument("--model-dir", default=str(Path.home() / ".local/share/image-library/models/insightface"))
    parser.add_argument("--crop-root", default=str(Path.home() / ".local/share/image-library/faces"))
    sub = parser.add_subparsers(dest="command", required=True)
    analyze = sub.add_parser("analyze")
    analyze.add_argument("--source-identity", required=True)
    analyze.add_argument("--preview-root", default="")
    analyze.add_argument("--limit", type=int, default=200)
    analyze.add_argument("--workers", type=int, default=4)
    analyze.add_argument("--pace-ms", type=int, default=0)
    analyze.add_argument("--det-thresh", type=float, default=0.55)
    analyze.add_argument("--eps", type=float, default=0.45)
    analyze.add_argument("--min-samples", type=int, default=3)
    analyze.add_argument("--scope", choices=("active", "archived", "all"), default="active")
    analyze.add_argument("--classification", choices=catalog.CLASSIFICATION_SCOPES, default="all")
    analyze.add_argument("--photos-only", action="store_true")
    analyze.add_argument("--cluster-only", action="store_true")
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
