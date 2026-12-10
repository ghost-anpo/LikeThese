#!/usr/bin/env python3
"""Incremental SigLIP2 indexing and cosine search for the SQLite catalog."""

from __future__ import annotations

import argparse
import heapq
import json
import math
from concurrent.futures import ThreadPoolExecutor
import sqlite3
import struct
import subprocess
import sys
import threading
import time
from collections import defaultdict
from collections.abc import Iterable, Sequence, Set
from contextlib import closing
from pathlib import Path
from typing import TYPE_CHECKING, TypeVar

if TYPE_CHECKING:
    import numpy as np

import catalog
import timing_events
from library_scope import worker_connection
from multimodel_insights import space_filter_sql

DEFAULT_MODEL_ID = "google/siglip2-so400m-patch14-384"
_Row = TypeVar("_Row")
_VECTOR_MATRIX_LOCK = threading.Lock()
_VECTOR_MATRIX_CACHE: dict[
    tuple[str, int, str],
    tuple[tuple[int, str | None], dict[int, tuple[np.ndarray, list[str], dict[str, int]]]],
] = {}

# Archives move files out of the source tree and mark their asset rows missing.
_IMAGE_EXTENSIONS = ", ".join(f"'{extension}'" for extension in sorted(catalog.IMAGE_EXTENSIONS))
_ARCHIVED_IMAGE_FILTER = " OR ".join(
    f"lower(i.original_relative_path) GLOB '*{extension}'" for extension in sorted(catalog.IMAGE_EXTENSIONS)
)
_IMAGE_PATHS_CTE = f"""
    WITH image_paths(source_id, sha256, relative_path, archive_root, archive_name) AS (
        SELECT source_id, sha256, relative_path, NULL, NULL
        FROM assets WHERE source_id = :source_id AND state = 'active'
          AND lower(extension) IN ({_IMAGE_EXTENSIONS})
        UNION ALL
        SELECT i.source_id, i.sha256, i.original_relative_path, b.archive_root, b.name
        FROM archive_items i JOIN archive_batches b ON b.id = i.batch_id
        WHERE i.source_id = :source_id AND i.state = 'archived'
          AND ({_ARCHIVED_IMAGE_FILTER})
    )
"""
_PATH_ORDER = "archive_root IS NOT NULL, relative_path, archive_root, archive_name"


def normalize_vector(values: Sequence[float]) -> list[float]:
    norm = math.hypot(*values)
    if not math.isfinite(norm):
        raise ValueError("embedding must have a finite norm")
    return [float(value) / norm for value in values] if norm else [0.0] * len(values)


def pack_vector_f16(values: Sequence[float]) -> bytes:
    return struct.pack(f"<{len(values)}e", *values)


def unpack_vector_f16(blob: bytes, dim: int) -> list[float]:
    if dim < 0 or len(blob) != 2 * dim:
        raise ValueError("embedding blob length does not match its dimension")
    return list(struct.unpack(f"<{dim}e", blob))


def cosine_top_k(
    query_vec: Sequence[float], entries: Sequence[tuple[str, bytes, int]],
    *, limit: int = 60, min_score: float = 0.0,
) -> list[tuple[str, float]]:
    dim = len(query_vec)
    if dim == 0 or limit <= 0:
        return []
    query = normalize_vector(query_vec)
    compatible = [(sha, blob) for sha, blob, size in entries if size == dim and len(blob) == 2 * dim]
    if not compatible:
        return []
    try:
        import numpy as np
    except ImportError:
        unpack = struct.Struct(f"<{dim}e").unpack

        def dot(blob: bytes) -> float:
            values = unpack(blob)
            norm = math.hypot(*values)
            return sum(a * b for a, b in zip(query, values)) / norm if norm else 0.0

        scores = [dot(blob) for _, blob in compatible]
    else:
        matrix = np.frombuffer(b"".join(blob for _, blob in compatible), dtype="<f2")
        matrix = matrix.reshape(-1, dim).astype(np.float32)
        norms = np.linalg.norm(matrix, axis=1)
        dots = matrix @ np.asarray(query, dtype=np.float32)
        scores = np.divide(dots, norms, out=np.zeros_like(dots), where=norms != 0).tolist()

    ranked = [
        (sha, max(-1.0, min(1.0, score)))
        for (sha, _), score in zip(compatible, scores) if math.isfinite(score)
    ]
    ranked.sort(key=lambda item: item[1], reverse=True)
    return [item for item in ranked if item[1] >= min_score][:limit]


def _normalized_matrices(
    rows: Iterable[tuple[_Row, bytes, int]],
) -> dict[int, tuple[np.ndarray, list[_Row]]]:
    import numpy as np

    groups = defaultdict(list)
    for row, blob, dim in rows:
        if dim > 0 and len(blob) == 2 * dim:
            groups[dim].append((row, blob))
    matrices = {}
    for dim, entries in groups.items():
        labels, blobs = zip(*entries)
        matrix = np.frombuffer(b"".join(blobs), dtype="<f2").reshape(-1, dim).astype(np.float32)
        norms = np.linalg.norm(matrix, axis=1, keepdims=True)
        np.divide(matrix, norms, out=matrix, where=norms != 0)
        matrix.flags.writeable = False
        matrices[dim] = (matrix, list(labels))
    return matrices


def _cached_embeddings(connection: sqlite3.Connection, source_id: int, model_id: str):
    db_path = next(path for _, name, path in connection.execute("PRAGMA database_list") if name == "main")
    params = (source_id, model_id)
    key = (db_path, *params)
    with _VECTOR_MATRIX_LOCK:
        # Read the signature and matrix from the same SQLite snapshot.
        own_transaction = not connection.in_transaction
        if own_transaction:
            connection.execute("BEGIN")
        try:
            signature = tuple(connection.execute(
                "SELECT COUNT(*), MAX(indexed_at) FROM main.asset_embeddings WHERE source_id = ? AND model_id = ?",
                params,
            ).fetchone())
            cached = _VECTOR_MATRIX_CACHE.get(key) if db_path else None
            if cached is not None and cached[0] == signature:
                return cached[1]
            rows = connection.execute(
                """SELECT sha256, vector_f16, dim FROM main.asset_embeddings
                   WHERE source_id = ? AND model_id = ? ORDER BY sha256""", params,
            )
            matrices = {
                dim: (matrix, shas, {sha: i for i, sha in enumerate(shas)})
                for dim, (matrix, shas) in _normalized_matrices(rows).items()
            }
            if db_path:
                _VECTOR_MATRIX_CACHE[key] = (signature, matrices)
            return matrices
        finally:
            if own_transaction:
                connection.execute("ROLLBACK")


def rank_cached_embeddings(
    connection: sqlite3.Connection, source_id: int, model_id: str,
    query_vector: Sequence[float], *, allowed_shas: Set[str] | None = None,
    exclude_sha: str = "", min_score: float = -1.0, limit: int = 80,
) -> list[tuple[str, float]]:
    if not len(query_vector) or limit <= 0 or (allowed_shas is not None and not allowed_shas):
        return []
    import numpy as np

    cached = _cached_embeddings(connection, source_id, model_id).get(len(query_vector))
    if cached is None:
        return []
    matrix, shas, sha_to_idx = cached
    scores = matrix @ np.asarray(normalize_vector(query_vector), dtype=np.float32)
    indices = range(len(shas)) if allowed_shas is None else sorted(
        sha_to_idx[sha] for sha in allowed_shas if sha in sha_to_idx
    )
    ranked = []
    for i in indices:
        sha, score = shas[i], float(scores[i])
        if sha != exclude_sha and math.isfinite(score):
            score = max(-1.0, min(1.0, score))
            if score >= min_score:
                ranked.append((sha, score))
    return heapq.nlargest(limit, ranked, key=lambda item: item[1])


def find_semantic_duplicate_groups(
    connection: sqlite3.Connection, source_id: int, model_id: str, *,
    allowed_shas: Set[str], min_similarity: float = 0.94, max_groups: int = 80,
    block_size: int = 1024,
) -> list[dict]:
    """Group connected matches. Similarity bounds describe the qualifying links."""
    if len(allowed_shas) < 2 or max_groups <= 0:
        return []
    if block_size <= 0:
        raise ValueError("block_size must be positive")
    import numpy as np

    groups = []
    for matrix, shas, sha_to_idx in _cached_embeddings(connection, source_id, model_id).values():
        indices = sorted(sha_to_idx[sha] for sha in allowed_shas if sha in sha_to_idx)
        count = len(indices)
        if count < 2:
            continue
        if count != len(shas):
            matrix = matrix[indices]

        parents = list(range(count))
        sizes = [1] * count
        low_scores = [1.0] * count
        high_scores = [-1.0] * count

        def root(index: int) -> int:
            while parents[index] != index:
                parents[index] = parents[parents[index]]
                index = parents[index]
            return index

        for start in range(0, count, block_size):
            stop = min(start + block_size, count)
            scores = matrix[start:stop] @ matrix[start:].T
            for row in range(stop - start):
                # Within this block, only include the entries above the diagonal.
                candidates = scores[row, row + 1:]
                columns = np.flatnonzero(candidates >= min_similarity)
                for column, score in zip(columns.tolist(), candidates[columns].tolist()):
                    left, right = root(start + row), root(start + row + 1 + column)
                    if left != right:
                        if sizes[left] < sizes[right]:
                            left, right = right, left
                        parents[right] = left
                        sizes[left] += sizes[right]
                        low_scores[left] = min(low_scores[left], low_scores[right])
                        high_scores[left] = max(high_scores[left], high_scores[right])
                    score = min(1.0, score)
                    low_scores[left] = min(low_scores[left], score)
                    high_scores[left] = max(high_scores[left], score)

        members = defaultdict(list)
        for index, original_index in enumerate(indices):
            representative = root(index)
            if sizes[representative] > 1:
                members[representative].append(shas[original_index])
        for representative, group_shas in members.items():
            groups.append({
                "groupId": f"semantic-{group_shas[0]}",
                "maxSimilarity": high_scores[representative],
                "minSimilarity": low_scores[representative],
                "shas": group_shas,
            })

    return sorted(groups, key=lambda group: (
        -group["maxSimilarity"], -len(group["shas"]), group["groupId"],
    ))[:max_groups]


def select_unindexed_assets(
    connection: sqlite3.Connection, source_id: int, model_id: str, limit: int = 500,
    *, ingest_selected: bool = False,
) -> list[dict]:
    selection = "AND p.sha256 IN (SELECT sha256 FROM temp.ingest_selection)" if ingest_selected else ""
    cursor = connection.execute(
        _IMAGE_PATHS_CTE + f"""
        , candidates AS (
            SELECT *, ROW_NUMBER() OVER (
                PARTITION BY sha256 ORDER BY {_PATH_ORDER}
            ) AS path_rank
            FROM image_paths p
            WHERE NOT EXISTS (
                SELECT 1 FROM asset_embeddings e
                WHERE e.source_id = :source_id AND e.sha256 = p.sha256 AND e.model_id = :model_id
            )
            {selection}
        )
        SELECT sha256, relative_path, archive_root, archive_name FROM candidates
        WHERE path_rank = 1 ORDER BY sha256 LIMIT :limit
        """,
        {"source_id": source_id, "model_id": model_id, "limit": catalog.sqlite_limit(limit)},
    )
    columns = [column[0] for column in cursor.description]
    return [dict(zip(columns, row)) for row in cursor]


def upsert_embeddings(
    connection: sqlite3.Connection, source_id: int, model_id: str,
    items: Sequence[tuple[str, Sequence[float]]], indexed_at: str,
) -> int:
    rows = [
        (source_id, sha, model_id, len(values), pack_vector_f16(normalize_vector(values)), indexed_at)
        for sha, values in items
    ]
    connection.executemany(
        """
        INSERT INTO asset_embeddings(source_id, sha256, model_id, dim, vector_f16, indexed_at)
        VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT(source_id, sha256, model_id) DO UPDATE SET
            dim = excluded.dim, vector_f16 = excluded.vector_f16, indexed_at = excluded.indexed_at
        """,
        rows,
    )
    return len(rows)


def total_assets(connection: sqlite3.Connection, source_id: int) -> int:
    return connection.execute(
        _IMAGE_PATHS_CTE + "SELECT COUNT(DISTINCT sha256) FROM image_paths",
        {"source_id": source_id},
    ).fetchone()[0]


def indexed_count(connection: sqlite3.Connection, source_id: int, model_id: str) -> int:
    return connection.execute(
        "SELECT COUNT(*) FROM asset_embeddings WHERE source_id = ? AND model_id = ?",
        (source_id, model_id),
    ).fetchone()[0]


def _search_image_filters(
    source_id: int,
    *, category: str = "", year: str = "", has_note: bool = False, privacy: str = "",
    space: str = "all",
) -> tuple[list[str], list[str], dict]:
    joins = []
    conditions = [space_filter_sql(space, "p")]
    parameters = {"source_id": source_id}
    if category:
        # The organization projection's two placeholders both scope by source.
        organization = catalog.ORGANIZATION_PROJECTION_SQL.replace("?", ":source_id")
        joins.append(
            f"JOIN ({organization}) q "
            "ON q.source_id = :source_id AND q.sha256 = p.sha256"
        )
        conditions.append("q.category = :category")
        parameters["category"] = category
    if year:
        conditions.append(
            "EXISTS (SELECT 1 FROM asset_metadata m WHERE m.source_id = :source_id "
            "AND m.sha256 = p.sha256 AND substr(m.taken_at, 1, 4) = :year)"
        )
        parameters["year"] = year
    if has_note:
        conditions.append(
            "EXISTS (SELECT 1 FROM memory_notes n WHERE n.source_id = :source_id "
            "AND n.sha256 = p.sha256 AND trim(n.note) <> '')"
        )
    if privacy == "unset":
        conditions.append(
            "NOT EXISTS (SELECT 1 FROM manual_privacy_state mp WHERE mp.source_id = :source_id "
            "AND mp.sha256 = p.sha256)"
        )
    elif privacy:
        conditions.append(
            "EXISTS (SELECT 1 FROM manual_privacy_state mp WHERE mp.source_id = :source_id "
            "AND mp.sha256 = p.sha256 AND mp.tag = :privacy)"
        )
        parameters["privacy"] = privacy
    return joins, conditions, parameters


def searchable_asset_shas(
    connection: sqlite3.Connection, source_id: int, *,
    category: str = "", year: str = "", has_note: bool = False, privacy: str = "",
    space: str = "all", model_id: str | None = None, video_extensions: Sequence[str] = (),
) -> set[str]:
    joins, conditions, parameters = _search_image_filters(
        source_id, category=category, year=year, has_note=has_note, privacy=privacy, space=space,
    )
    if model_id is not None:
        conditions.append(
            "EXISTS (SELECT 1 FROM asset_embeddings e WHERE e.source_id = p.source_id "
            "AND e.sha256 = p.sha256 AND e.model_id = :model_id)"
        )
        parameters["model_id"] = model_id
    paths_cte = _IMAGE_PATHS_CTE
    paths = "image_paths"
    if video_extensions:
        placeholders = ", ".join(f":video_{index}" for index in range(len(video_extensions)))
        parameters.update({f"video_{index}": extension for index, extension in enumerate(video_extensions)})
        paths_cte += f"""
        , searchable_paths AS (
            SELECT source_id, sha256 FROM image_paths
            UNION ALL
            SELECT a.source_id, a.sha256 FROM assets a
            WHERE a.source_id = :source_id AND a.media_kind = 'other'
              AND lower(a.extension) IN ({placeholders}) AND {catalog.scope_condition("all")}
        )
        """
        paths = "searchable_paths"
    return {sha for (sha,) in connection.execute(
        paths_cte + f"""
        SELECT DISTINCT p.sha256 FROM {paths} p
        {' '.join(joins)} WHERE {' AND '.join(conditions)}
        """, parameters,
    )}


def searchable_image_shas(connection: sqlite3.Connection, source_id: int, **filters) -> set[str]:
    return searchable_asset_shas(connection, source_id, **filters)


def search_entries(
    connection: sqlite3.Connection, source_id: int, model_id: str,
    *, category: str = "", year: str = "", has_note: bool = False, privacy: str = "",
    space: str = "all",
    exclude_sha: str = "",
) -> list[tuple[str, bytes, int]]:
    joins, conditions, parameters = _search_image_filters(
        source_id, category=category, year=year, has_note=has_note, privacy=privacy, space=space,
    )
    conditions.extend(["e.source_id = :source_id", "e.model_id = :model_id"])
    parameters["model_id"] = model_id
    if exclude_sha:
        conditions.append("e.sha256 <> :exclude_sha")
        parameters["exclude_sha"] = exclude_sha
    rows = connection.execute(
        _IMAGE_PATHS_CTE + f"""
        SELECT e.sha256, e.vector_f16, e.dim FROM asset_embeddings e
        JOIN (SELECT DISTINCT source_id, sha256 FROM image_paths) p
          ON p.source_id = e.source_id AND p.sha256 = e.sha256
        {' '.join(joins)}
        WHERE {' AND '.join(conditions)} ORDER BY e.sha256
        """,
        parameters,
    )
    return [(sha, blob, dim) for sha, blob, dim in rows]


class Siglip2Encoder:
    def __init__(self, model_id: str = DEFAULT_MODEL_ID, device: str | None = None) -> None:
        import torch
        from transformers import AutoModel, AutoProcessor

        self.torch = torch
        self.device = torch.device(device or ("cuda" if torch.cuda.is_available() else "cpu"))
        self.dtype = torch.bfloat16 if self.device.type == "cuda" else torch.float32
        self.processor = AutoProcessor.from_pretrained(model_id, use_fast=True)
        self.model = AutoModel.from_pretrained(model_id, torch_dtype=self.dtype).to(self.device).eval()

    def encode_images(self, paths: list[Path], batch_size: int = 32, workers: int = 4) -> dict[Path, list[float]]:
        # The shared decoder lazily uses Pillow, EXIF orientation, and heif_decode.
        from PIL import Image
        from joycaption import open_image

        if batch_size < 1:
            raise ValueError("batch size must be positive")
        def _load_one(path: Path):
            try:
                img = open_image(path)
                img.thumbnail((512, 512))
                return path, img
            except (OSError, RuntimeError, Image.DecompressionBombError, subprocess.SubprocessError) as error:
                print(f"Skipping {path}: {error}", file=sys.stderr)
                return path, None

        result = {}
        with ThreadPoolExecutor(max_workers=max(1, int(workers))) as pool:
            for start in range(0, len(paths), batch_size):
                chunk = paths[start:start + batch_size]
                loaded = [(p, img) for p, img in pool.map(_load_one, chunk) if img is not None]
                if not loaded:
                    continue
                try:
                    inputs = self.processor(images=[img for _, img in loaded], return_tensors="pt")
                finally:
                    for _, img in loaded:
                        img.close()
                inputs = {
                    k: v.to(device=self.device, dtype=(self.dtype if v.is_floating_point() else v.dtype))
                    for k, v in inputs.items()
                }
                with self.torch.inference_mode():
                    vectors = self.model.get_image_features(**inputs).float().cpu().tolist()
                result.update((path, normalize_vector(vector)) for (path, _), vector in zip(loaded, vectors))
        return result

    _CJK_VISUAL_ALIASES: dict[str, tuple[str, ...]] = {
        "酒": ("liquor bottle, alcohol, wine, beer, cocktail",),
        "白酒": ("chinese baijiu liquor glass bottle",),
        "啤酒": ("beer glass or beer bottle",),
        "猫": ("cat, kitten, pet cat",),
        "狗": ("dog, puppy, pet dog",),
        "花": ("flowers, blooming blossoms",),
        "樱花": ("cherry blossoms, sakura",),
        "海": ("ocean, sea, beach, coastline",),
        "雪": ("snow, winter snow scene",),
        "日落": ("sunset, evening golden hour sky",),
        "夕阳": ("sunset, evening golden hour sky",),
        "夜景": ("city night view, night lights",),
        "美食": ("delicious food, meal on a table",),
        "拉面": ("ramen noodle soup bowl",),
        "咖啡": ("coffee cup, cafe drink",),
        "奶茶": ("milk tea, boba drink",),
        "蛋糕": ("cake, dessert pastry",),
        "火锅": ("hotpot meal",),
        "车": ("car, automobile, vehicle",),
        "二次元": ("anime illustration, 2d artwork",),
        "插画": ("digital illustration, anime artwork",),
        "漫画": ("manga comic page, black and white comic",),
        "手办": ("anime figurine, collectible figure",),
        "截图": ("phone screenshot, app ui screen",),
        "聊天": ("chat message screenshot, messaging app",),
        "代码": ("source code on computer screen, programming ide",),
        "文档": ("document page, paper, receipt, text",),
        "发票": ("receipt, invoice, order bill",),
        "银行卡": ("credit card, debit bank card",),
        "自拍": ("selfie portrait photo of a person",),
    }

    def encode_text(self, text: str) -> list[float]:
        raw = text.strip()
        prompts = [
            f"a photo of {raw}",
            f"an image showing {raw}",
            f"一张关于{raw}的照片或图片",
            raw,
        ]
        for key, aliases in self._CJK_VISUAL_ALIASES.items():
            if key == raw or (len(key) >= 2 and key in raw):
                for alias in aliases:
                    prompts.append(f"a photo of {alias}")
                    prompts.append(f"an image of {alias}")
        inputs = self.processor(
            text=prompts, padding="max_length", truncation=True,
            max_length=self.model.config.text_config.max_position_embeddings, return_tensors="pt",
        ).to(self.device)
        with self.torch.inference_mode():
            feats = self.model.get_text_features(**inputs).float()
            feats = feats / feats.norm(dim=-1, keepdim=True).clamp(min=1e-6)
            mean_vec = feats.mean(dim=0).cpu().tolist()
        return normalize_vector(mean_vec)


def _resolve_index_path(
    connection: sqlite3.Connection, source_id: int, root: Path, asset: dict,
    preview_root: Path | None = None,
) -> Path | None:
    sha = asset["sha256"]
    if preview_root is not None:
        for thumb in (
            preview_root / sha[:2] / f"{sha}.jpg",
            preview_root / "thumbs" / f"{sha}.jpg",
            preview_root / f"{sha}.jpg",
        ):
            if thumb.is_file():
                return thumb
    primary = (asset["relative_path"], asset["archive_root"], asset["archive_name"])

    from joycaption import resolve_source_file

    def verify(relative_path: str, archive_root: str | None, archive_name: str | None) -> Path:
        base = root if archive_root is None else (Path(archive_root) / archive_name).resolve()
        return resolve_source_file(base, relative_path, sha)

    try:
        return verify(*primary)
    except (OSError, ValueError, RuntimeError) as error:
        detail = str(error)
    copies = connection.execute(
        _IMAGE_PATHS_CTE + f"""
        SELECT relative_path, archive_root, archive_name FROM image_paths
        WHERE sha256 = :sha256 ORDER BY {_PATH_ORDER}
        """,
        {"source_id": source_id, "sha256": sha},
    )
    for copy in copies:
        if tuple(copy) != primary:
            try:
                return verify(*copy)
            except (OSError, ValueError, RuntimeError):
                continue
    print(f"Skipping {asset['relative_path']}: {detail}", file=sys.stderr)
    return None


def _index(arguments: argparse.Namespace) -> None:
    root = Path(arguments.source_root).expanduser().resolve(strict=True)
    preview_root = Path(arguments.preview_root).expanduser().resolve() if getattr(arguments, "preview_root", None) else None
    if not root.is_dir():
        raise ValueError("source root must be a directory")
    connection, _ = catalog.connect_database(arguments.database)
    with closing(connection):
        source_id = catalog.get_source_id(connection, arguments.source_identity)
        selection = getattr(arguments, "ingest_selection", None)
        if selection is not None:
            catalog.load_ingest_selection(connection, selection)
        assets = select_unindexed_assets(
            connection, source_id, arguments.model_id, arguments.limit, ingest_selected=selection is not None,
        )
        if not assets:
            timing_events.progress(0, total=0, written=0, skipped=0, failed=0)
            _emit({"status": "complete", "indexed": 0, "skipped": 0, "total": 0})
            return
        with timing_events.StageTimer(analysis_kind="semantic-index", task="semantic-index", stage="load"):
            encoder = Siglip2Encoder(arguments.model_id)
        workers = max(1, int(getattr(arguments, "workers", 4)))
        pace_sec = max(0.0, float(getattr(arguments, "pace_ms", 0)) / 1000.0)
        pending = []
        indexed = skipped = 0
        for start in range(0, len(assets), arguments.batch_size):
            batch = assets[start:start + arguments.batch_size]
            paths = {}
            for asset in batch:
                path = _resolve_index_path(connection, source_id, root, asset, preview_root)
                if path is not None:
                    paths[path] = asset["sha256"]
            vectors = encoder.encode_images(list(paths), arguments.batch_size, workers=workers)
            pending.extend((paths[path], vector) for path, vector in vectors.items())
            completed = {paths[path] for path in vectors}
            for asset in batch:
                if asset["sha256"] not in completed:
                    timing_events.emit(type="sample", sha256=asset["sha256"], status="failed",
                                       errorCode="embedding_input_failed")
            skipped += len(batch) - len(vectors)
            while len(pending) >= 100:
                with connection:
                    indexed += upsert_embeddings(
                        connection, source_id, arguments.model_id, pending[:100], catalog.utc_now(),
                    )
                del pending[:100]
                _emit({"status": "progress", "indexed": indexed, "skipped": skipped, "total": len(assets)})
            timing_events.progress(start + len(batch), total=len(assets), written=indexed, skipped=0, failed=skipped)
            if pace_sec > 0 and start + arguments.batch_size < len(assets):
                time.sleep(pace_sec)
        if pending:
            with connection:
                indexed += upsert_embeddings(
                    connection, source_id, arguments.model_id, pending, catalog.utc_now(),
                )
        timing_events.progress(len(assets), total=len(assets), written=indexed, skipped=0, failed=skipped)
        _emit({"status": "complete", "indexed": indexed, "skipped": skipped, "total": len(assets)})


def _query(arguments: argparse.Namespace) -> None:
    database = Path(arguments.database).expanduser().resolve()
    with closing(worker_connection(database, readonly=True)) as connection:
        source_id = catalog.get_source_id(connection, arguments.source_identity)
        model_id = arguments.model_id
        # An older catalog can be queried before either index or review initialization.
        exists = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'asset_embeddings'"
        ).fetchone()
        entries = search_entries(connection, source_id, model_id) if exists else []
    matches = []
    if entries:
        vector = Siglip2Encoder(model_id).encode_text(arguments.text)
        matches = cosine_top_k(vector, entries, limit=arguments.limit)
    _emit({
        "query": arguments.text, "modelId": model_id,
        "items": [{"sha256": sha, "semanticScore": round(score, 4)} for sha, score in matches],
    })



ZERO_SHOT_CATEGORY_PROMPTS: dict[str, tuple[str, ...]] = {
    "photo": (
        "a real-world camera photograph of daily life, scenery, people, food, or objects",
        "一张现实世界相机拍摄的日常照片、风景或人物摄影",
    ),
    "artwork": (
        "an anime illustration, manga drawing, digital painting, comic art, or fanart",
        "一张二次元动漫插画、漫画、数字绘画或同人作品",
    ),
    "screenshot": (
        "a phone or computer screen capture showing an app interface, chat messages, webpage, or settings",
        "一张手机或电脑屏幕截图，包含软件界面、聊天记录、网页或订单页面",
    ),
    "game": (
        "a video game screenshot with 3D RPG gameplay, an Elden Ring scene, or a game HUD",
        "一张电子游戏实机画面、游戏角色界面、主机或电脑游戏截图",
    ),
    "meme": (
        "an internet meme, reaction image, or funny caption over a picture",
        "一张搞笑表情包、熊猫头、二次元梗图或带吐槽文字的聊天斗图",
    ),
    "document": (
        "a scanned paper document, receipt, invoice, book page, presentation slide, or ID card",
        "一张纸质文档、票据、收据、书页、PPT 或证件扫描件",
    ),
    "figure": (
        "a full-body human pose reference, cosplay portrait, or anatomy figure study",
        "一张人体姿势参考、Cosplay 全身照或人像构图参考",
    ),
}


def classify_embedding_against_prompts(
    image_vec: Sequence[float],
    prompt_vectors: dict[str, Sequence[float]],
    *,
    min_score: float = 0.02,
    min_margin: float = 0.003,
    priors: dict[str, float] | None = None,
) -> tuple[str, float]:
    """Return best (category, score) or ('other', score) when ambiguous."""
    scores = {category: sum(float(a) * float(b) for a, b in zip(image_vec, pvec))
              for category, pvec in prompt_vectors.items()}
    return _classify_prompt_scores(scores, priors, min_score, min_margin)


def _classify_prompt_scores(scores, priors, min_score=0.02, min_margin=0.003):
    scored = [(float(score) + (priors or {}).get(category, 0), category)
              for category, score in scores.items()]
    if not scored:
        return "other", 0.0
    scored.sort(key=lambda item: (-item[0], item[1]))
    best_score, best_cat = scored[0]
    second_score = scored[1][0] if len(scored) > 1 else -1.0
    if best_score < min_score or (best_score - second_score) < min_margin:
        return "other", max(0.0, best_score)
    return best_cat, max(0.0, best_score)


def _zero_shot_triage(arguments: argparse.Namespace) -> None:
    """Fast zero-shot major-category pre-triage using stored SigLIP 2 vectors + metadata priors."""
    database = Path(arguments.database).expanduser().resolve()
    connection, _ = catalog.connect_database(database)
    force_retriage = bool(getattr(arguments, "force", False))
    with closing(connection):
        source_id = catalog.get_source_id(connection, arguments.source_identity)
        where_status = (
            "(a.classification_status = 'pending' OR a.model = 'siglip2-zero-shot')"
            if force_retriage
            else "a.classification_status = 'pending'"
        )
        selection = getattr(arguments, "ingest_selection", None)
        if selection is not None:
            catalog.load_ingest_selection(connection, selection)
            where_status += " AND a.sha256 IN (SELECT sha256 FROM temp.ingest_selection)"
        rows = connection.execute(
            f"""
            SELECT a.sha256, e.vector_f16, e.dim,
                   MAX(COALESCE(m.source_app, '')) AS source_app,
                   MAX(COALESCE(m.camera_model, '')) AS camera_model
            FROM assets a
            JOIN asset_embeddings e
              ON e.source_id = a.source_id AND e.sha256 = a.sha256 AND e.model_id = ?
            LEFT JOIN asset_metadata m
              ON m.source_id = a.source_id AND m.sha256 = a.sha256
            WHERE a.source_id = ? AND a.state = 'active'
              AND {where_status}
            GROUP BY a.sha256
            ORDER BY a.sha256
            LIMIT ?
            """,
            (arguments.model_id, source_id, catalog.sqlite_limit(getattr(arguments, "limit", 0))),
        ).fetchall()
        if not rows:
            timing_events.progress(0, total=0, written=0, skipped=0, failed=0)
            _emit({"status": "complete", "triaged": 0, "counts": {}})
            return
        import hashlib
        import numpy as np

        prompt_key = hashlib.sha256(json.dumps(ZERO_SHOT_CATEGORY_PROMPTS, sort_keys=True).encode()).hexdigest()
        connection.execute("""CREATE TABLE IF NOT EXISTS zero_shot_prompt_cache (
            model_id TEXT, prompt_key TEXT, vectors_json TEXT NOT NULL,
            PRIMARY KEY (model_id, prompt_key)
        )""")
        cached = connection.execute(
            "SELECT vectors_json FROM zero_shot_prompt_cache WHERE model_id=? AND prompt_key=?",
            (arguments.model_id, prompt_key),
        ).fetchone()
        if cached:
            prompt_vectors = json.loads(cached[0])
        else:
            with timing_events.StageTimer(analysis_kind="zero-shot-triage", task="zero-shot-triage", stage="load"):
                encoder = Siglip2Encoder(arguments.model_id)
            prompt_vectors = {}
            for category, prompts in ZERO_SHOT_CATEGORY_PROMPTS.items():
                vectors = [encoder.encode_text(text) for text in prompts]
                prompt_vectors[category] = normalize_vector(np.asarray(vectors).mean(axis=0).tolist())
            with connection:
                connection.execute("INSERT OR REPLACE INTO zero_shot_prompt_cache VALUES (?, ?, ?)",
                                   (arguments.model_id, prompt_key, json.dumps(prompt_vectors)))
        categories = list(prompt_vectors)
        matrix = np.asarray(list(prompt_vectors.values()), dtype=np.float64)

        now = catalog.utc_now()
        counts: dict[str, int] = {}
        updates = []
        for start in range(0, len(rows), 512):
            batch = rows[start:start + 512]
            embeddings = np.zeros((len(batch), matrix.shape[1]), dtype=np.float64)
            for i, (_, blob, dim, _, _) in enumerate(batch):
                vector = unpack_vector_f16(blob, dim)[:matrix.shape[1]]
                embeddings[i, :len(vector)] = vector
            for (sha256, _, _, source_app, camera_model), scores in zip(batch, embeddings @ matrix.T, strict=True):
                priors: dict[str, float] = {}
                if source_app == "相机" or (camera_model and source_app != "截屏"):
                    priors["photo"] = 0.025
                elif source_app == "Pixiv":
                    priors["artwork"] = 0.025
                elif source_app == "截屏":
                    priors["screenshot"] = 0.012
                    priors["game"] = 0.012
                    priors["document"] = 0.008
                    priors["photo"] = -0.025
                category, score = _classify_prompt_scores(dict(zip(categories, scores, strict=True)), priors)
                counts[category] = counts.get(category, 0) + 1
                updates.append((
                    category, catalog.CLASSIFICATION_SCHEMA_VERSION,
                    catalog.HEIF_PREPROCESSING_VERSION, round(score, 4), now, source_id, sha256,
                ))

        with connection:
            written = connection.executemany(
                f"""
                UPDATE assets
                SET classification_status = 'classified',
                    content_type = ?,
                    classification_schema_version = ?,
                    preprocessing_version = ?,
                    sensitivity = COALESCE(NULLIF(sensitivity, ''), 'normal'),
                    summary = COALESCE(NULLIF(summary, ''), 'SigLIP 2 零样本预分类'),
                    model = 'siglip2-zero-shot',
                    content_confidence = ?,
                    review_required = 1,
                    classified_at = ?
                WHERE id IN (SELECT id FROM assets WHERE source_id = ? AND sha256 = ?
                             AND {where_status.replace('a.', '')})
                """,
                updates,
            ).rowcount
        timing_events.progress(len(updates), total=len(updates), written=written, skipped=0, failed=0)
        _emit({"status": "complete", "triaged": len(updates), "counts": counts})

def _emit(payload: dict) -> None:
    print(json.dumps(payload, ensure_ascii=False), flush=True)


def _text_worker(model_id: str) -> None:
    """Keep one model loaded for the review server's line-delimited JSON requests."""
    encoder = None
    for line in sys.stdin:
        try:
            if encoder is None:
                encoder = Siglip2Encoder(model_id)
            query = json.loads(line)
            _emit({"ready": True} if query is None else {"vector": encoder.encode_text(query)})
        except Exception as error:
            _emit({"error": str(error) or type(error).__name__})


def main() -> int:
    if len(sys.argv) == 3 and sys.argv[1] == "_text-worker":
        _text_worker(sys.argv[2])
        return 0
    parser = argparse.ArgumentParser(description=__doc__)
    subcommands = parser.add_subparsers(dest="command", required=True)
    index = subcommands.add_parser("index")
    query = subcommands.add_parser("query")
    triage = subcommands.add_parser("zero-shot-triage")
    for command in (index, query, triage):
        command.add_argument("--database", required=True)
        command.add_argument("--source-identity", required=True)
        command.add_argument("--model-id", default=DEFAULT_MODEL_ID)
    triage.add_argument("--force", action="store_true")
    triage.add_argument("--limit", type=int, default=0)
    triage.add_argument("--ingest-selection", type=Path, help=argparse.SUPPRESS)
    index.add_argument("--source-root", required=True)
    index.add_argument("--limit", type=int, default=0)
    index.add_argument("--batch-size", type=int, default=32)
    index.add_argument("--workers", type=int, default=4)
    index.add_argument("--pace-ms", type=int, default=0)
    index.add_argument("--preview-root", default="")
    index.add_argument("--ingest-selection", type=Path, help=argparse.SUPPRESS)
    query.add_argument("--text", required=True)
    query.add_argument("--limit", type=int, default=60)
    arguments = parser.parse_args()
    if arguments.command == "index":
        if arguments.limit < 0 or arguments.batch_size < 1:
            index.error("limit must be nonnegative and batch size must be positive")
        _index(arguments)
    elif arguments.command == "zero-shot-triage":
        if arguments.limit < 0:
            triage.error("limit must be nonnegative")
        _zero_shot_triage(arguments)
    else:
        if arguments.limit < 1 or not arguments.text.strip():
            query.error("limit must be positive and text must be non-empty")
        _query(arguments)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
