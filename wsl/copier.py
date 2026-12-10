#!/usr/bin/env python3
"""Explicit, verified copies of classified content to an external location.

Output always copies: source files stay read-only and classification state is
never changed. A read-only plan is generated first (counts, bytes, conflicts),
then the user explicitly executes it. Every copy is verified against its
SHA-256, relative structure is preserved, different content is never
overwritten, and failures leave both the source and an auditable manifest.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import sqlite3
import stat
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

try:
    import catalog
    import multimodel_insights
except ImportError:  # pragma: no cover
    from . import catalog, multimodel_insights


PLAN_SCHEMA_VERSION = 1
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
MAX_MANUAL_SELECTION = 200
OUTPUT_ACTIONS = ("copy", "skip_identical", "conflict", "missing", "unsafe")


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def compact_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def normalize_target_root(value: Any) -> str:
    raw = str(value or "").strip()
    if os.name != "nt":
        match = re.fullmatch(r"([A-Za-z]):[\\/](.*)", raw)
        if match:
            return f"/mnt/{match.group(1).lower()}/" + match.group(2).replace("\\", "/")
    return raw


def display_path(linux_path: str) -> str:
    match = re.fullmatch(r"/mnt/([a-zA-Z])/(.*)", linux_path)
    if match:
        return f"{match.group(1).upper()}:\\" + match.group(2).replace("/", "\\")
    return linux_path


def normalize_relative_path(value: Any) -> str:
    normalized = str(value or "").replace("\\", "/").strip("/")
    if normalized and any(part in {"", ".", ".."} for part in normalized.split("/")):
        raise ValueError("相对路径不安全")
    if "\x00" in normalized:
        raise ValueError("相对路径不安全")
    return normalized


def normalize_scope(value: Any) -> str:
    scope = str(value or "all").strip().lower() or "all"
    if scope not in {"active", "archived", "all"}:
        raise ValueError("未知输出内容范围")
    return scope


def normalize_classification(value: Any, default: str = "categorized") -> str:
    classification = str(value or "").strip().lower() or default
    if classification not in catalog.CLASSIFICATION_SCOPES:
        raise ValueError("未知输出分类范围")
    return classification


def _is_reparse_point(path: Path) -> bool:
    try:
        info = os.lstat(path)
    except OSError:
        return False
    if stat.S_ISLNK(info.st_mode):
        return True
    attributes = getattr(info, "st_file_attributes", 0)
    reparse = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
    return bool(reparse) and bool(attributes & reparse)


def _plain_descendant(base: Path, *components: str) -> Path:
    """Join checked components below a root, rejecting symlinks/reparse points."""
    if _is_reparse_point(base):
        raise ValueError("输出位置的根目录不能是符号链接或重解析点")
    current = base
    for component in components:
        normalized = str(component).replace("\\", "/").strip("/")
        if not normalized:
            raise ValueError("路径组件为空")
        for part in normalized.split("/"):
            if part in {"", ".", ".."}:
                raise ValueError("相对路径不安全")
            current = current / part
            if _is_reparse_point(current):
                raise ValueError("路径包含符号链接或重解析点")
    resolved = current.resolve()
    if resolved != base and not resolved.is_relative_to(base):
        raise ValueError("路径越过根目录")
    return current


def source_record(connection: sqlite3.Connection, identity: str) -> sqlite3.Row:
    row = connection.execute(
        "SELECT id, identity, linux_root FROM sources WHERE identity = ?", (identity,)
    ).fetchone()
    if row is None:
        raise ValueError("catalog source does not exist; run catalog-scan first")
    return row


def archive_roots(connection: sqlite3.Connection) -> list[Path]:
    return [
        Path(str(row[0])).resolve()
        for row in connection.execute("SELECT DISTINCT archive_root FROM main.archive_batches")
    ]


def _reject_reparse_chain(path: Path) -> None:
    anchor = Path(path.anchor)
    if _is_reparse_point(anchor):
        raise ValueError("输出位置不能是符号链接或重解析点")
    for part in path.relative_to(anchor).parts:
        anchor = anchor / part
        if _is_reparse_point(anchor):
            raise ValueError("输出位置不能包含符号链接或重解析点")


def validate_target_root(target_root: str, source_root: Path) -> Path:
    """Reject traversal, symlinked components and overlap with the source or archives."""
    raw = normalize_target_root(target_root)
    if not raw:
        raise ValueError("请指定图片源之外的输出位置")
    candidate = Path(raw).expanduser()
    if not candidate.is_absolute():
        raise ValueError("输出位置必须是绝对路径")
    target = Path(os.path.abspath(str(candidate)))
    _reject_reparse_chain(target)
    if target == Path(target.anchor):
        raise ValueError("输出位置无效")
    source = source_root.resolve()
    if target == source or target.is_relative_to(source):
        raise ValueError("输出位置不能位于图片源内部")
    if source.is_relative_to(target):
        raise ValueError("输出位置不能包含图片源目录")
    return target


def validate_against_archives(target: Path, connection: sqlite3.Connection) -> None:
    for archive in archive_roots(connection):
        if target == archive or target.is_relative_to(archive) or archive.is_relative_to(target):
            raise ValueError("输出位置不能与已有归档目录重叠")


def _projection_selection(
    connection: sqlite3.Connection, source_id: int, scope: str,
    category: str, sha256s: list[str] | None, classification: str,
    nsfw_level: str = "", exclude_gray_false_positives: bool = False,
    include_wd_missed_nsfw: bool = False, prefer_vlm_arbiter: bool = False, *, match_selection: bool = False,
) -> list[sqlite3.Row]:
    conditions = [
        catalog.organization_scope_condition(scope),
        catalog.classification_scope_condition(classification, "q"),
    ]
    parameters: list[Any] = [source_id, source_id]
    if category:
        if category not in catalog.MAIN_CATEGORIES:
            raise ValueError("未知大类")
        conditions.append("q.category = ?")
        parameters.append(category)
    nsfw_sql = multimodel_insights.output_nsfw_condition(
        nsfw_level, "q",
        exclude_gray_false_positives=exclude_gray_false_positives,
        include_wd_missed_nsfw=include_wd_missed_nsfw,
        prefer_vlm_arbiter=prefer_vlm_arbiter,
    )
    if nsfw_level in ("sfw", "nsfw", "safe"):
        normal_matches = int(nsfw_level != "nsfw")
        conditions.append(f"""CASE
            WHEN q.manual_privacy = 'normal' THEN {normal_matches}
            WHEN q.manual_privacy IN ('private_self', 'nsfw') THEN {1 - normal_matches}
            ELSE ({nsfw_sql})
        END""")
    elif nsfw_sql:
        if nsfw_level == "low":
            conditions.append("q.manual_privacy IS NULL")
        elif nsfw_level != "unscored":
            conditions.append("COALESCE(q.manual_privacy, '') <> 'normal'")
        conditions.append(nsfw_sql)
    if sha256s is not None:
        selected = list(dict.fromkeys(str(value) for value in sha256s))
        if not selected:
            return []
        if not match_selection and len(selected) > MAX_MANUAL_SELECTION:
            raise ValueError(f"手选输出每次最多 {MAX_MANUAL_SELECTION} 项")
        if any(not SHA256_RE.fullmatch(value) for value in selected):
            raise ValueError("选择包含无效 SHA-256")
        conditions.append("q.sha256 IN (SELECT value FROM json_each(?))")
        parameters.append(json.dumps(selected))
    where_sql = " AND ".join(conditions)
    return connection.execute(
        f"""
        SELECT q.sha256, q.relative_path, q.is_archived, q.status, q.category,
            COALESCE(
                (SELECT a.size_bytes FROM assets a
                 WHERE a.source_id = q.source_id AND a.sha256 = q.sha256 AND a.state = 'active'
                 ORDER BY a.relative_path LIMIT 1),
                (SELECT ai.size_bytes FROM archive_items ai
                 WHERE ai.source_id = q.source_id AND ai.sha256 = q.sha256 AND ai.state = 'archived'
                 ORDER BY ai.id DESC LIMIT 1)
            ) AS size_bytes
        FROM ({catalog.ORGANIZATION_PROJECTION_SQL}) q
        WHERE {where_sql}
        ORDER BY q.relative_path COLLATE NOCASE, q.sha256
        """,
        parameters,
    ).fetchall()


def _resolve_source(
    connection: sqlite3.Connection, source_id: int, source_root: Path,
    sha256: str, relative_path: str,
) -> Path:
    """Resolve an active or archived source file without touching the source."""
    relative = normalize_relative_path(relative_path)
    if relative:
        unresolved = source_root / relative
        try:
            candidate = unresolved.resolve(strict=True)
            if (
                not unresolved.is_symlink() and candidate != source_root
                and candidate.is_relative_to(source_root) and candidate.is_file()
            ):
                return candidate
        except OSError:
            pass
    archived = catalog.archived_source_path(connection, source_id, sha256, relative_path)
    if archived is not None:
        return archived
    raise FileNotFoundError(relative_path or sha256)


def _check_target_path(target_root: Path, relative_path: str) -> Path:
    relative = normalize_relative_path(relative_path)
    if not relative:
        raise ValueError("内容缺少可用的相对路径")
    return _plain_descendant(target_root, relative)


def plan_output(
    connection: sqlite3.Connection, identity: str, target_root: str,
    category: str = "", sha256s: list[str] | None = None, scope: str = "all",
    classification: str = "categorized", nsfw_level: str = "",
    exclude_gray_false_positives: bool = False, include_wd_missed_nsfw: bool = False,
    prefer_vlm_arbiter: bool = False, *, match_selection: bool = False,
) -> dict[str, Any]:
    """Build a read-only output plan; nothing is copied and nothing changes.

    A whole-album plan defaults to already-categorized content so uncategorized
    images never leak in through a category filter. A manual SHA selection is an
    explicit user choice and therefore keeps every requested item.
    """
    source = source_record(connection, identity)
    source_id = int(source["id"])
    source_root = Path(str(source["linux_root"])).resolve()
    scope = normalize_scope(scope)
    category = str(category or "").strip()
    classification = "all" if sha256s is not None else normalize_classification(classification)
    nsfw_level = "" if sha256s is not None else catalog.normalize_nsfw_level(nsfw_level)
    exclude_gray_false_positives = multimodel_insights.require_boolean(
        exclude_gray_false_positives, "排除灰区疑似误报",
    )
    include_wd_missed_nsfw = multimodel_insights.require_boolean(
        include_wd_missed_nsfw, "补入可能漏判的敏感插画",
    )
    prefer_vlm_arbiter = multimodel_insights.require_boolean(prefer_vlm_arbiter, "优先采用终审结论")
    if sha256s is not None:
        exclude_gray_false_positives = include_wd_missed_nsfw = prefer_vlm_arbiter = False
    target = validate_target_root(target_root, source_root)
    validate_against_archives(target, connection)
    rows = _projection_selection(
        connection, source_id, scope, category, sha256s, classification, nsfw_level,
        exclude_gray_false_positives, include_wd_missed_nsfw, prefer_vlm_arbiter,
        match_selection=match_selection,
    )
    items: list[dict[str, Any]] = []
    counts = {
        "copy": 0, "skip_identical": 0, "conflict": 0, "missing": 0, "unsafe": 0,
    }
    total_bytes = 0
    for row in rows:
        sha256 = str(row["sha256"])
        relative_path = str(row["relative_path"] or "")
        size_bytes = int(row["size_bytes"] or 0)
        action = "copy"
        note = ""
        try:
            destination = _check_target_path(target, relative_path)
        except ValueError as error:
            action = "unsafe"
            note = str(error)
            destination = None
        if action == "copy":
            try:
                _resolve_source(connection, source_id, source_root, sha256, relative_path)
            except (FileNotFoundError, ValueError):
                action = "missing"
                note = "源文件不存在或不可读取"
        if action == "copy" and destination is not None:
            if destination.exists():
                if destination.is_file() and not destination.is_symlink():
                    if file_sha256(destination) == sha256:
                        action = "skip_identical"
                        note = "目标已存在相同内容"
                    else:
                        action = "conflict"
                        note = "目标同名但内容不同，拒绝覆盖"
                else:
                    action = "conflict"
                    note = "目标路径已被占用"
        counts[action] += 1
        if action == "copy":
            total_bytes += size_bytes
        items.append({
            "sha256": sha256,
            "relativePath": relative_path,
            "sizeBytes": size_bytes,
            "isArchived": bool(row["is_archived"]),
            "category": str(row["category"]),
            "action": action,
            "note": note,
            "destination": str(destination) if destination is not None else "",
        })
    plan = {
        "schemaVersion": PLAN_SCHEMA_VERSION,
        "createdAt": utc_now(),
        "sourceIdentity": identity,
        "target": str(target),
        "targetDisplay": display_path(str(target)),
        "scope": scope,
        "category": category,
        "classification": classification,
        "nsfwLevel": nsfw_level,
        "excludeGrayFalsePositives": exclude_gray_false_positives,
        "includeWdMissedNsfw": include_wd_missed_nsfw,
        "preferVlmArbiter": prefer_vlm_arbiter,
        "selection": "manual" if sha256s is not None else "album",
        "total": len(items),
        "bytes": total_bytes,
        "counts": counts,
        "readyCount": counts["copy"],
        "conflictCount": counts["conflict"] + counts["missing"] + counts["unsafe"],
        "items": items,
    }
    plan["planId"] = hashlib.sha256(compact_json({
        "sourceIdentity": identity, "target": str(target), "scope": scope,
        "category": category, "classification": classification, "nsfwLevel": nsfw_level,
        "excludeGrayFalsePositives": exclude_gray_false_positives,
        "includeWdMissedNsfw": include_wd_missed_nsfw,
        "preferVlmArbiter": prefer_vlm_arbiter,
        "selection": plan["selection"], "items": [
            {"sha256": item["sha256"], "relativePath": item["relativePath"], "action": item["action"]}
            for item in items
        ],
    }).encode("utf-8")).hexdigest()
    return plan


def _publish_verified(source_file: Path, destination: Path, sha256: str) -> str:
    """Publish a verified copy without ever overwriting different content.

    The copy is staged next to the destination, hash-checked, then linked into
    place atomically. ``os.link`` refuses to replace an existing name, so a file
    that appears concurrently can never be clobbered; identical content is
    reconciled and reused instead.
    """
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{destination.name}.", suffix=".partial", dir=destination.parent,
    )
    os.close(descriptor)
    temporary = Path(temporary_name)
    try:
        shutil.copyfile(source_file, temporary)
        if file_sha256(temporary) != sha256:
            raise ValueError("复制校验失败")
        try:
            os.link(temporary, destination)
        except FileExistsError:
            if destination.is_file() and not _is_reparse_point(destination) and file_sha256(destination) == sha256:
                return "skipped"
            raise ValueError("目标同名但内容不同，拒绝覆盖") from None
        except OSError:
            # Hard links are unavailable on this filesystem: reserve the name atomically.
            try:
                handle = os.open(destination, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o666)
            except FileExistsError:
                if destination.is_file() and not _is_reparse_point(destination) and file_sha256(destination) == sha256:
                    return "skipped"
                raise ValueError("目标同名但内容不同，拒绝覆盖") from None
            try:
                with os.fdopen(handle, "wb") as output, temporary.open("rb") as source_stream:
                    shutil.copyfileobj(source_stream, output)
                if file_sha256(destination) != sha256:
                    raise ValueError("写入后校验失败")
            except Exception:
                destination.unlink(missing_ok=True)
                raise
        if file_sha256(destination) != sha256:
            raise ValueError("写入后校验失败")
        return "copied"
    finally:
        temporary.unlink(missing_ok=True)


def execute_output(plan: dict[str, Any], connection: sqlite3.Connection) -> dict[str, Any]:
    """Execute a plan: copy and verify, never overwrite different content."""
    if not isinstance(plan, dict) or int(plan.get("schemaVersion", 0)) != PLAN_SCHEMA_VERSION:
        raise ValueError("输出计划格式无效")
    identity = str(plan.get("sourceIdentity", ""))
    source = source_record(connection, identity)
    source_id = int(source["id"])
    source_root = Path(str(source["linux_root"])).resolve()
    target = validate_target_root(str(plan.get("target", "")), source_root)
    validate_against_archives(target, connection)
    results: list[dict[str, Any]] = []
    copied = skipped = blocked = failed = 0
    for item in plan.get("items", []):
        sha256 = str(item.get("sha256", ""))
        relative_path = str(item.get("relativePath", ""))
        action = str(item.get("action", "copy"))
        try:
            if action not in {"copy", "skip_identical"}:
                blocked += 1
                results.append({
                    "sha256": sha256, "relativePath": relative_path,
                    "status": "blocked", "error": str(item.get("note", "")),
                })
                continue
            source_file = _resolve_source(connection, source_id, source_root, sha256, relative_path)
            if file_sha256(source_file) != sha256:
                raise ValueError("源文件内容已变化，拒绝输出")
            destination = _check_target_path(target, relative_path)
            destination.parent.mkdir(parents=True, exist_ok=True)
            if action == "skip_identical":
                if (
                    destination.is_file() and not _is_reparse_point(destination)
                    and file_sha256(destination) == sha256
                ):
                    skipped += 1
                    results.append({
                        "sha256": sha256, "relativePath": relative_path,
                        "status": "skipped", "error": "",
                    })
                else:
                    raise ValueError("计划声明已存在相同内容，但目标校验失败")
                continue
            outcome = _publish_verified(source_file, destination, sha256)
            if outcome == "skipped":
                skipped += 1
                results.append({
                    "sha256": sha256, "relativePath": relative_path,
                    "status": "skipped", "error": "",
                })
            else:
                copied += 1
                results.append({
                    "sha256": sha256, "relativePath": relative_path,
                    "status": "copied", "error": "",
                })
        except Exception as error:  # noqa: BLE001 - per-item failures must not stop the run
            failed += 1
            results.append({
                "sha256": sha256, "relativePath": relative_path,
                "status": "failed", "error": f"{type(error).__name__}:{str(error)[:400]}",
            })
    summary = {
        "schemaVersion": PLAN_SCHEMA_VERSION,
        "planId": str(plan.get("planId", "")),
        "sourceIdentity": identity,
        "target": str(target),
        "targetDisplay": display_path(str(target)),
        "scope": plan.get("scope", "all"),
        "category": plan.get("category", ""),
        "classification": plan.get("classification", "categorized"),
        "nsfwLevel": plan.get("nsfwLevel", ""),
        "excludeGrayFalsePositives": plan.get("excludeGrayFalsePositives", False),
        "includeWdMissedNsfw": plan.get("includeWdMissedNsfw", False),
        "preferVlmArbiter": plan.get("preferVlmArbiter", False),
        "total": len(results),
        "copied": copied,
        "skipped": skipped,
        "blocked": blocked,
        "failed": failed,
        "executedAt": utc_now(),
    }
    return {"summary": summary, "results": results}


def _unique_manifest_path(target_root: Path) -> Path:
    """Reserve a collision-free manifest name even for same-second runs."""
    timestamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    for index in range(10000):
        suffix = "" if index == 0 else f"-{index}"
        candidate = target_root / f"image-library-output-{timestamp}{suffix}.json"
        try:
            handle = os.open(candidate, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o666)
        except FileExistsError:
            continue
        os.close(handle)
        return candidate
    raise ValueError("无法创建唯一的输出清单文件")


def write_manifest(plan: dict[str, Any], execution: dict[str, Any], target_root: Path) -> Path:
    """Persist an auditable manifest next to the copied content."""
    target_root.mkdir(parents=True, exist_ok=True)
    manifest_path = _unique_manifest_path(target_root)
    payload = {
        "schemaVersion": PLAN_SCHEMA_VERSION,
        "plan": {key: value for key, value in plan.items() if key != "items"},
        "execution": execution["summary"],
        "items": execution["results"],
    }
    temporary = manifest_path.with_name(manifest_path.name + ".tmp")
    try:
        temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(temporary, manifest_path)
    finally:
        temporary.unlink(missing_ok=True)
    return manifest_path


def command_plan(arguments: argparse.Namespace) -> int:
    connection, _ = catalog.connect_database(arguments.database)
    try:
        plan = plan_output(
            connection, arguments.source_identity, arguments.target,
            arguments.category or "", arguments.sha or None, arguments.scope,
            arguments.classification, arguments.nsfw_level,
            arguments.exclude_gray_false_positives, arguments.include_wd_missed_nsfw, arguments.prefer_vlm_arbiter,
        )
        if arguments.output:
            output = Path(arguments.output).expanduser()
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")
        print(compact_json({key: value for key, value in plan.items() if key != "items"}))
        return 0
    finally:
        connection.close()


def command_execute(arguments: argparse.Namespace) -> int:
    plan_path = Path(arguments.plan).expanduser().resolve(strict=True)
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    connection, _ = catalog.connect_database(arguments.database)
    try:
        execution = execute_output(plan, connection)
        manifest = write_manifest(plan, execution, Path(str(plan["target"])))
        print(compact_json({**execution["summary"], "manifest": str(manifest)}))
        return 2 if execution["summary"]["failed"] else 0
    finally:
        connection.close()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Verified copy of classified content to an output location")
    parser.add_argument("--database", default="~/.local/share/image-library/catalog.sqlite3")
    subparsers = parser.add_subparsers(dest="command", required=True)

    plan = subparsers.add_parser("plan")
    plan.add_argument("--source-identity", required=True)
    plan.add_argument("--target", required=True)
    plan.add_argument("--category", default="")
    plan.add_argument("--scope", choices=("active", "archived", "all"), default="all")
    plan.add_argument("--classification", choices=catalog.CLASSIFICATION_SCOPES, default="categorized")
    plan.add_argument("--nsfw-level", choices=catalog.NSFW_LEVEL_SCOPES, default="")
    plan.add_argument("--exclude-gray-false-positives", action="store_true")
    plan.add_argument("--include-wd-missed-nsfw", action="store_true")
    plan.add_argument("--prefer-vlm-arbiter", action="store_true")
    plan.add_argument("--sha", action="append")
    plan.add_argument("--output", default="")
    plan.set_defaults(handler=command_plan)

    execute = subparsers.add_parser("execute")
    execute.add_argument("--plan", required=True)
    execute.set_defaults(handler=command_execute)
    return parser


def main() -> int:
    catalog.enable_line_buffered_stdio()
    parser = build_parser()
    arguments = parser.parse_args()
    try:
        return int(arguments.handler(arguments))
    except Exception as error:  # noqa: BLE001
        print(f"Output error: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
