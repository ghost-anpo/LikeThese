#!/usr/bin/env python3
"""Read-only failure diagnosis for the image-library catalog.

This module opens the catalog with SQLite ``mode=ro`` and never upgrades the
schema, renames files, writes tokens, or persists OCR/summary content.  It
separates *current* failures (the exact enabled model profile) from historical
failures of older profiles so one old error and one new success are not counted
twice.
"""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
from pathlib import Path
from typing import Any
from urllib.parse import quote


MISSING_FILE = "missing_file"
DECODE = "decode"
ENVIRONMENT = "environment_config"
INFERENCE = "inference"
UNKNOWN = "unknown"

CATEGORY_LABELS = {
    MISSING_FILE: "文件缺失",
    DECODE: "解码失败",
    ENVIRONMENT: "环境/配置",
    INFERENCE: "推理失败",
    UNKNOWN: "未知失败",
}

_MAX_SAMPLE = 20

_CATEGORY_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (MISSING_FILE, re.compile(
        r"filenotfound|no such file|does not exist|not found|not active in this catalog|"
        r"source_changed|resolve_content_file", re.I)),
    (DECODE, re.compile(
        r"imagedecode|decode|unidentifiedimage|cannot identify image|truncated|"
        r"heif|heic|libheif|corrupt", re.I)),
    (ENVIRONMENT, re.compile(
        r"cuda|cublas|out of memory|outofmemory|onnxruntime|ort_|provider|"
        r"modulenotfound|importerror|no module|not installed|revision|checkpoint|"
        r"permission|lock|disk|ENOSPC", re.I)),
    (INFERENCE, re.compile(
        r"inference|runtimeerror|valueerror|assertion|nan|inf|shape|tensor|"
        r"tokenizer|generation|prediction", re.I)),
)


def categorize_error(error: str | None, status: str | None = None) -> str:
    text = str(error or "")
    if not text:
        return UNKNOWN
    for category, pattern in _CATEGORY_PATTERNS:
        if pattern.search(text):
            return category
    return UNKNOWN


def _error_code(error: str | None) -> str:
    """Return a short non-content code; never the full private error text."""
    text = str(error or "").strip()
    if not text:
        return ""
    first = re.split(r"[\s:]", text, maxsplit=1)[0]
    first = re.sub(r"[^A-Za-z0-9_.-]", "", first)
    return first[:60]


def connect_readonly(database: str) -> sqlite3.Connection:
    path = Path(database).expanduser()
    if not path.is_file():
        raise FileNotFoundError(f"catalog database not found: {path.name}")
    uri = "file:" + quote(str(path.resolve())) + "?mode=ro"
    connection = sqlite3.connect(uri, uri=True, timeout=15)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA query_only = ON")
    return connection


def _source_id(connection: sqlite3.Connection, identity: str) -> int | None:
    row = connection.execute(
        "SELECT id FROM sources WHERE identity = ?", (identity,)
    ).fetchone()
    return None if row is None else int(row["id"])


def _table_exists(connection: sqlite3.Connection, name: str) -> bool:
    row = connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)
    ).fetchone()
    return row is not None


def _has_column(connection: sqlite3.Connection, table: str, column: str) -> bool:
    if not _table_exists(connection, table):
        return False
    rows = connection.execute(f"PRAGMA table_info({table})").fetchall()
    return any(str(row["name"]) == column for row in rows)


def _enabled_profiles(connection: sqlite3.Connection) -> list[dict[str, Any]]:
    if not _table_exists(connection, "model_profiles"):
        return []
    columns = ["profile_key", "analysis_kind", "model_id", "model_revision"]
    if _has_column(connection, "model_profiles", "preprocessing_version"):
        columns.append("preprocessing_version")
    if _has_column(connection, "model_profiles", "result_schema_version"):
        columns.append("result_schema_version")
    rows = connection.execute(
        f"""SELECT {', '.join(columns)}
             FROM model_profiles WHERE enabled = 1
            ORDER BY analysis_kind, profile_key"""
    ).fetchall()
    profiles: list[dict[str, Any]] = []
    for row in rows:
        value = dict(row)
        value.setdefault("preprocessing_version", None)
        value.setdefault("result_schema_version", None)
        profiles.append(value)
    return profiles


def _content_clause(connection: sqlite3.Connection, alias: str = "a") -> str:
    """Restrict to the same active, base-classified content range the queue uses.

    Specialized queues only operate on content that is active and already
    classified by the general classifier.  Counting error rows for missing or
    not-yet-classified assets would report failures the queue never reaches.
    """
    parts = [f"{alias}.source_id = sa.source_id", f"{alias}.sha256 = sa.sha256"]
    if _has_column(connection, "assets", "state"):
        parts.append(f"{alias}.state = 'active'")
    if _has_column(connection, "assets", "classification_status"):
        parts.append(f"{alias}.classification_status = 'classified'")
    return " AND ".join(parts)


def _profile_exact_filters(
    connection: sqlite3.Connection, profile: dict[str, Any],
) -> tuple[list[str], list[Any]]:
    """Exact profile identity including preprocessing/result-schema versions.

    Matching only ``model_id``/``model_revision`` would let an old
    preprocessing failure be counted as a current failure even when the new
    version already succeeded for the same content.
    """
    conditions = ["sa.analysis_kind = ?", "sa.model_id = ?", "sa.model_revision = ?"]
    parameters: list[Any] = [
        profile["analysis_kind"], profile["model_id"], profile["model_revision"],
    ]
    if profile.get("preprocessing_version") is not None and _has_column(
        connection, "specialized_analysis", "preprocessing_version"
    ):
        conditions.append("sa.preprocessing_version = ?")
        parameters.append(profile["preprocessing_version"])
    if profile.get("result_schema_version") is not None and _has_column(
        connection, "specialized_analysis", "result_schema_version"
    ):
        conditions.append("sa.result_schema_version = ?")
        parameters.append(profile["result_schema_version"])
    return conditions, parameters


def _current_failures(
    connection: sqlite3.Connection, source_id: int, profiles: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    for profile in profiles:
        exact, exact_parameters = _profile_exact_filters(connection, profile)
        rows = connection.execute(
            f"""SELECT DISTINCT sa.sha256 AS sha256, sa.status AS status,
                       sa.error AS error, sa.provider AS provider
                  FROM specialized_analysis sa
                  JOIN assets a ON {_content_clause(connection)}
                 WHERE sa.source_id = ? AND {' AND '.join(exact)}""",
            [source_id, *exact_parameters],
        ).fetchall()
        failures = [row for row in rows if str(row["status"]) == "error"]
        successes = [row for row in rows if str(row["status"]) == "succeeded"]
        sample: list[dict[str, Any]] = []
        category_counts: dict[str, int] = {}
        for row in failures:
            category = categorize_error(row["error"])
            category_counts[category] = category_counts.get(category, 0) + 1
            if len(sample) < _MAX_SAMPLE:
                sample.append({
                    "sha256": str(row["sha256"]),
                    "shaPrefix": str(row["sha256"])[:12],
                    "category": category,
                    "errorCode": _error_code(row["error"]),
                })
        results.append({
            "profileKey": profile["profile_key"],
            "analysisKind": profile["analysis_kind"],
            "modelId": profile["model_id"],
            "modelRevision": profile["model_revision"],
            "preprocessingVersion": profile.get("preprocessing_version"),
            "resultSchemaVersion": profile.get("result_schema_version"),
            "failures": len(failures),
            "succeeded": len(successes),
            "categoryCounts": category_counts,
            "sample": sample,
        })
    return results


def _unprofiled_current_analyses(
    connection: sqlite3.Connection, source_id: int, enabled_kinds: set[str],
) -> list[dict[str, Any]]:
    """Include active specialized analyses that have no enabled model_profiles row.

    Mirrors ``_queue_counts_without_profile`` in ``review_server.py`` so modern
    scanners (PP-OCR, WD Tagger, Marqo NSFW, Aesthetic V2.5, InsightFace) are
    counted in failure diagnosis instead of showing 0 succeeded.
    """
    if not _table_exists(connection, "specialized_analysis"):
        return []
    kind_rows = connection.execute(
        """SELECT analysis_kind, MAX(model_id) AS model_id, MAX(model_revision) AS model_revision
             FROM specialized_analysis
            WHERE source_id = ?
            GROUP BY analysis_kind
            ORDER BY analysis_kind""",
        (source_id,),
    ).fetchall()
    candidate_kinds = [r for r in kind_rows if str(r["analysis_kind"]) not in enabled_kinds]
    if not candidate_kinds:
        return []

    asset_filter = "state = 'active' AND classification_status = 'classified'"
    if not _has_column(connection, "assets", "state"):
        asset_filter = "1=1"
    elif not _has_column(connection, "assets", "classification_status"):
        asset_filter = "state = 'active'"

    active_shas = {
        str(r[0])
        for r in connection.execute(
            f"SELECT DISTINCT sha256 FROM assets WHERE source_id = ? AND {asset_filter}",
            (source_id,),
        ).fetchall()
    }
    if not active_shas:
        return []

    results: list[dict[str, Any]] = []
    for kind_row in candidate_kinds:
        kind = str(kind_row["analysis_kind"])
        model_id = str(kind_row["model_id"] or "")
        model_revision = str(kind_row["model_revision"] or "")
        rows = connection.execute(
            """SELECT sha256, status, error
                 FROM specialized_analysis
                WHERE source_id = ? AND analysis_kind = ?""",
            (source_id, kind),
        ).fetchall()
        succeeded_shas: set[str] = set()
        error_by_sha: dict[str, str] = {}
        for r in rows:
            sha = str(r["sha256"])
            if sha not in active_shas:
                continue
            status = str(r["status"])
            if status == "succeeded":
                succeeded_shas.add(sha)
            elif status == "error" and sha not in error_by_sha:
                error_by_sha[sha] = str(r["error"] or "")
        active_errors = {
            sha: err for sha, err in error_by_sha.items() if sha not in succeeded_shas
        }
        sample: list[dict[str, Any]] = []
        category_counts: dict[str, int] = {}
        for sha, err in active_errors.items():
            category = categorize_error(err)
            category_counts[category] = category_counts.get(category, 0) + 1
            if len(sample) < _MAX_SAMPLE:
                sample.append({
                    "sha256": sha,
                    "shaPrefix": sha[:12],
                    "category": category,
                    "errorCode": _error_code(err),
                })
        results.append({
            "profileKey": f"{kind}:{model_id}@{model_revision}" if model_id else kind,
            "analysisKind": kind,
            "modelId": model_id,
            "modelRevision": model_revision,
            "preprocessingVersion": None,
            "resultSchemaVersion": None,
            "failures": len(active_errors),
            "succeeded": len(succeeded_shas),
            "categoryCounts": category_counts,
            "sample": sample,
        })
    return results


def _general_classification_failures(
    connection: sqlite3.Connection, source_id: int,
) -> list[dict[str, Any]]:
    """Base classifier errors live on ``assets`` rather than ``model_profiles``.

    The queue overview counts these as ``classification.error``; the panel must
    use the same source of truth instead of inventing a second definition.
    """
    if not _has_column(connection, "assets", "classification_status"):
        return []
    rows = connection.execute(
        """SELECT sha256, classification_error, model, model_version
             FROM assets
            WHERE source_id = ? AND state = 'active'
              AND classification_status = 'error'
            ORDER BY id""",
        (source_id,),
    ).fetchall()
    if not rows:
        return []
    sample: list[dict[str, Any]] = []
    category_counts: dict[str, int] = {}
    for row in rows:
        category = categorize_error(row["classification_error"])
        category_counts[category] = category_counts.get(category, 0) + 1
        if len(sample) < _MAX_SAMPLE:
            sample.append({
                "sha256": str(row["sha256"]),
                "shaPrefix": str(row["sha256"])[:12],
                "category": category,
                "errorCode": _error_code(row["classification_error"]),
            })
    first = rows[0]
    return [{
        "profileKey": "general_vision_classifier",
        "analysisKind": "general_vision_classifier",
        "modelId": str(first["model"] or ""),
        "modelRevision": str(first["model_version"] or ""),
        "preprocessingVersion": None,
        "resultSchemaVersion": None,
        "failures": len(rows),
        "succeeded": 0,
        "categoryCounts": category_counts,
        "sample": sample,
    }]


def _historical_failures(
    connection: sqlite3.Connection, source_id: int, enabled_keys: set[str],
) -> list[dict[str, Any]]:
    if not _table_exists(connection, "analysis_run_history"):
        return []
    rows = connection.execute(
        """SELECT profile_key, error
             FROM analysis_run_history
            WHERE source_id = ? AND status = 'error'
            ORDER BY id DESC""",
        (source_id,),
    ).fetchall()
    grouped: dict[str, dict[str, Any]] = {}
    for row in rows:
        key = str(row["profile_key"])
        if key in enabled_keys:
            continue
        entry = grouped.setdefault(key, {
            "profileKey": key, "failures": 0, "categories": {}, "sample": [],
        })
        entry["failures"] += 1
        category = categorize_error(row["error"])
        entry["categories"][category] = entry["categories"].get(category, 0) + 1
        if len(entry["sample"]) < 5:
            entry["sample"].append({"category": category, "errorCode": _error_code(row["error"])})
    return list(grouped.values())


def _asset_states(
    connection: sqlite3.Connection, source_id: int, shas: set[str],
) -> dict[str, str]:
    if not shas:
        return {}
    states: dict[str, str] = {}
    chunk = list(shas)
    for start in range(0, len(chunk), 400):
        batch = chunk[start:start + 400]
        placeholders = ",".join("?" for _ in batch)
        rows = connection.execute(
            f"SELECT sha256, state FROM assets WHERE source_id = ? AND sha256 IN ({placeholders})",
            [source_id, *batch],
        ).fetchall()
        for row in rows:
            states[str(row["sha256"])] = str(row["state"])
    return states


def _totals(entries: list[dict[str, Any]], field: str) -> int:
    return sum(int(entry.get(field, 0)) for entry in entries)


def _category_totals(current: list[dict[str, Any]], historical: list[dict[str, Any]]) -> dict[str, int]:
    totals: dict[str, int] = {}
    for entry in current:
        counts = entry.get("categoryCounts")
        if isinstance(counts, dict):
            for category, count in counts.items():
                totals[category] = totals.get(category, 0) + int(count)
            continue
        for sample in entry.get("sample", []):
            category = str(sample.get("category", UNKNOWN))
            totals[category] = totals.get(category, 0) + 1
    for entry in historical:
        for category, count in (entry.get("categories") or {}).items():
            totals[category] = totals.get(category, 0) + int(count)
    return totals


def _recommendations(categories: dict[str, int]) -> list[str]:
    tips: list[str] = []
    if categories.get(MISSING_FILE):
        tips.append("缺失文件：先运行增量扫描确认文件是否被移动或删除；对确实缺失的内容不要盲目重跑。")
    if categories.get(DECODE):
        tips.append("解码失败：核对文件是否损坏或 HEIC/HEIF 转码兼容；损坏容器重跑通常无效，需原始文件。")
    if categories.get(ENVIRONMENT):
        tips.append("环境/配置：核对模型 revision、路径、显存预算与依赖；确认后再用已有任务入口限定范围重试。")
    if categories.get(INFERENCE):
        tips.append("推理失败：保留错误码，检查输入尺寸与显存；可用单图入口小范围验证后再批量重跑。")
    if categories.get(UNKNOWN):
        tips.append("未知失败：先查看对应错误码与当时日志，再决定是否重试。")
    if not tips:
        tips.append("当前没有需要处理的失败记录。")
    return tips


def diagnose(
    database: str, source_identity: str, *, check_files: bool = False, connect=None,
) -> dict[str, Any]:
    connection = connect() if connect else connect_readonly(database)
    try:
        source_id = _source_id(connection, source_identity)
        if source_id is None:
            return {
                "sourceIdentity": source_identity,
                "found": False,
                "readOnly": True,
                "categoryLabels": dict(CATEGORY_LABELS),
                "current": {"profiles": [], "failures": 0, "succeeded": 0},
                "historical": {"profiles": [], "failures": 0},
                "categories": {},
                "recommendations": ["数据库中没有该图片源；先运行增量扫描。"],
                "readOnly": True,
            }
        profiles = _enabled_profiles(connection)
        current = _current_failures(connection, source_id, profiles)
        enabled_kinds = {str(profile["analysis_kind"]) for profile in profiles}
        current.extend(_unprofiled_current_analyses(connection, source_id, enabled_kinds))
        current.extend(_general_classification_failures(connection, source_id))
        enabled_keys = {str(profile["profile_key"]) for profile in profiles}
        historical = _historical_failures(connection, source_id, enabled_keys)
        result: dict[str, Any] = {
            "sourceIdentity": source_identity,
            "found": True,
            "readOnly": True,
            "categoryLabels": dict(CATEGORY_LABELS),
            "current": {
                "profiles": current,
                "failures": _totals(current, "failures"),
                "succeeded": _totals(current, "succeeded"),
            },
            "historical": {
                "profiles": historical,
                "failures": _totals(historical, "failures"),
            },
        }
        result["categories"] = _category_totals(current, historical)
        if check_files:
            shas: set[str] = set()
            for entry in current:
                for sample in entry.get("sample", []):
                    shas.add(str(sample.get("sha256") or sample.get("shaPrefix", "")))
            states = _asset_states(connection, source_id, {s for s in shas if s})
            result["fileStates"] = {
                "checked": len(states),
                "missing": sum(1 for value in states.values() if value == "missing"),
            }
        result["recommendations"] = _recommendations(result["categories"])
        result["notes"] = [
            "当前失败只统计已启用模型的当前物化行；历史失败不并入当前计数。",
            "历史旧版 dtype/CuBLAS 错误不代表现用模型需要更新。",
            "缺失数据或损坏容器重跑未必解决。",
        ]
        return result
    finally:
        connection.close()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Read-only catalog failure diagnosis")
    parser.add_argument("--database", default="~/.local/share/image-library/catalog.sqlite3")
    parser.add_argument("--source-identity", required=True)
    parser.add_argument("--check-files", action="store_true", help="只读核对资产 state，不改动文件")
    parser.add_argument("--json", action="store_true", help="输出 JSON（默认也是 JSON）")
    return parser


def main() -> int:
    arguments = build_parser().parse_args()
    report = diagnose(
        arguments.database, arguments.source_identity, check_files=arguments.check_files,
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
