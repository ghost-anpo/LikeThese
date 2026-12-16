"""Frozen, resumable cross-library transfers and their undo journal."""

from collections import Counter
from contextlib import closing
import argparse
import errno
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import signal
import sqlite3
from uuid import uuid4

import catalog
import timing_events
from apple_metadata_importer import REUSABLE, reuse_analysis
from copier import _publish_verified
from library_registry import overlaps, resolve_directory, scope_parts
from project_trash import ProjectTrash, _matches, _rename_noreplace, checked_path
from text_scanner import sidecar_relative_path

MANUAL_TABLES = (
    "review_state", "manual_privacy_state", "manual_artwork_state", "organization_state", "memory_notes",
)
CONTENT_TABLES = (
    *MANUAL_TABLES, "asset_ocr_text", "asset_metadata", "apple_asset_metadata", "ai_input_provenance",
)
CARRY_TABLES = frozenset((*REUSABLE, *CONTENT_TABLES, "assets"))
SKIP_TABLES = frozenset({
    "face_detections", "face_clusters", "face_cluster_pending", "live_photo_pairs",
    "archive_batches", "archive_items", "archive_history", "trash_items",
    "review_history", "manual_artwork_history", "manual_privacy_history", "organization_history",
    "analysis_run_history", "manual_privacy_undo_entries", "zero_shot_prompt_cache",
    "asset_purge_ocr_pending",
})
CARRY_GROUPS = {
    "metadata": {"asset_metadata", "apple_asset_metadata"},
    "organization": {"review_state", "organization_state", "manual_artwork_state"},
    "privacy": {"manual_privacy_state"},
    "notes": {"memory_notes"},
    "ocr": {"asset_ocr_text"},
    "analysis": set(REUSABLE),
    "faces": {"face_detections"},
    "history": {"review_history", "manual_privacy_history", "manual_artwork_history", "organization_history",
                "analysis_run_history"},
    "archives": {"archive_items"},
    "trash": {"trash_items"},
}
_ASSET_IDENTITY = {
    "id", "source_id", "relative_path", "size_bytes", "mtime_ns", "state",
    "first_seen_at", "last_seen_at", "last_seen_run_id",
}
_ANALYSIS_KEY = ("model_id", "model_revision", "preprocessing_version")
_TERMINAL_ITEMS = ("done", "failed", "reverted")
_CONFLICT = "目标里已有同名文件，但内容不同，已跳过。可以打开冲突明细查看。"
_OS_REASONS = {
    errno.ENOSPC: "目标磁盘空间不足",
    errno.EACCES: "没有读写权限",
    errno.EPERM: "没有读写权限",
    errno.ENOENT: "文件或文件夹已不存在",
    errno.EROFS: "目标磁盘是只读的",
    errno.EIO: "磁盘读写出错",
}


def _failure_reason(error):
    if isinstance(error, ValueError):
        return str(error)
    if isinstance(error, sqlite3.Error):
        return "保存记录时出错：" + str(error)
    return _OS_REASONS.get(error.errno, error.strerror or str(error))


_LOG = logging.getLogger(__name__)


def _tables(db):
    return {row[0] for row in db.execute("SELECT name FROM sqlite_schema WHERE type='table'")}


def _destination(root, path, sha, reserved):
    relative = path.as_posix()
    key = relative.casefold() if os.name == "nt" or re.match(r"^/mnt/[a-z]/", str(root)) else relative
    if key in reserved:
        return "conflict", key
    full_path = checked_path(root, relative)
    if not full_path.exists():
        if any(parent.exists() and not parent.is_dir() for parent in full_path.parents if parent.is_relative_to(root)):
            return "conflict", key
        return "copy", key
    return ("reuse" if _matches(full_path, sha) else "conflict"), key


def _columns(db, table):
    return [row[1] for row in db.execute(f"PRAGMA main.table_info({table})")]


def _compare_manual(db, tables, from_id, to_id, sha):
    count = 0
    for table in tables.intersection(MANUAL_TABLES):
        columns = ", ".join(col for col in _columns(db, table) if col not in {
            "source_id", "sha256", "id", "created_at", "updated_at", "revision",
        })
        rows = dict((row[0], tuple(row)[1:]) for row in db.execute(
            f"SELECT source_id, {columns} FROM {table} WHERE sha256=? AND source_id IN (?,?)",
            (sha, from_id, to_id),
        ))
        count += len(rows) == 2 and rows[from_id] != rows[to_id]
    return count


def _carry_counts(db, tables, source_id, sha, asset):
    present = set()
    for table in tables.intersection(set().union(*CARRY_GROUPS.values())):
        if db.execute(f"SELECT 1 FROM {table} WHERE source_id=? AND sha256=? LIMIT 1", (source_id, sha)).fetchone():
            present.add(table)
    counts = {name: int(bool(present & members)) for name, members in CARRY_GROUPS.items()}
    if "specialized_analysis" in present:
        counts["ocr"] |= int(db.execute("""
            SELECT 1 FROM specialized_analysis WHERE source_id=? AND sha256=? AND analysis_kind='text_safety_ocr'
            AND status='succeeded' LIMIT 1
        """, (source_id, sha)).fetchone() is not None)
    counts["analysis"] |= int(asset["classification_status"] == "classified")
    counts["livePhotos"] = int(db.execute("""
        SELECT 1 FROM live_photo_pairs WHERE source_id=? AND (photo_sha256=? OR video_sha256=?) LIMIT 1
    """, (source_id, sha, sha)).fetchone() is not None)
    return counts


class LibraryTransfers:
    def __init__(self, store, trash, registry=None):
        self.store = store
        self.trash = trash
        self.registry = registry

    def plan(self, from_id, to_id, shas, *, from_scope="", to_scope="", new_folder=False,
             placement="keep", conflict_mode="skip", template_id=None, threshold=None, scores=None):
        if placement not in ("keep", "flat") or conflict_mode not in ("skip", "suffix"):
            raise ValueError("请选择文件放置方式和同名文件处理方式")
        origin, scope, _ = self.registry.resolve(from_id, from_scope)
        target, target_scope, _ = self.registry.resolve(to_id, "", records_only=True)
        from_id = origin["id"]
        if target["id"] == from_id or target["id"] != to_id or target_scope:
            raise ValueError("请选择另一个已注册的图库")
        root = Path(target["linux_root"])
        if overlaps(root, Path(origin["linux_root"])):
            raise ValueError("目标图库不能和来源图库使用重叠的目录")
        parts = scope_parts(to_scope)
        if new_folder:
            if len(parts) != 1:
                raise ValueError("请输入一个子文件夹名称")
            checked_path(resolve_directory(root), to_scope)
            if (root / to_scope).exists():
                resolve_directory(root, to_scope)
        else:
            resolve_directory(root, to_scope)
        if not shas:
            raise ValueError("当前目录没有要移动的图片")
        transfer = uuid4().hex
        with closing(self.store.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if template_id is not None and not db.execute(
                "SELECT 1 FROM pattern_templates WHERE id=? AND source_id=?", (template_id, from_id),
            ).fetchone():
                raise ValueError("当前图库里没有这个模板")
            paths = {}
            for row in db.execute("""
                SELECT a.* FROM assets a
                WHERE a.source_id=? AND a.state='active'
                  AND a.sha256 IN (SELECT value FROM json_each(?))
                ORDER BY a.relative_path
            """, (from_id, json.dumps(list(dict.fromkeys(shas))))):
                if not scope or row["relative_path"].startswith(scope + "/"):
                    paths.setdefault(row["sha256"], []).append(row)
            tables = _tables(db)
            reserved = set()
            items = []
            for sha in dict.fromkeys(shas):
                matches = paths.get(sha, ())
                asset = matches[0] if matches else None
                if asset is None:
                    raise ValueError("有选中的图片已离开当前目录，请刷新后重新预览")
                original = Path(asset["relative_path"])
                target_path = Path(to_scope) / (original.name if placement == "flat" else original)
                action, key = _destination(root, target_path, sha, reserved)
                if action == "conflict" and conflict_mode == "suffix":
                    target_path = target_path.with_name(f"{target_path.stem}-{sha[:8]}{target_path.suffix}")
                    action, key = _destination(root, target_path, sha, reserved)
                if action != "conflict":
                    reserved.add(key)
                items.append((transfer, sha, original.as_posix(), target_path.as_posix(), action,
                              (scores or {}).get(sha), len(matches) - 1,
                              _compare_manual(db, tables, from_id, to_id, sha),
                              json.dumps(_carry_counts(db, tables, from_id, sha, asset))))
            db.execute("""
                INSERT INTO library_transfers(id, from_source_id, from_scope, to_source_id, to_scope,
                    placement, conflict_mode, template_id, threshold, created_at, status)
                VALUES(?,?,?,?,?,?,?,?,?,?,'planned')
            """, (transfer, from_id, scope, to_id, to_scope, placement, conflict_mode,
                  template_id, threshold, catalog.utc_now()))
            db.executemany("""
                INSERT INTO library_transfer_items(transfer_id, sha256, from_relative_path, to_relative_path,
                    target_action, score, duplicate_count, manual_conflicts, carry_counts_json, status)
                VALUES(?,?,?,?,?,?,?,?,?,'pending')
            """, items)
        return self.detail(transfer, from_id)

    def _batch(self, db, transfer, source_id):
        row = db.execute("SELECT * FROM library_transfers WHERE id=? AND from_source_id=?",
                         (transfer, source_id)).fetchone()
        if row is None:
            raise ValueError("当前图库里没有这批移动记录")
        return row

    def history(self, source_id):
        with closing(self.store.connect_readonly()) as db:
            return [dict(row) for row in db.execute("""
                SELECT t.id,t.from_scope,t.to_scope,t.created_at,t.status,
                       coalesce(n.name,s.linux_root) AS destination,
                       count(i.id) AS total, sum(i.status='done') AS moved,
                       sum(i.status='failed') AS failed, sum(i.status='reverted') AS reverted
                FROM library_transfers t
                JOIN library_transfer_items i ON i.transfer_id=t.id
                LEFT JOIN sources s ON s.id=t.to_source_id
                LEFT JOIN library_aliases n ON n.source_id=t.to_source_id
                WHERE t.from_source_id=? AND t.status<>'planned'
                GROUP BY t.id ORDER BY t.created_at DESC LIMIT 50
            """, (source_id,))]

    def detail(self, transfer, source_id):
        with closing(self.store.connect_readonly()) as db:
            batch = dict(self._batch(db, transfer, source_id))
            items = [dict(row) for row in db.execute(
                "SELECT * FROM library_transfer_items WHERE transfer_id=? ORDER BY id", (transfer,),
            )]
        actions, counts, states = Counter(), Counter(), Counter()
        for item in items:
            item["carryCounts"] = json.loads(item.pop("carry_counts_json"))
            item.pop("publish_ready")
            actions[item["target_action"]] += 1
            states[item["status"]] += 1
            if item["target_action"] != "conflict":
                counts.update(item["carryCounts"])
        return {**batch, "items": items, "actions": dict(actions), "states": dict(states),
                "carryCounts": dict(counts), "duplicates": sum(item["duplicate_count"] for item in items
                                                              if item["target_action"] != "conflict"),
                "manualConflicts": sum(item["manual_conflicts"] for item in items
                                       if item["target_action"] != "conflict")}

    def _roots(self, db, batch):
        ids = (batch["from_source_id"], batch["to_source_id"])
        rows = {row["id"]: (Path(row["linux_root"]), row["name"]) for row in db.execute("""
            SELECT s.id, s.linux_root, n.name FROM sources s LEFT JOIN library_aliases n ON n.source_id=s.id
            WHERE s.id IN (?,?)
        """, ids)}
        if len(rows) != 2:
            raise ValueError("来源或目标图库已移除")
        origin, target = (resolve_directory(rows[source_id][0]) for source_id in ids)
        return origin, target, rows[ids[1]][1] or target.name

    @staticmethod
    def _staging(destination, item):
        return destination.with_name(f".image-library-transfer-{item['transfer_id']}-{item['id']}")

    def _place(self, db, item, origin, target):
        sha = item["sha256"]
        stage = self._staging(target, item)
        if target.exists():
            if not _matches(target, sha):
                raise ValueError(_CONFLICT)
            if item["publish_ready"] and (not stage.exists() or stage.samefile(target)):
                return "copy"
            return "reuse"
        original = checked_path(origin, item["from_relative_path"])
        target.parent.mkdir(parents=True, exist_ok=True)
        if not stage.exists():
            _publish_verified(original, stage, sha)
        if not item["publish_ready"]:
            with db:
                db.execute("UPDATE library_transfer_items SET publish_ready=1 WHERE id=?", (item["id"],))
        try:
            _rename_noreplace(stage, target)
        except FileExistsError:
            if _matches(target, sha):
                return "reuse"
            raise ValueError(_CONFLICT) from None
        except OSError as error:
            if error.errno not in (errno.EINVAL, errno.ENOSYS, errno.EOPNOTSUPP):
                raise
            try:
                os.link(stage, target)
            except FileExistsError:
                if _matches(target, sha):
                    return "reuse"
                raise ValueError(_CONFLICT) from None
        return "copy"

    @staticmethod
    def _register(db, batch, item, path):
        from_id, to_id = batch["from_source_id"], batch["to_source_id"]
        sha = item["sha256"]
        original = db.execute("SELECT * FROM assets WHERE source_id=? AND relative_path=? AND sha256=?",
                              (from_id, item["from_relative_path"], sha)).fetchone()
        if original is None or original["state"] != "active":
            raise ValueError("来源图片已离开原目录，请刷新后重新预览")
        existing = db.execute("SELECT * FROM assets WHERE source_id=? AND relative_path=?",
                              (to_id, item["to_relative_path"])).fetchone()
        if existing and existing["state"] == "trashed":
            raise ValueError("目标位置还有回收站记录，请在回收站处理后重新预览")
        stat = path.stat()
        now = catalog.utc_now()
        run_id = catalog.latest_asset_run(db, to_id, now)
        if existing and existing["sha256"] != sha:
            db.execute("DELETE FROM assets WHERE id=?", (existing["id"],))
            existing = None
        if existing:
            asset_id = existing["id"]
            db.execute("""
                UPDATE assets SET size_bytes=?, mtime_ns=?, state='active', last_seen_at=?, last_seen_run_id=?
                WHERE id=?
            """, (stat.st_size, stat.st_mtime_ns, now, run_id, asset_id))
        else:
            asset_id = catalog.insert_asset(db, to_id, item["to_relative_path"], sha,
                                            stat.st_size, stat.st_mtime_ns, now, run_id)
        if not existing or existing["classification_status"] == "pending":
            columns = [column for column in _columns(db, "assets") if column not in _ASSET_IDENTITY]
            db.execute(f"UPDATE assets SET {', '.join(column + '=?' for column in columns)} WHERE id=?",
                       (*[original[column] for column in columns], asset_id))

    @staticmethod
    def _copy_ocr(db, batch, item, from_root, to_root):
        from_id, to_id = batch["from_source_id"], batch["to_source_id"]
        sha = item["sha256"]
        # Older revisions can point at a previous library root. Only one sidecar
        # fits the destination path, so take the latest verified revision.
        copied = missing = False
        for row in db.execute("""
            SELECT * FROM specialized_analysis WHERE source_id=? AND sha256=? AND analysis_kind='text_safety_ocr'
            ORDER BY analyzed_at DESC, id DESC
        """, (from_id, sha)).fetchall():
            existing = db.execute("""
                SELECT result_json FROM specialized_analysis
                WHERE source_id=? AND sha256=? AND analysis_kind='text_safety_ocr'
                  AND model_id=? AND model_revision=? AND preprocessing_version=?
            """, (to_id, sha, *(row[key] for key in _ANALYSIS_KEY))).fetchone()
            if existing:
                if (json.loads(existing[0] or "{}").get("ocrSidecar") or {}).get("relativePath"):
                    copied = True
                continue
            data = dict(row)
            data.pop("id")
            data["source_id"] = to_id
            if data["result_json"]:
                result = json.loads(data["result_json"])
                info = result.get("ocrSidecar")
                if info and info.get("relativePath"):
                    if copied:
                        continue
                    original = checked_path(Path(str(from_root) + ".ocr"), info["relativePath"])
                    if not original.is_file():
                        missing = True
                        continue
                    payload = original.read_bytes()
                    if json.loads(payload).get("sha256") != sha:
                        missing = True
                        continue
                    relative = sidecar_relative_path(item["to_relative_path"])
                    destination = checked_path(Path(str(to_root) + ".ocr"), relative)
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    _publish_verified(original, destination, hashlib.sha256(payload).hexdigest())
                    copied = True
                    info["relativePath"] = relative
                    data["result_json"] = json.dumps(result, ensure_ascii=False)
            db.execute(f"INSERT INTO specialized_analysis({', '.join(data)}) VALUES({', '.join('?' for _ in data)})",
                       tuple(data.values()))

        if missing and not copied:
            raise ValueError("未找到与原图匹配的文字识别附件，已保留来源文件")

    def _carry(self, db, batch, item, from_root, to_root):
        sha = item["sha256"]
        from_id, to_id = batch["from_source_id"], batch["to_source_id"]
        tables = _tables(db)
        conflicts = _compare_manual(db, tables, from_id, to_id, sha)
        for table in CONTENT_TABLES:
            if table not in tables:
                continue
            columns = ", ".join(column for column in _columns(db, table) if column not in ("id", "source_id"))
            db.execute(f"""
                INSERT INTO {table}(source_id, {columns})
                SELECT ?, {columns} FROM {table} WHERE source_id=? AND sha256=?
                ON CONFLICT DO NOTHING
            """, (to_id, from_id, sha))
        reuse_analysis(db, to_id, [sha], from_source_id=from_id)
        self._copy_ocr(db, batch, item, from_root, to_root)
        db.execute("UPDATE library_transfer_items SET manual_conflicts=? WHERE id=?", (conflicts, item["id"]))

    def _advance(self, db, batch, item, from_root, to_root, to_name):
        state, item_id = item["status"], item["id"]
        from_id, sha = batch["from_source_id"], item["sha256"]
        path = checked_path(to_root, item["to_relative_path"])
        if state == "pending":
            if item["target_action"] == "conflict":
                raise ValueError(_CONFLICT)
            action = self._place(db, item, from_root, path)
            with db:
                db.execute("UPDATE library_transfer_items SET status='placed', target_action=? WHERE id=?",
                           (action, item_id))
            return
        if state == "placed":
            self._staging(path, item).unlink(missing_ok=True)
            if not _matches(path, sha):
                raise ValueError("目标文件缺失或内容已变化，请检查目标目录")
            with db:
                # Publish the target in the catalog together with its privacy decisions.
                self._register(db, batch, item, path)
                self._carry(db, batch, item, from_root, to_root)
                db.execute("UPDATE library_transfer_items SET status='carried' WHERE id=?", (item_id,))
            return
        if state == "registered":
            with db:
                self._carry(db, batch, item, from_root, to_root)
                db.execute("UPDATE library_transfer_items SET status='carried' WHERE id=?", (item_id,))
            return
        if state == "carried":
            if not _matches(path, sha):
                raise ValueError("目标文件缺失或内容已变化，来源文件已保留")
            trash_batch = f"{item['transfer_id']}-{item_id}"
            with db:
                db.execute("UPDATE library_transfer_items SET trash_batch_id=? WHERE id=?", (trash_batch, item_id))
            label = " / ".join(filter(None, (to_name, batch["to_scope"])))
            result = self.trash.move(from_id, [sha], f"已移到 {label}", batch=trash_batch, scope=batch["from_scope"])
            if result["errors"]:
                raise ValueError("部分原件未能移进回收站，请在操作历史里查看并撤回这项移动")
            with db:
                db.execute("UPDATE library_transfer_items SET status='removed' WHERE id=?", (item_id,))
            return
        if state == "removed":
            with db:
                if not db.execute("SELECT 1 FROM assets WHERE source_id=? AND sha256=? AND state='active'",
                                  (from_id, sha)).fetchone():
                    db.execute("INSERT INTO transferred_contents VALUES (?,?,?)",
                               (from_id, sha, batch["id"]))
                db.execute("UPDATE library_transfer_items SET status='done' WHERE id=?", (item_id,))

    def run(self, transfer, source_id, *, should_stop=lambda: False, progress=lambda *_: None, scope=None, retry_failed=False):
        with closing(self.store.connect()) as db:
            batch = self._batch(db, transfer, source_id)
            if scope is not None and scope != batch["from_scope"]:
                raise ValueError("请从当时发起移动的目录继续")
            if batch["status"] == "reverted" or (batch["status"] == "done" and not retry_failed):
                return self.detail(transfer, source_id)
            from_root, to_root, to_name = self._roots(db, batch)
            with db:
                if retry_failed:
                    # Re-enter through _place to verify existing copies and preserve undo ownership.
                    # Never restart entries that may already have moved a source file.
                    db.execute("""UPDATE library_transfer_items SET status='pending', error=NULL
                                  WHERE transfer_id=? AND status='failed' AND target_action<>'conflict'
                                  AND trash_batch_id IS NULL""", (transfer,))
                db.execute("UPDATE library_transfers SET status='running' WHERE id=?", (transfer,))
            items = db.execute("SELECT id,status FROM library_transfer_items WHERE transfer_id=? ORDER BY id",
                               (transfer,)).fetchall()
            completed = sum(item["status"] in _TERMINAL_ITEMS for item in items)
            for slot in items:
                if slot["status"] in _TERMINAL_ITEMS:
                    continue
                if should_stop():
                    break
                while True:
                    item = db.execute("SELECT * FROM library_transfer_items WHERE id=?", (slot["id"],)).fetchone()
                    if item["status"] in _TERMINAL_ITEMS:
                        break
                    try:
                        self._advance(db, batch, item, from_root, to_root, to_name)
                    except (OSError, ValueError, sqlite3.IntegrityError) as error:
                        message = Path(item["from_relative_path"]).name + "：" + _failure_reason(error)
                        _LOG.warning("移动 %s 失败", item["from_relative_path"], exc_info=error)
                        with db:
                            db.execute("UPDATE library_transfer_items SET status='failed',error=? WHERE id=?",
                                       (message, item["id"]))
                        break
                completed += 1
                progress(completed, len(items))
            with db:
                db.execute("UPDATE library_transfers SET status=? WHERE id=?",
                           ("done" if completed == len(items) else "stopped", transfer))
        return self.detail(transfer, source_id)

    def _restore_source(self, db, batch, item, target, from_root):
        from_id, sha = batch["from_source_id"], item["sha256"]
        entries = db.execute("""
            SELECT id, state, original_relative_path FROM trash_items WHERE source_id=? AND batch_id=? ORDER BY id
        """, (from_id, item["trash_batch_id"])).fetchall()
        # Complete any journaled file operation before attempting to reverse it.
        if any(row["state"] in ("moving", "restoring", "emptying") for row in entries):
            result = self.trash.recover(from_id, batch=item["trash_batch_id"])
            if result["errors"]:
                raise ValueError("回收站还有需要处理的文件，请先到回收站检查")
            entries = db.execute("""
                SELECT id, state, original_relative_path FROM trash_items WHERE source_id=? AND batch_id=? ORDER BY id
            """, (from_id, item["trash_batch_id"])).fetchall()
        trashed = [row["id"] for row in entries if row["state"] == "trashed"]
        for offset in range(0, len(trashed), 1000):
            result = self.trash.change(from_id, trashed[offset:offset + 1000], "restoring")
            if result["errors"]:
                raise ValueError("有原件无法恢复，请检查回收站和原来的文件夹")
        for row in entries:
            if row["state"] != "emptied":
                continue
            relative = row["original_relative_path"]
            original = checked_path(from_root, relative)
            existing = db.execute("SELECT * FROM assets WHERE source_id=? AND relative_path=?",
                                  (from_id, relative)).fetchone()
            if existing and existing["sha256"] != sha:
                raise ValueError("原位置已被另一张图片占用，请先挪开它")
            if not _matches(original, sha):
                if original.exists():
                    raise ValueError("原位置已有不同文件，请先挪开它")
                original.parent.mkdir(parents=True, exist_ok=True)
                _publish_verified(target, original, sha)
            stat = original.stat()
            now = catalog.utc_now()
            with db:
                run_id = catalog.latest_asset_run(db, from_id, now)
                if existing:
                    db.execute("""
                        UPDATE assets SET size_bytes=?,mtime_ns=?,last_seen_at=?,last_seen_run_id=?,state='active'
                        WHERE id=?
                    """, (stat.st_size, stat.st_mtime_ns, now, run_id, existing["id"]))
                else:
                    catalog.insert_asset(db, from_id, relative, sha, stat.st_size, stat.st_mtime_ns, now, run_id)
                db.execute("UPDATE trash_items SET state='restored', updated_at=? WHERE id=?", (now, row["id"]))

        # A restored journal entry does not guarantee the file is still there.
        return {row["original_relative_path"] for row in entries} or {item["from_relative_path"]}

    def revert(self, transfer, source_id, item_id=None):
        with closing(self.store.connect()) as db:
            batch = self._batch(db, transfer, source_id)
            if batch["status"] == "planned":
                raise ValueError("这批图片还没有开始移动")
            if batch["status"] == "running":
                raise ValueError("请先停止这批移动")
            from_root, to_root, _ = self._roots(db, batch)
            items = db.execute("""
                SELECT * FROM library_transfer_items WHERE transfer_id=? AND (? IS NULL OR id=?) ORDER BY id
            """, (transfer, item_id, item_id)).fetchall()
            if not items:
                raise ValueError("这批移动里找不到该条记录")
            for item in items:
                if item["status"] == "reverted":
                    continue
                sha = item["sha256"]
                target = checked_path(to_root, item["to_relative_path"])
                originals = self._restore_source(db, batch, item, target, from_root)
                with db:
                    stage = self._staging(target, item)
                    owned_copy = item["target_action"] == "copy" and item["publish_ready"] and (
                        not stage.exists() or (target.exists() and stage.samefile(target))
                    )
                    if (owned_copy and target.exists()) or (item["target_action"] == "copy" and stage.exists()):
                        for relative in originals:
                            if not _matches(checked_path(from_root, relative), sha):
                                raise ValueError("原位置的文件缺失或已变化，已保留目标副本，请检查后再撤回")
                    if owned_copy and target.exists():
                        if not _matches(target, sha):
                            raise ValueError("目标文件已被替换，请检查目标目录后再撤回")
                        target.unlink()
                    if owned_copy:
                        db.execute("DELETE FROM assets WHERE source_id=? AND relative_path=? AND sha256=?",
                                   (batch["to_source_id"], item["to_relative_path"], sha))
                    if item["target_action"] == "copy":
                        stage.unlink(missing_ok=True)
                    db.execute("DELETE FROM transferred_contents WHERE from_source_id=? AND sha256=? AND transfer_id=?",
                               (source_id, sha, transfer))
                    db.execute("UPDATE library_transfer_items SET status='reverted',error=NULL WHERE id=?", (item["id"],))
            with db:
                if not db.execute("SELECT 1 FROM library_transfer_items WHERE transfer_id=? AND status<>'reverted'",
                                  (transfer,)).fetchone():
                    db.execute("UPDATE library_transfers SET status='reverted' WHERE id=?", (transfer,))
        return self.detail(transfer, source_id)


class WorkerStore:
    def __init__(self, database):
        self.database_path = Path(database).expanduser().resolve()

    def connect(self):
        db = sqlite3.connect(self.database_path.as_uri() + "?mode=rw", uri=True, timeout=30)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        return db

    def connect_readonly(self):
        db = sqlite3.connect(self.database_path.as_uri() + "?mode=ro", uri=True, timeout=30)
        db.row_factory = sqlite3.Row
        return db


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", required=True)
    parser.add_argument("--trash-root", required=True)
    parser.add_argument("--transfer", required=True)
    parser.add_argument("--item", type=int)
    parser.add_argument("--retry-failed", action="store_true")
    parser.add_argument("--revert", action="store_true")
    args = parser.parse_args()
    source = int(os.environ["IMAGE_LIBRARY_REVIEW_SOURCE_ID"])
    scope = os.environ.get("IMAGE_LIBRARY_REVIEW_SUB_SCOPE", "")
    stop = False

    def request_stop(_signum, _frame):
        nonlocal stop
        stop = True

    if not args.revert:
        for sig in (signal.SIGINT, signal.SIGTERM):
            signal.signal(sig, request_stop)
    store = WorkerStore(args.database)
    engine = LibraryTransfers(store, ProjectTrash(store, args.trash_root))
    try:
        if args.revert:
            result = engine.revert(args.transfer, source, args.item)
        else:
            result = engine.run(args.transfer, source, should_stop=lambda: stop, scope=scope, retry_failed=args.retry_failed,
                                progress=lambda completed, total: print(f"已完成 [{completed} / {total}]", flush=True))
    except ValueError as error:
        print(str(error), flush=True)
        return 1
    states = result["states"]
    if args.revert:
        print(f"已撤回 {states.get('reverted', 0)} 项", flush=True)
    else:
        moved, failed = states.get("done", 0), states.get("failed", 0)
        timing_events.progress(moved + failed, written=moved, failed=failed)
        print(f"已移动 {moved} 项 · 失败 {failed} 项", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
