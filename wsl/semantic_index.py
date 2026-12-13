#!/usr/bin/env python3
"""Cosine search and zero-shot triage over stored CLIPstral vectors."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import sqlite3
import struct
import threading
from collections import defaultdict
from collections.abc import Iterable, Sequence, Set
from contextlib import closing
from pathlib import Path
from typing import TYPE_CHECKING, TypeVar

if TYPE_CHECKING:
    import numpy as np

import catalog
import catalog_schema
import timing_events
from multimodel_insights import space_filter_sql

CLIPSTRAL_MODEL_ID = "mistralai/Mistral-Multimodal-Embed-1B"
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


def cover_matches(connection, source_id, model_id, queries, allowed):
    """Rank the visible images once for a batch of smart album covers."""
    if not queries or not allowed:
        return {}
    import numpy as np

    matrices = _cached_embeddings(connection, source_id, model_id)
    best = {}
    for dim, (matrix, shas, indices) in matrices.items():
        group = [(cid, vector, floor, excluded) for cid, vector, floor, excluded in queries if len(vector) == dim]
        if not group:
            continue
        visible = np.array([sha in allowed for sha in shas])
        for start in range(0, len(group), 32):
            batch = group[start:start + 32]
            vectors = np.asarray([normalize_vector(v) for _, v, _, _ in batch], dtype=np.float32)
            scores = matrix @ vectors.T
            scores[~visible] = -np.inf
            scores[~np.isfinite(scores)] = -np.inf
            for col, (cid, _, floor, excluded) in enumerate(batch):
                for sha in excluded:
                    if sha in indices:
                        scores[indices[sha], col] = -np.inf
                index = int(scores[:, col].argmax())
                if float(scores[index, col]) >= floor:
                    best[cid] = shas[index]
    return best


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
    valid = np.isfinite(scores)
    np.clip(scores, -1, 1, out=scores)
    valid &= scores.astype(np.float64) >= min_score
    if allowed_shas is not None:
        visible = np.zeros(len(shas), dtype=bool)
        visible[[sha_to_idx[sha] for sha in allowed_shas if sha in sha_to_idx]] = True
        valid &= visible
    if exclude_sha in sha_to_idx:
        valid[sha_to_idx[exclude_sha]] = False
    k = min(limit, int(valid.sum()))
    if not k:
        return []
    # Mask before partitioning. Ties at the cutoff must retain catalog order.
    scores[~valid] = -np.inf
    cutoff = np.partition(scores, len(scores) - k)[-k]
    best = np.flatnonzero(scores > cutoff)
    ordered = best[np.argsort(-scores[best], kind="stable")]
    ties = np.flatnonzero(scores == cutoff)[:k - len(best)]
    return [(shas[i], float(scores[i])) for i in np.concatenate((ordered, ties))]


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
        "a screenshot of a phone screen with status bar, app UI, text and buttons",
        "手机截屏，顶部有状态栏，画面是应用界面、文字和按钮",
    ),
    "game": (
        "a video game screenshot with 3D RPG gameplay, an Elden Ring scene, or a game HUD",
        "一张电子游戏实机画面、游戏角色界面、主机或电脑游戏截图",
        "a screenshot of a mobile game or anime-style game with UI buttons and menus",
        "手机游戏或二次元游戏的截图，画面上有游戏按钮和菜单",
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


def prompt_key() -> str:
    return hashlib.sha256(json.dumps(ZERO_SHOT_CATEGORY_PROMPTS, sort_keys=True).encode()).hexdigest()


def ensure_prompt_cache(connection: sqlite3.Connection) -> None:
    connection.execute(catalog_schema.PROMPTS)


def cached_prompt_vectors(connection: sqlite3.Connection) -> str | None:
    cached = connection.execute(
        "SELECT vectors_json FROM zero_shot_prompt_cache WHERE model_id=? AND prompt_key=?",
        (CLIPSTRAL_MODEL_ID, prompt_key()),
    ).fetchone()
    return cached[0] if cached else None


def encode_prompts(encoder) -> dict[str, list[float]]:
    prompt_vectors = {}
    for category, prompts in ZERO_SHOT_CATEGORY_PROMPTS.items():
        vectors = [encoder.encode_text(text) for text in prompts]
        prompt_vectors[category] = normalize_vector([sum(column) / len(vectors) for column in zip(*vectors)])
    return prompt_vectors


def zero_shot_triage(
    database: str | Path, source_identity: str, *, limit: int = 0, force: bool = False, indexed_since: str = "",
) -> dict | None:
    """Major-category pre-triage from stored CLIPstral vectors + metadata priors; None without prompt vectors."""
    connection, _ = catalog.connect_database(Path(database).expanduser().resolve())
    with closing(connection):
        source_id = catalog.get_source_id(connection, source_identity)
        ensure_prompt_cache(connection)
        cached = cached_prompt_vectors(connection)
        if cached is None:
            return None
        prompt_vectors = json.loads(cached)
        where_status = (
            "(a.classification_status = 'pending' OR a.model IN ('siglip2-zero-shot', 'clipstral-zero-shot'))"
            if force
            else "a.classification_status = 'pending'"
        )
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
            WHERE a.source_id = ? AND a.state = 'active' AND a.media_kind = 'image'
              AND e.indexed_at >= ?
              AND {where_status}
            GROUP BY a.sha256
            ORDER BY a.sha256
            LIMIT ?
            """,
            (CLIPSTRAL_MODEL_ID, source_id, indexed_since, catalog.sqlite_limit(limit)),
        ).fetchall()
        if not rows:
            return {"triaged": 0, "written": 0, "counts": {}}
        import numpy as np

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
            connection.executemany(
                f"""
                UPDATE assets
                SET classification_status = 'classified',
                    content_type = ?,
                    classification_schema_version = ?,
                    preprocessing_version = ?,
                    sensitivity = COALESCE(NULLIF(sensitivity, ''), 'normal'),
                    summary = COALESCE(NULLIF(summary, ''), '零样本预分类'),
                    model = 'clipstral-zero-shot',
                    content_confidence = ?,
                    review_required = 1,
                    classified_at = ?
                WHERE id IN (SELECT id FROM assets WHERE source_id = ? AND sha256 = ?
                             AND {where_status.replace('a.', '')})
                """,
                updates,
            )
        return {"triaged": len(updates), "written": len(updates), "counts": counts}


def _zero_shot_triage(arguments: argparse.Namespace) -> None:
    result = zero_shot_triage(
        arguments.database, arguments.source_identity, limit=arguments.limit, force=arguments.force,
    )
    if result is None:
        print("先运行「让图片和视频可以按内容搜索 · CLIPstral」", flush=True)
        return
    written = result.pop("written")
    triaged = result["triaged"]
    timing_events.progress(triaged, total=triaged, written=written, skipped=0, failed=0)
    _emit({"status": "complete", **result})


def _emit(payload: dict) -> None:
    print(json.dumps(payload, ensure_ascii=False), flush=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    subcommands = parser.add_subparsers(dest="command", required=True)
    triage = subcommands.add_parser("zero-shot-triage")
    triage.add_argument("--database", required=True)
    triage.add_argument("--source-identity", required=True)
    triage.add_argument("--force", action="store_true")
    triage.add_argument("--limit", type=int, default=0)
    arguments = parser.parse_args()
    if arguments.limit < 0:
        triage.error("limit must be nonnegative")
    _zero_shot_triage(arguments)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
