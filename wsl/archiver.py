#!/usr/bin/env python3
"""Explicit archive batches for low-value downloaded artwork.

A batch is only a draft until it is executed. Execution moves verified files
from the read-only source library into the batch folder, records every item and
removes the moved paths from the active catalog state. Every item can be
restored individually; nothing is deleted without a hash check.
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
except ImportError:  # pragma: no cover
    from . import catalog


ARCHIVE_ROOT_SUFFIX = "-Artwork-Archive"
ARCHIVE_CATEGORIES = {
    "artwork": {"label": "绘画", "suffix": "Artwork"},
    "figure": {"label": "人体参考", "suffix": "Figure"},
    "screenshot": {"label": "截图", "suffix": "Screenshot"},
    "meme": {"label": "Meme", "suffix": "Meme"},
    "document": {"label": "文档", "suffix": "Document"},
    "other": {"label": "其他", "suffix": "Other"},
}
ARCHIVE_BATCH_SCHEMA_VERSION = 1
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
BATCH_NAME_RE = re.compile(r"^[^\x00-\x1f/\\:*?\"<>|]{1,64}$")
ITEM_STATES = ("pending", "archived", "restored", "failed")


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


def normalize_batch_name(value: Any) -> str:
    name = re.sub(r"\s+", "-", str(value or "").strip())
    if not name or name in {".", ".."} or not BATCH_NAME_RE.fullmatch(name):
        raise ValueError("批次名称必须是 1–64 个不含路径分隔符的字符")
    return name


def normalize_relative_path(value: str) -> str:
    normalized = str(value or "").replace("\\", "/").strip("/")
    if normalized and any(part in {"", ".", ".."} for part in normalized.split("/")):
        raise ValueError("relative path is unsafe")
    return normalized


def normalize_category(value: Any) -> str:
    category = str(value or "artwork").strip().lower()
    if category not in ARCHIVE_CATEGORIES:
        raise ValueError("未知归档类型；支持 artwork、screenshot、meme、document、other")
    return category


def category_label(category: str) -> str:
    return ARCHIVE_CATEGORIES.get(category, {}).get("label", category)


def default_archive_root(linux_root: str, category: str = "artwork") -> str:
    root = Path(linux_root)
    suffix = ARCHIVE_CATEGORIES[normalize_category(category)]["suffix"]
    return str(root.parent / f"{root.name}-{suffix}-Archive")


def normalize_archive_root(value: str) -> str:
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


def source_record(connection: sqlite3.Connection, identity: str) -> sqlite3.Row:
    row = connection.execute(
        "SELECT id, identity, linux_root FROM sources WHERE identity = ?", (identity,)
    ).fetchone()
    if row is None:
        raise ValueError("catalog source does not exist; run catalog-scan first")
    return row


def _history(
    connection: sqlite3.Connection, source_id: int, batch_id: int,
    item_id: int | None, action: str, detail: Any = None,
) -> None:
    connection.execute(
        """
        INSERT INTO archive_history(source_id, batch_id, item_id, action, detail_json, created_at)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (
            source_id, batch_id, item_id, action,
            json.dumps(detail, ensure_ascii=False) if detail is not None else None,
            utc_now(),
        ),
    )


def _batch_row(
    connection: sqlite3.Connection, source_id: int, batch_id: int,
) -> sqlite3.Row:
    row = connection.execute(
        "SELECT * FROM archive_batches WHERE source_id = ? AND id = ?",
        (source_id, batch_id),
    ).fetchone()
    if row is None:
        raise ValueError("归档批次不存在")
    return row


def _active_paths(
    connection: sqlite3.Connection, source_id: int, sha256: str,
) -> list[sqlite3.Row]:
    return connection.execute(
        """
        SELECT relative_path, size_bytes FROM assets
        WHERE source_id = ? AND sha256 = ? AND state = 'active'
        ORDER BY relative_path
        """,
        (source_id, sha256),
    ).fetchall()


def create_batch(
    connection: sqlite3.Connection, identity: str, name: str,
    sha256s: list[str], archive_root: str = "", note: str = "",
    category: str = "artwork",
) -> dict[str, Any]:
    source = source_record(connection, identity)
    source_id = int(source["id"])
    batch_name = normalize_batch_name(name)
    batch_category = normalize_category(category)
    unique = list(dict.fromkeys(str(value).lower() for value in sha256s))
    if not unique or len(unique) > 2000:
        raise ValueError("每个批次需要 1–2000 项内容")
    if any(not SHA256_RE.fullmatch(value) for value in unique):
        raise ValueError("批次包含无效 SHA-256")
    root = normalize_archive_root(archive_root) or default_archive_root(
        str(source["linux_root"]), batch_category
    )
    root_path = Path(root)
    if not root_path.is_absolute():
        raise ValueError("归档目录必须是绝对路径")
    source_root = Path(str(source["linux_root"]))
    if root_path == source_root or root_path.is_relative_to(source_root):
        raise ValueError("归档目录不能位于图片源内部")
    now = utc_now()
    connection.execute("BEGIN IMMEDIATE")
    try:
        cursor = connection.execute(
            """
            INSERT INTO archive_batches(
              source_id, name, category, archive_root, archive_root_display, status, note,
              created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, 'draft', ?, ?, ?)
            """,
            (
                source_id, batch_name, batch_category, str(root_path),
                display_path(str(root_path)), note.strip() or None, now, now,
            ),
        )
        batch_id = int(cursor.lastrowid)
        item_count = 0
        for sha256 in unique:
            rows = _active_paths(connection, source_id, sha256)
            if not rows:
                raise ValueError(f"内容没有活动路径，可能已归档或已移动：{sha256[:12]}")
            for row in rows:
                connection.execute(
                    """
                    INSERT INTO archive_items(
                      batch_id, source_id, sha256, original_relative_path, size_bytes, state
                    ) VALUES (?, ?, ?, ?, ?, 'pending')
                    """,
                    (batch_id, source_id, sha256, str(row["relative_path"]), row["size_bytes"]),
                )
                item_count += 1
        _history(connection, source_id, batch_id, None, "created", {
            "name": batch_name, "items": item_count, "content": len(unique),
            "archiveRoot": str(root_path),
        })
        connection.commit()
        return {
            "batchId": batch_id, "name": batch_name, "status": "draft",
            "category": batch_category, "categoryLabel": category_label(batch_category),
            "archiveRoot": str(root_path), "archiveRootDisplay": display_path(str(root_path)),
            "itemCount": item_count, "contentCount": len(unique),
        }
    except Exception:
        connection.rollback()
        raise


def batch_counts(connection: sqlite3.Connection, batch_id: int) -> dict[str, int]:
    counts = {state: 0 for state in ITEM_STATES}
    for row in connection.execute(
        "SELECT state, COUNT(*) FROM archive_items WHERE batch_id = ? GROUP BY state",
        (batch_id,),
    ):
        counts[str(row[0])] = int(row[1])
    return counts


def batch_summary(connection: sqlite3.Connection, row: sqlite3.Row) -> dict[str, Any]:
    category = str(row["category"] or "artwork")
    return {
        "batchId": int(row["id"]), "name": str(row["name"]),
        "category": category, "categoryLabel": category_label(category),
        "status": str(row["status"]), "note": str(row["note"] or ""),
        "archiveRoot": str(row["archive_root"]),
        "archiveRootDisplay": str(row["archive_root_display"] or display_path(str(row["archive_root"]))),
        "createdAt": str(row["created_at"]), "updatedAt": str(row["updated_at"]),
        "executedAt": str(row["executed_at"] or ""),
        "counts": batch_counts(connection, int(row["id"])),
    }


def list_batches(connection: sqlite3.Connection, identity: str) -> dict[str, Any]:
    source = source_record(connection, identity)
    source_id = int(source["id"])
    rows = connection.execute(
        "SELECT * FROM archive_batches WHERE source_id = ? ORDER BY id DESC", (source_id,)
    ).fetchall()
    ignored_count = int(
        connection.execute("SELECT COUNT(*) FROM ignored_contents").fetchone()[0]
    )
    categories = []
    for value, spec in ARCHIVE_CATEGORIES.items():
        root = default_archive_root(str(source["linux_root"]), value)
        categories.append({
            "value": value, "label": spec["label"],
            "defaultArchiveRoot": root, "defaultArchiveRootDisplay": display_path(root),
        })
    category_counts = {value: 0 for value in ARCHIVE_CATEGORIES}
    for row in connection.execute(
        """SELECT b.category, COUNT(DISTINCT i.sha256) FROM archive_items i
           JOIN archive_batches b ON b.id = i.batch_id
           WHERE i.state = 'archived' GROUP BY b.category"""
    ):
        category_counts[str(row[0])] = int(row[1])
    return {
        "defaultArchiveRoot": default_archive_root(str(source["linux_root"]), "artwork"),
        "defaultArchiveRootDisplay": display_path(
            default_archive_root(str(source["linux_root"]), "artwork")
        ),
        "categories": categories,
        "categoryCounts": category_counts,
        "ignoredCount": ignored_count,
        "batches": [batch_summary(connection, row) for row in rows],
    }


def batch_detail(connection: sqlite3.Connection, identity: str, batch_id: int) -> dict[str, Any]:
    source = source_record(connection, identity)
    source_id = int(source["id"])
    row = _batch_row(connection, source_id, batch_id)
    items = []
    for item in connection.execute(
        "SELECT * FROM archive_items WHERE batch_id = ? ORDER BY id", (batch_id,)
    ):
        items.append({
            "itemId": int(item["id"]), "sha256": str(item["sha256"]),
            "relativePath": str(item["original_relative_path"]),
            "sizeBytes": int(item["size_bytes"] or 0),
            "state": str(item["state"]), "error": str(item["error"] or ""),
            "archivedAt": str(item["archived_at"] or ""),
            "restoredAt": str(item["restored_at"] or ""),
            "archivePath": str(Path(str(row["archive_root"])) / str(row["name"]) / str(item["original_relative_path"])),
        })
    summary = batch_summary(connection, row)
    summary["items"] = items
    return summary


def remove_items(
    connection: sqlite3.Connection, identity: str, batch_id: int, item_ids: list[int],
) -> dict[str, Any]:
    source = source_record(connection, identity)
    source_id = int(source["id"])
    row = _batch_row(connection, source_id, batch_id)
    if str(row["status"]) != "draft":
        raise ValueError("只有草稿批次可以在执行前剔除项目")
    unique = sorted({int(value) for value in item_ids})
    if not unique or len(unique) > 2000:
        raise ValueError("每次可以剔除 1–2000 项")
    placeholders = ",".join("?" for _ in unique)
    connection.execute("BEGIN IMMEDIATE")
    try:
        removed = connection.execute(
            f"DELETE FROM archive_items WHERE batch_id = ? AND id IN ({placeholders})",
            [batch_id, *unique],
        ).rowcount
        _history(connection, source_id, batch_id, None, "items_removed", {"items": unique, "count": removed})
        connection.execute(
            "UPDATE archive_batches SET updated_at = ? WHERE id = ?", (utc_now(), batch_id)
        )
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    return {"batchId": batch_id, "removed": int(removed)}


def delete_batch(connection: sqlite3.Connection, identity: str, batch_id: int) -> dict[str, Any]:
    source = source_record(connection, identity)
    source_id = int(source["id"])
    row = _batch_row(connection, source_id, batch_id)
    if str(row["status"]) != "draft":
        raise ValueError("只有草稿批次可以删除；已归档的批次请使用撤销归档")
    connection.execute("BEGIN IMMEDIATE")
    try:
        connection.execute("DELETE FROM archive_items WHERE batch_id = ?", (batch_id,))
        connection.execute("DELETE FROM archive_batches WHERE id = ?", (batch_id,))
        _history(connection, source_id, batch_id, None, "batch_deleted", {"name": str(row["name"])})
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    return {"batchId": batch_id, "deleted": True}


def _move_verified(source: Path, target: Path, expected_sha256: str) -> None:
    if not source.is_file():
        raise ValueError("源文件不存在")
    if file_sha256(source) != expected_sha256:
        raise ValueError("源文件内容与目录库不一致，拒绝归档")
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        if target.is_file() and file_sha256(target) == expected_sha256:
            source.unlink()
            return
        raise ValueError("归档目标已存在且内容不同，拒绝覆盖")
    try:
        os.replace(source, target)
    except OSError:
        temporary = target.with_name(target.name + ".partial")
        shutil.copy2(source, temporary)
        if file_sha256(temporary) != expected_sha256:
            temporary.unlink(missing_ok=True)
            raise ValueError("归档复制校验失败") from None
        os.replace(temporary, target)
        source.unlink()
    if file_sha256(target) != expected_sha256:
        try:
            os.replace(target, source)
        except OSError:
            pass
        raise ValueError("归档后校验失败，已尝试回滚")


def _publish_restore(archive_path: Path, destination: Path, expected_sha256: str) -> str:
    """Publish a verified archive copy without ever overwriting a racer.

    Mirrors the copy-output publish policy: the file is staged in a unique
    temporary sibling of the destination, hash-checked, then placed with a
    hard link (or an ``O_EXCL`` reservation when links are unavailable). An
    identical file that appears concurrently is reconciled and reused; a
    different one is never clobbered. Returns ``"restored"`` or ``"reused"``.
    """
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{destination.name}.", suffix=".partial", dir=destination.parent,
    )
    os.close(descriptor)
    temporary = Path(temporary_name)
    try:
        shutil.copyfile(archive_path, temporary)
        if file_sha256(temporary) != expected_sha256:
            raise ValueError("恢复复制校验失败")
        try:
            os.link(temporary, destination)
        except FileExistsError:
            if (
                destination.is_file() and not _is_reparse_point(destination)
                and file_sha256(destination) == expected_sha256
            ):
                return "reused"
            raise ValueError("原路径已存在不同内容，保留归档文件并拒绝覆盖") from None
        except OSError:
            # Hard links are unavailable on this filesystem: reserve the name
            # atomically so a concurrent writer can never be overwritten.
            try:
                handle = os.open(destination, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o666)
            except FileExistsError:
                if (
                    destination.is_file() and not _is_reparse_point(destination)
                    and file_sha256(destination) == expected_sha256
                ):
                    return "reused"
                raise ValueError("原路径已存在不同内容，保留归档文件并拒绝覆盖") from None
            try:
                with os.fdopen(handle, "wb") as output, temporary.open("rb") as source_stream:
                    shutil.copyfileobj(source_stream, output)
                if file_sha256(destination) != expected_sha256:
                    raise ValueError("恢复写入后校验失败")
            except Exception:
                destination.unlink(missing_ok=True)
                raise
        if file_sha256(destination) != expected_sha256:
            raise ValueError("恢复写入后校验失败")
        return "restored"
    finally:
        temporary.unlink(missing_ok=True)


def _restore_verified(archive_path: Path, source: Path, expected_sha256: str) -> str:
    """Restore one verified archive file; never overwrite a competing file.

    The destination is verified before the archive copy is deleted. An existing
    identical file is reused, a concurrent different file keeps both sides and
    raises a conflict, and the unique temporary file is always cleaned up.
    """
    if not archive_path.is_file() or _is_reparse_point(archive_path):
        raise ValueError("归档文件不存在或不是普通文件")
    if file_sha256(archive_path) != expected_sha256:
        raise ValueError("归档文件内容与目录库不一致，拒绝恢复")
    source.parent.mkdir(parents=True, exist_ok=True)
    if source.exists():
        if (
            source.is_file() and not _is_reparse_point(source)
            and file_sha256(source) == expected_sha256
        ):
            archive_path.unlink()
            return "reused"
        raise ValueError("原路径已存在不同内容，保留归档文件并拒绝覆盖")
    outcome = _publish_restore(archive_path, source, expected_sha256)
    if (
        not source.is_file() or _is_reparse_point(source)
        or file_sha256(source) != expected_sha256
    ):
        raise ValueError("恢复后校验失败")
    archive_path.unlink()
    return outcome


def _write_manifest(
    batch: sqlite3.Row, items: list[sqlite3.Row], target: Path,
) -> None:
    payload = {
        "schemaVersion": ARCHIVE_BATCH_SCHEMA_VERSION,
        "batchId": int(batch["id"]),
        "name": str(batch["name"]),
        "category": str(batch["category"] or "artwork"),
        "status": str(batch["status"]),
        "archiveRoot": str(batch["archive_root"]),
        "createdAt": str(batch["created_at"]),
        "executedAt": str(batch["executed_at"] or ""),
        "items": [
            {
                "sha256": str(item["sha256"]),
                "relativePath": str(item["original_relative_path"]),
                "sizeBytes": int(item["size_bytes"] or 0),
                "state": str(item["state"]),
                "archivedAt": str(item["archived_at"] or ""),
                "restoredAt": str(item["restored_at"] or ""),
                "error": str(item["error"] or ""),
            }
            for item in items
        ],
    }
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_suffix(target.suffix + ".tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temporary, target)


def execute_batch(
    connection: sqlite3.Connection, identity: str, batch_id: int,
) -> dict[str, Any]:
    source = source_record(connection, identity)
    source_id = int(source["id"])
    source_root = Path(str(source["linux_root"]))
    row = _batch_row(connection, source_id, batch_id)
    if str(row["status"]) not in {"draft", "failed"}:
        raise ValueError("批次已执行或正在执行")
    batch_root = Path(str(row["archive_root"])) / str(row["name"])
    connection.execute(
        "UPDATE archive_batches SET status = 'executing', updated_at = ? WHERE id = ?",
        (utc_now(), batch_id),
    )
    connection.commit()
    archived = failed = 0
    try:
        for item in connection.execute(
            "SELECT * FROM archive_items WHERE batch_id = ? AND state = 'pending' ORDER BY id",
            (batch_id,),
        ).fetchall():
            try:
                relative = normalize_relative_path(str(item["original_relative_path"]))
                _move_verified(
                    source_root / relative,
                    batch_root / relative,
                    str(item["sha256"]),
                )
                connection.execute(
                    """
                    UPDATE archive_items
                    SET state = 'archived', error = NULL, archived_at = ?
                    WHERE id = ?
                    """,
                    (utc_now(), int(item["id"])),
                )
                connection.execute(
                    """
                    UPDATE assets SET state = 'missing'
                    WHERE source_id = ? AND sha256 = ? AND relative_path = ? AND state = 'active'
                    """,
                    (source_id, str(item["sha256"]), str(item["original_relative_path"])),
                )
                _history(connection, source_id, batch_id, int(item["id"]), "item_archived", {
                    "relativePath": str(item["original_relative_path"]),
                    "sha256": str(item["sha256"]),
                })
                connection.execute(
                    """
                    INSERT INTO ignored_contents(sha256, reason, batch_id, created_at)
                    VALUES (?, 'archived', ?, ?)
                    ON CONFLICT(sha256) DO UPDATE SET
                      reason = excluded.reason, batch_id = excluded.batch_id,
                      created_at = excluded.created_at
                    """,
                    (str(item["sha256"]), batch_id, utc_now()),
                )
                archived += 1
            except Exception as error:
                connection.execute(
                    "UPDATE archive_items SET state = 'failed', error = ? WHERE id = ?",
                    (f"{type(error).__name__}:{str(error)[:900]}", int(item["id"])),
                )
                _history(connection, source_id, batch_id, int(item["id"]), "item_failed", {
                    "relativePath": str(item["original_relative_path"]),
                    "error": str(error)[:900],
                })
                failed += 1
            connection.commit()
        status = "completed" if failed == 0 else "failed"
        connection.execute(
            "UPDATE archive_batches SET status = ?, executed_at = ?, updated_at = ? WHERE id = ?",
            (status, utc_now(), utc_now(), batch_id),
        )
        connection.commit()
        items = connection.execute(
            "SELECT * FROM archive_items WHERE batch_id = ? ORDER BY id", (batch_id,)
        ).fetchall()
        _write_manifest(_batch_row(connection, source_id, batch_id), items, batch_root / "manifest.json")
        return {"batchId": batch_id, "status": status, "archived": archived, "failed": failed}
    except Exception:
        connection.execute(
            "UPDATE archive_batches SET status = 'failed', updated_at = ? WHERE id = ?",
            (utc_now(), batch_id),
        )
        connection.commit()
        raise


def restore_items(
    connection: sqlite3.Connection, identity: str, batch_id: int, item_ids: list[int] | None = None,
) -> dict[str, Any]:
    source = source_record(connection, identity)
    source_id = int(source["id"])
    source_root = Path(str(source["linux_root"]))
    row = _batch_row(connection, source_id, batch_id)
    batch_root = Path(str(row["archive_root"])) / str(row["name"])
    parameters: list[Any] = [batch_id]
    condition = "batch_id = ? AND state = 'archived'"
    if item_ids:
        unique = sorted({int(value) for value in item_ids})
        if len(unique) > 2000:
            raise ValueError("每次可以恢复 1–2000 项")
        placeholders = ",".join("?" for _ in unique)
        condition += f" AND id IN ({placeholders})"
        parameters.extend(unique)
    items = connection.execute(
        f"SELECT * FROM archive_items WHERE {condition} ORDER BY id", parameters
    ).fetchall()
    if not items:
        raise ValueError("没有可恢复的归档项目")
    restored = failed = 0
    for item in items:
        try:
            relative = normalize_relative_path(str(item["original_relative_path"]))
            _restore_verified(
                batch_root / relative,
                source_root / relative,
                str(item["sha256"]),
            )
            connection.execute(
                """
                UPDATE archive_items
                SET state = 'restored', error = NULL, restored_at = ?
                WHERE id = ?
                """,
                (utc_now(), int(item["id"])),
            )
            connection.execute(
                """
                UPDATE assets SET state = 'active'
                WHERE source_id = ? AND sha256 = ? AND relative_path = ? AND state = 'missing'
                """,
                (source_id, str(item["sha256"]), str(item["original_relative_path"])),
            )
            _history(connection, source_id, batch_id, int(item["id"]), "item_restored", {
                "relativePath": str(item["original_relative_path"]),
                "sha256": str(item["sha256"]),
            })
            remaining_archived = int(connection.execute(
                "SELECT COUNT(*) FROM archive_items WHERE sha256 = ? AND state = 'archived'",
                (str(item["sha256"]),),
            ).fetchone()[0])
            if remaining_archived == 0:
                connection.execute(
                    "DELETE FROM ignored_contents WHERE sha256 = ?", (str(item["sha256"]),)
                )
            restored += 1
        except Exception as error:
            connection.execute(
                "UPDATE archive_items SET error = ? WHERE id = ?",
                (f"{type(error).__name__}:{str(error)[:900]}", int(item["id"])),
            )
            _history(connection, source_id, batch_id, int(item["id"]), "restore_failed", {
                "relativePath": str(item["original_relative_path"]),
                "error": str(error)[:900],
            })
            failed += 1
        connection.commit()
    remaining = connection.execute(
        "SELECT COUNT(*) FROM archive_items WHERE batch_id = ? AND state = 'archived'",
        (batch_id,),
    ).fetchone()[0]
    if int(remaining) == 0 and str(row["status"]) in {"completed", "failed"}:
        connection.execute(
            "UPDATE archive_batches SET status = 'restored', updated_at = ? WHERE id = ?",
            (utc_now(), batch_id),
        )
        connection.commit()
    items_after = connection.execute(
        "SELECT * FROM archive_items WHERE batch_id = ? ORDER BY id", (batch_id,)
    ).fetchall()
    _write_manifest(_batch_row(connection, source_id, batch_id), items_after, batch_root / "manifest.json")
    return {"batchId": batch_id, "restored": restored, "failed": failed, "remaining": int(remaining)}


MIGRATION_PLAN_SCHEMA_VERSION = 1


def _migration_items(
    connection: sqlite3.Connection, source_id: int, batch_id: int | None,
) -> list[sqlite3.Row]:
    parameters: list[Any] = [source_id]
    condition = "i.source_id = ? AND i.state = 'archived'"
    if batch_id is not None:
        condition += " AND i.batch_id = ?"
        parameters.append(int(batch_id))
    return connection.execute(
        f"""SELECT i.id AS item_id, i.batch_id, i.sha256, i.original_relative_path,
                   i.size_bytes, b.archive_root, b.name AS batch_name, b.category
            FROM archive_items i JOIN archive_batches b ON b.id = i.batch_id
            WHERE {condition} ORDER BY i.id""",
        parameters,
    ).fetchall()


def _freeze_category(
    connection: sqlite3.Connection, source_id: int, sha256: str,
) -> str:
    """Return the effective main category that must survive the restore."""
    result = catalog.query_organization(
        connection, source_id, scope="all", sha256s=[sha256], limit=1
    )
    if not result["items"]:
        raise ValueError("内容不在当前图片库")
    return str(result["items"][0]["category"])


def _freeze_organization(
    connection: sqlite3.Connection, source_id: int, sha256: str, category: str, now: str,
) -> None:
    """Persist the archived main category and done status before files move back."""
    existing = connection.execute(
        "SELECT * FROM organization_state WHERE source_id = ? AND sha256 = ?",
        (source_id, sha256),
    ).fetchone()
    note = existing["note"] if existing else None
    basis = existing["basis"] if existing and existing["basis"] in {"manual", "accepted_model"} else "accepted_model"
    connection.execute(
        """
        INSERT INTO organization_state(
          source_id, sha256, category, status, basis, note, updated_at
        ) VALUES (?, ?, ?, 'done', ?, ?, ?)
        ON CONFLICT(source_id, sha256) DO UPDATE SET
          category = excluded.category, status = 'done', basis = excluded.basis,
          updated_at = excluded.updated_at
        """,
        (source_id, sha256, category, basis, note, now),
    )


def _release_archived_ignore(connection: sqlite3.Connection, sha256: str) -> None:
    """Drop only the archive-generated ignore entry once nothing is archived."""
    remaining = int(connection.execute(
        "SELECT COUNT(*) FROM archive_items WHERE sha256 = ? AND state = 'archived'",
        (sha256,),
    ).fetchone()[0])
    if remaining:
        return
    connection.execute(
        "DELETE FROM ignored_contents WHERE sha256 = ? AND reason = 'archived'", (sha256,)
    )


class MigrationBlocked(Exception):
    """A plan item cannot safely proceed; the ledger and archive stay untouched."""


def _is_reparse_point(path: Path) -> bool:
    """True for symlinks and Windows reparse points (junctions/mount points)."""
    try:
        info = os.lstat(path)
    except OSError:
        return False
    if stat.S_ISLNK(info.st_mode):
        return True
    attributes = getattr(info, "st_file_attributes", 0)
    reparse = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
    return bool(reparse) and bool(attributes & reparse)


def _checked_root(raw_root: Any, label: str) -> Path:
    root = Path(str(raw_root)).expanduser()
    if _is_reparse_point(root):
        raise ValueError(f"{label}不能是符号链接或重解析点")
    return root.resolve()


def _plain_descendant(base: Path, *components: str) -> Path:
    """Join checked components below a resolved root, rejecting reparse points."""
    if _is_reparse_point(base):
        raise ValueError("根目录不能是符号链接或重解析点")
    current = base
    for component in components:
        normalized = str(component).replace("\\", "/").strip("/")
        if not normalized:
            raise ValueError("路径组件为空")
        for part in normalized.split("/"):
            if part in {"", ".", ".."}:
                raise ValueError("路径组件不安全")
            current = current / part
            if _is_reparse_point(current):
                raise ValueError("路径包含符号链接或重解析点")
    resolved = current.resolve()
    if resolved != base and not resolved.is_relative_to(base):
        raise ValueError("路径越过根目录")
    return current


def _migration_source_root(source: sqlite3.Row) -> Path:
    return _checked_root(source["linux_root"], "图片源根目录")


def migrate_plan(
    connection: sqlite3.Connection, identity: str, batch_id: int | None = None,
) -> dict[str, Any]:
    """Read-only auditable plan to restore legacy physical archives to the source."""
    source = source_record(connection, identity)
    source_id = int(source["id"])
    source_root = _migration_source_root(source)
    rows = _migration_items(connection, source_id, batch_id)
    frozen: dict[str, str] = {}
    items: list[dict[str, Any]] = []
    counts = {"restore": 0, "reuse": 0, "conflict": 0, "missing": 0, "unsafe": 0}
    total_bytes = 0
    for row in rows:
        sha256 = str(row["sha256"])
        relative_raw = str(row["original_relative_path"])
        action = "restore"
        note = ""
        archive_display = ""
        try:
            relative = normalize_relative_path(relative_raw)
            if not relative:
                raise ValueError("归档项缺少相对路径")
            archive_root = _checked_root(row["archive_root"], "归档根目录")
            archive_path = _plain_descendant(archive_root, str(row["batch_name"]), relative)
            archive_display = str(archive_path)
            source_path = _plain_descendant(source_root, relative)
            archive_exists = archive_path.exists()
            if archive_exists and not archive_path.is_file():
                raise ValueError("归档路径不是普通文件")
            if source_path.exists():
                if not source_path.is_file():
                    raise ValueError("原位置已被非文件占用")
                if file_sha256(source_path) != sha256:
                    action = "conflict"
                    note = "原路径已存在不同内容，保留归档文件"
                elif archive_exists and file_sha256(archive_path) != sha256:
                    action = "conflict"
                    note = "原位置内容匹配但归档副本不同，保留归档文件"
                else:
                    action = "reuse"
                    note = "原位置已有相同内容，校验后复用"
            elif archive_exists:
                if file_sha256(archive_path) != sha256:
                    action = "conflict"
                    note = "归档文件内容与台账不一致，保留归档文件"
            else:
                action = "missing"
                note = "归档文件缺失，保留台账"
        except ValueError as error:
            action = "unsafe"
            note = str(error)
        if action in {"restore", "reuse"}:
            if sha256 not in frozen:
                frozen[sha256] = _freeze_category(connection, source_id, sha256)
        counts[action] += 1
        if action in {"restore", "reuse"}:
            total_bytes += int(row["size_bytes"] or 0)
        items.append({
            "itemId": int(row["item_id"]),
            "batchId": int(row["batch_id"]),
            "sha256": sha256,
            "relativePath": relative_raw,
            "archivePath": archive_display,
            "sizeBytes": int(row["size_bytes"] or 0),
            "action": action,
            "note": note,
            "frozenCategory": frozen.get(sha256, ""),
        })
    plan = {
        "schemaVersion": MIGRATION_PLAN_SCHEMA_VERSION,
        "createdAt": utc_now(),
        "sourceIdentity": identity,
        "sourceRoot": str(source_root),
        "batchId": batch_id,
        "total": len(items),
        "bytes": total_bytes,
        "counts": counts,
        "frozenCategories": frozen,
        "items": items,
    }
    return plan


def _migration_item_row(
    connection: sqlite3.Connection, source_id: int, item_id: int,
) -> sqlite3.Row | None:
    """Authoritative archive item joined with its batch; never trust the plan file."""
    return connection.execute(
        """SELECT i.*, b.archive_root, b.name AS batch_name, b.category AS batch_category
           FROM archive_items i JOIN archive_batches b ON b.id = i.batch_id
           WHERE i.id = ? AND i.source_id = ?""",
        (item_id, source_id),
    ).fetchone()


def migrate_execute(
    connection: sqlite3.Connection, identity: str, plan: dict[str, Any],
) -> dict[str, Any]:
    """Explicitly restore planned archive items; resumable and auditable per item.

    Every mutable field is re-read from the catalog under ``BEGIN IMMEDIATE`` so a
    hand-edited plan cannot redirect, forge or mislabel a restore. A file that was
    already moved while its database transaction rolled back is detected on the
    next run and repaired instead of being reported missing.
    """
    if not isinstance(plan, dict) or int(plan.get("schemaVersion", 0)) != MIGRATION_PLAN_SCHEMA_VERSION:
        raise ValueError("迁移计划格式无效")
    if str(plan.get("sourceIdentity", "")) != identity:
        raise ValueError("迁移计划与当前图片库不一致")
    source = source_record(connection, identity)
    source_id = int(source["id"])
    source_root = _migration_source_root(source)
    restored = reused = blocked = failed = 0
    results: list[dict[str, Any]] = []
    for item in plan.get("items", []):
        item_id = int(item.get("itemId", 0) or 0)
        plan_sha = str(item.get("sha256", ""))
        plan_relative = str(item.get("relativePath", ""))
        plan_archive = str(item.get("archivePath", ""))
        plan_batch = int(item.get("batchId", 0) or 0)
        ledger_batch = plan_batch
        status = "failed"
        error_text = ""
        try:
            if item_id < 1:
                raise MigrationBlocked("迁移计划缺少有效项目编号")
            connection.execute("BEGIN IMMEDIATE")
            row = _migration_item_row(connection, source_id, item_id)
            if row is None:
                raise MigrationBlocked("迁移计划引用了不存在的归档项")
            ledger_batch = int(row["batch_id"])
            authoritative_sha = str(row["sha256"] or "")
            authoritative_relative = str(row["original_relative_path"] or "")
            if plan_sha != authoritative_sha:
                raise MigrationBlocked("计划 SHA-256 与台账不一致")
            if plan_relative != authoritative_relative:
                raise MigrationBlocked("计划相对路径与台账不一致")
            if plan_batch and plan_batch != ledger_batch:
                raise MigrationBlocked("计划批次与台账不一致")
            try:
                relative = normalize_relative_path(authoritative_relative)
                if not relative:
                    raise ValueError("归档项缺少相对路径")
                archive_root = _checked_root(row["archive_root"], "归档根目录")
                archive_path = _plain_descendant(archive_root, str(row["batch_name"]), relative)
                source_path = _plain_descendant(source_root, relative)
            except ValueError as path_error:
                raise MigrationBlocked(str(path_error)) from path_error
            if plan_archive and str(Path(plan_archive).expanduser()) != str(archive_path):
                raise MigrationBlocked("计划归档路径与台账不一致")
            state = str(row["state"])

            if state == "restored":
                if source_path.is_file() and file_sha256(source_path) == authoritative_sha:
                    connection.commit()
                    status, error_text = "already_restored", ""
                else:
                    raise MigrationBlocked("台账标记已恢复但原位置文件校验失败")
            elif state == "archived":
                archive_exists = archive_path.exists()
                source_exists = source_path.exists()
                if archive_exists and not archive_path.is_file():
                    raise MigrationBlocked("归档路径不是普通文件")
                if source_exists and not source_path.is_file():
                    raise MigrationBlocked("原位置已被非文件占用")
                source_matches = source_exists and file_sha256(source_path) == authoritative_sha
                if source_exists and not source_matches:
                    raise MigrationBlocked("原位置已存在不同内容，保留归档文件")
                if archive_exists and file_sha256(archive_path) != authoritative_sha:
                    raise MigrationBlocked("归档文件内容与台账不一致，保留归档文件")
                if not source_matches and not archive_exists:
                    raise MigrationBlocked("归档文件缺失，无法迁回")
                now = utc_now()
                category = _freeze_category(connection, source_id, authoritative_sha)
                _freeze_organization(connection, source_id, authoritative_sha, category, now)
                if source_matches:
                    if archive_exists:
                        archive_path.unlink()
                else:
                    _restore_verified(archive_path, source_path, authoritative_sha)
                if not source_path.is_file() or file_sha256(source_path) != authoritative_sha:
                    raise ValueError("迁回后文件校验失败")
                connection.execute(
                    "UPDATE archive_items SET state = 'restored', error = NULL, restored_at = ? WHERE id = ?",
                    (now, item_id),
                )
                connection.execute(
                    "UPDATE assets SET state = 'active' WHERE source_id = ? AND sha256 = ? "
                    "AND relative_path = ? AND state = 'missing'",
                    (source_id, authoritative_sha, authoritative_relative),
                )
                _history(connection, source_id, ledger_batch, item_id, "migration_restored", {
                    "relativePath": authoritative_relative, "sha256": authoritative_sha,
                    "frozenCategory": category,
                })
                _release_archived_ignore(connection, authoritative_sha)
                connection.commit()
                status, error_text = "restored", ""
            else:
                raise MigrationBlocked(f"归档项状态为 {state}，不能迁回")
        except MigrationBlocked as error:
            connection.rollback()
            status, error_text = "blocked", str(error)
        except Exception as error:  # noqa: BLE001 - per-item failures keep the ledger
            connection.rollback()
            message = f"{type(error).__name__}:{str(error)[:900]}"
            # A file may already have moved before the database rollback. Keep the
            # ledger error but leave state untouched so the next run can repair it.
            try:
                connection.execute("BEGIN IMMEDIATE")
                connection.execute(
                    "UPDATE archive_items SET error = ? WHERE id = ?", (message, item_id),
                )
                _history(connection, source_id, ledger_batch, item_id, "migration_failed", {
                    "relativePath": plan_relative, "sha256": plan_sha, "error": message,
                })
                connection.commit()
            except Exception:  # pragma: no cover
                connection.rollback()
            status, error_text = "failed", f"{type(error).__name__}:{str(error)[:400]}"
        if status == "restored":
            restored += 1
        elif status == "already_restored":
            reused += 1
        elif status == "blocked":
            blocked += 1
        else:
            failed += 1
        results.append({
            "itemId": item_id, "sha256": plan_sha, "relativePath": plan_relative,
            "status": status, "error": error_text,
        })
    # Mark fully drained batches as restored without touching partial ones.
    for row in connection.execute(
        """SELECT b.id FROM archive_batches b
           WHERE b.source_id = ?
             AND EXISTS (SELECT 1 FROM archive_items i WHERE i.batch_id = b.id AND i.state = 'restored')
             AND NOT EXISTS (SELECT 1 FROM archive_items i WHERE i.batch_id = b.id AND i.state = 'archived')""",
        (source_id,),
    ).fetchall():
        connection.execute(
            "UPDATE archive_batches SET status = 'restored', updated_at = ? WHERE id = ?",
            (utc_now(), int(row["id"])),
        )
    connection.commit()
    return {
        "planId": str(plan.get("createdAt", "")),
        "total": len(results),
        "restored": restored,
        "reused": reused,
        "blocked": blocked,
        "failed": failed,
        "results": results,
    }


def command_migrate_plan(arguments: argparse.Namespace) -> int:
    connection, _ = catalog.connect_database(arguments.database)
    try:
        plan = migrate_plan(connection, arguments.source_identity, arguments.batch)
        if arguments.output:
            target = Path(arguments.output).expanduser()
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")
        print(compact_json({key: value for key, value in plan.items() if key != "items"}))
        return 0
    finally:
        connection.close()


def command_migrate_execute(arguments: argparse.Namespace) -> int:
    plan_path = Path(arguments.plan).expanduser().resolve(strict=True)
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    connection, _ = catalog.connect_database(arguments.database)
    try:
        result = migrate_execute(connection, arguments.source_identity, plan)
        print(compact_json({key: value for key, value in result.items() if key != "results"}))
        return 2 if result["failed"] else 0
    finally:
        connection.close()


def command_create(arguments: argparse.Namespace) -> int:
    connection, _ = catalog.connect_database(arguments.database)
    try:
        result = create_batch(
            connection, arguments.source_identity, arguments.name,
            arguments.sha or [], arguments.archive_root, arguments.note or "",
            arguments.category,
        )
        print(compact_json(result))
        return 0
    finally:
        connection.close()


def command_list(arguments: argparse.Namespace) -> int:
    connection, _ = catalog.connect_database(arguments.database)
    try:
        print(compact_json(list_batches(connection, arguments.source_identity)))
        return 0
    finally:
        connection.close()


def command_detail(arguments: argparse.Namespace) -> int:
    connection, _ = catalog.connect_database(arguments.database)
    try:
        print(compact_json(batch_detail(connection, arguments.source_identity, arguments.batch)))
        return 0
    finally:
        connection.close()


def command_remove(arguments: argparse.Namespace) -> int:
    connection, _ = catalog.connect_database(arguments.database)
    try:
        print(compact_json(remove_items(
            connection, arguments.source_identity, arguments.batch, arguments.item
        )))
        return 0
    finally:
        connection.close()


def command_delete(arguments: argparse.Namespace) -> int:
    connection, _ = catalog.connect_database(arguments.database)
    try:
        print(compact_json(delete_batch(connection, arguments.source_identity, arguments.batch)))
        return 0
    finally:
        connection.close()


def command_execute(arguments: argparse.Namespace) -> int:
    connection, _ = catalog.connect_database(arguments.database)
    try:
        result = execute_batch(connection, arguments.source_identity, arguments.batch)
        print(compact_json(result))
        return 2 if result["failed"] else 0
    except KeyboardInterrupt:
        print("Archive stopped safely; completed items were committed", file=sys.stderr)
        return 130
    finally:
        connection.close()


def command_restore(arguments: argparse.Namespace) -> int:
    connection, _ = catalog.connect_database(arguments.database)
    try:
        result = restore_items(
            connection, arguments.source_identity, arguments.batch, arguments.item
        )
        print(compact_json(result))
        return 2 if result["failed"] else 0
    except KeyboardInterrupt:
        print("Restore stopped safely; completed items were committed", file=sys.stderr)
        return 130
    finally:
        connection.close()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Explicit archive batches with per-item undo")
    parser.add_argument("--database", default="~/.local/share/image-library/catalog.sqlite3")
    subparsers = parser.add_subparsers(dest="command", required=True)

    create = subparsers.add_parser("create")
    create.add_argument("--source-identity", required=True)
    create.add_argument("--name", required=True)
    create.add_argument("--category", default="artwork")
    create.add_argument("--archive-root", default="")
    create.add_argument("--note", default="")
    create.add_argument("--sha", action="append")
    create.set_defaults(handler=command_create)

    listing = subparsers.add_parser("list")
    listing.add_argument("--source-identity", required=True)
    listing.set_defaults(handler=command_list)

    detail = subparsers.add_parser("detail")
    detail.add_argument("--source-identity", required=True)
    detail.add_argument("--batch", type=int, required=True)
    detail.set_defaults(handler=command_detail)

    remove = subparsers.add_parser("remove-items")
    remove.add_argument("--source-identity", required=True)
    remove.add_argument("--batch", type=int, required=True)
    remove.add_argument("--item", type=int, action="append", required=True)
    remove.set_defaults(handler=command_remove)

    delete = subparsers.add_parser("delete")
    delete.add_argument("--source-identity", required=True)
    delete.add_argument("--batch", type=int, required=True)
    delete.set_defaults(handler=command_delete)

    execute = subparsers.add_parser("execute")
    execute.add_argument("--source-identity", required=True)
    execute.add_argument("--batch", type=int, required=True)
    execute.set_defaults(handler=command_execute)

    restore = subparsers.add_parser("restore")
    restore.add_argument("--source-identity", required=True)
    restore.add_argument("--batch", type=int, required=True)
    restore.add_argument("--item", type=int, action="append")
    restore.set_defaults(handler=command_restore)

    migrate_plan_parser = subparsers.add_parser("migrate-plan")
    migrate_plan_parser.add_argument("--source-identity", required=True)
    migrate_plan_parser.add_argument("--batch", type=int, default=None)
    migrate_plan_parser.add_argument("--output", default="")
    migrate_plan_parser.set_defaults(handler=command_migrate_plan)

    migrate_execute_parser = subparsers.add_parser("migrate-execute")
    migrate_execute_parser.add_argument("--source-identity", required=True)
    migrate_execute_parser.add_argument("--plan", required=True)
    migrate_execute_parser.set_defaults(handler=command_migrate_execute)

    return parser


def main() -> int:
    catalog.enable_line_buffered_stdio()
    parser = build_parser()
    arguments = parser.parse_args()
    batch = getattr(arguments, "batch", None)
    if batch is not None and batch < 1:
        parser.error("--batch must be positive")
    try:
        return int(arguments.handler(arguments))
    except Exception as error:
        print(f"Archive error: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
