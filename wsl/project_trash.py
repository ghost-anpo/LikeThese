"""Reversible project-local file moves with an SQLite operation journal."""

from contextlib import closing
import ctypes
import errno
import hashlib
import os
from pathlib import Path
import re
import shutil
import sqlite3
import sys
import uuid

import catalog
from library_registry import local_path, overlaps


def _empty_snapshot(rows):
    # Both queries use descending IDs. Bind confirmation to the actual moves,
    # including their batch, even when the number of files hasn't changed.
    digest = hashlib.sha256()
    for row in rows:
        if row["state"] == "trashed":
            digest.update(f"{row['id']}:{row['batchId']}\n".encode())
    return digest.hexdigest()


def selected_hashes(body, *, limit=1000):
    values = body.get("sha256s", [body.get("sha256")])
    if not isinstance(values, list) or not 1 <= len(values) <= limit or not all(
        isinstance(sha, str) and re.fullmatch(r"[a-f0-9]{64}", sha) for sha in values
    ):
        raise ValueError(f"请选择 1–{limit} 个有效的 SHA-256")
    return list(dict.fromkeys(values))


def checked_path(root, relative):
    path = root / relative
    if Path(relative).is_absolute() or not path.is_relative_to(root) or path == root or path.resolve() != path:
        raise ValueError("文件路径超出管理目录，或经过符号链接")
    return path


def _matches(path, sha):
    return path.is_file() and not path.is_symlink() and catalog.hash_file(path) == sha


def _rename_noreplace(source, target):
    if os.name == "nt":
        os.rename(source, target)
        return
    libc = ctypes.CDLL(None, use_errno=True)
    if sys.platform == "darwin":
        rename_excl = 0x00000004
        result = libc.renamex_np(os.fsencode(source), os.fsencode(target), rename_excl)
    else:
        result = libc.renameat2(-100, os.fsencode(source), -100, os.fsencode(target), 1)
    if result:
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code), str(target))


def _stage_path(target, operation_id):
    return target.with_name(f".image-library-transfer-{operation_id}")


def _transfer(source, target, sha, operation_id):
    if not _matches(source, sha):
        raise ValueError("文件缺失或内容已变化，请重新扫描图库")
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        _rename_noreplace(source, target)
        return
    except OSError as error:
        if getattr(error, "winerror", None) != 17 and error.errno not in (
            errno.EXDEV, errno.EINVAL, errno.ENOSYS, errno.EOPNOTSUPP,
        ):
            raise
    # Publish a complete copy by linking it into place on the destination
    # filesystem. The retained link proves ownership if the move is interrupted.
    staged = _stage_path(target, operation_id)
    if staged.exists() and not staged.is_symlink():
        staged.unlink()
    with staged.open("xb") as output, source.open("rb") as original:
        shutil.copyfileobj(original, output)
        output.flush()
        os.fsync(output.fileno())
    shutil.copystat(source, staged, follow_symlinks=False)
    if not _matches(staged, sha):
        raise ValueError("复制文件的 SHA-256 校验失败")
    os.link(staged, target)
    if not _matches(source, sha):
        raise ValueError("复制期间原文件已变化，已保留两份文件")
    source.unlink()
    staged.unlink()


class ProjectTrash:
    def __init__(self, store, default_root=None):
        self.store = store
        self.default_root = local_path(str(default_root or Path.home() / ".local/share/image-library/trash"))

    def root(self, db=None):
        if db is None:
            with closing(self.store.connect_readonly()) as connection:
                return self.root(connection)
        row = db.execute("SELECT value FROM project_preferences WHERE key='trashRoot'").fetchone()
        return Path(row[0]) if row else self.default_root

    def _validate_root(self, db, root):
        database_path = self.store.database_path
        if not root.is_absolute() or root.resolve() != root or database_path.is_relative_to(root) or overlaps(
            root, Path(__file__).resolve().parents[1],
        ):
            raise ValueError("回收站目录不能包含数据库，也不能与项目源码重叠")
        if any(overlaps(root, local_path(row[0])) for row in db.execute("SELECT linux_root FROM sources")):
            raise ValueError("回收站目录不能与任何已注册图库重叠")
        if root.exists() and not root.is_dir():
            raise ValueError("回收站路径须为目录")

    def configure(self, path):
        root = local_path(path)
        with closing(self.store.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            self._validate_root(db, root)
            root.mkdir(parents=True, exist_ok=True)
            db.execute("INSERT OR REPLACE INTO project_preferences VALUES ('trashRoot', ?)", (str(root),))
        return str(root)

    def list(self, source_id):
        with closing(self.store.connect_readonly()) as db:
            rows = db.execute("""
                SELECT id, batch_id AS batchId, sha256, original_relative_path AS relativePath,
                    size_bytes AS sizeBytes, reason, moved_at AS movedAt, state, error
                FROM trash_items WHERE source_id=? AND state NOT IN ('restored','emptied')
                ORDER BY id DESC
            """, (source_id,)).fetchall()
            return dict(path=str(self.root(db)), totalBytes=sum(row["sizeBytes"] for row in rows),
                        items=[dict(row) for row in rows], emptySnapshot=_empty_snapshot(rows))

    def move(self, source_id, shas, reason, *, allow_trashed=False, batch=None, scope="", expected_files=None, expected_paths=None):
        if batch is not None:
            with closing(self.store.connect()) as db:
                if db.execute("SELECT 1 FROM trash_items WHERE source_id=? AND batch_id=?",
                              (source_id, batch)).fetchone():
                    return self._finish(db, source_id, "moving", batch=batch, recovering=True)
        batch = batch or uuid.uuid4().hex
        now = catalog.utc_now()
        with closing(self.store.connect()) as db:
            with db:
                db.execute("BEGIN IMMEDIATE")
                root = self.root(db)
                self._validate_root(db, root)
                source = Path(db.execute("SELECT linux_root FROM sources WHERE id=?", (source_id,)).fetchone()[0])
                rows = db.execute(f"""
                    SELECT id, sha256, relative_path, size_bytes FROM assets
                    WHERE source_id=? AND state='active' AND sha256 IN ({','.join('?' for _ in shas)})
                    ORDER BY id
                """, (source_id, *shas)).fetchall()
                if scope:
                    rows = [row for row in rows if row["relative_path"].startswith(scope + "/")]
                if expected_paths is not None and {(row["sha256"], row["relative_path"]) for row in rows} != expected_paths:
                    raise ValueError("来源文件列表已变化，已保留来源，请重新预览")
                missing = set(shas) - {row["sha256"] for row in rows}
                if missing and allow_trashed:
                    missing.difference_update(sha for (sha,) in db.execute(
                        "SELECT sha256 FROM trash_items WHERE source_id=? AND state='trashed'", (source_id,),
                    ))
                if missing:
                    raise ValueError("所选内容没有可移入的活跃文件")
                # Check the actual file count in the same transaction that records the move.
                if expected_files is not None and len(rows) != expected_files:
                    return {"confirmFiles": len(rows)}
                entries = []
                for row in rows:
                    original = checked_path(source, row["relative_path"])
                    target = checked_path(root, f"{source_id}/{batch}/{row['relative_path']}")
                    if not _matches(original, row["sha256"]):
                        raise ValueError(f"文件缺失或内容已变化：{row['relative_path']}")
                    entries.append((batch, source_id, row["id"], row["sha256"], str(source),
                                    row["relative_path"], str(original), str(target), str(root),
                                    row["size_bytes"], reason, now, now))
                db.executemany("""
                    INSERT INTO trash_items (batch_id, source_id, asset_id, sha256, source_root,
                        original_relative_path, original_path, trash_path, trash_root, size_bytes,
                        reason, moved_at, updated_at, state)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'moving')
                """, entries)
            return self._finish(db, source_id, "moving", batch=batch)

    def change(self, source_id, ids, action, *, empty_snapshot=None):
        with closing(self.store.connect()) as db:
            with db:
                db.execute("BEGIN IMMEDIATE")
                if action == "emptying" and empty_snapshot is not None:
                    rows = db.execute("""
                        SELECT id, batch_id AS batchId, state FROM trash_items
                        WHERE source_id=? AND state='trashed' ORDER BY id DESC
                    """, (source_id,)).fetchall()
                    if _empty_snapshot(rows) != empty_snapshot:
                        raise ValueError("回收站内容已变化，未删除文件。请重新核对。")
                else:
                    if (not isinstance(ids, list) or not ids or len(ids) > 1000 or
                            any(type(item) is not int or item < 1 for item in ids)):
                        raise ValueError("请选择有效的回收站条目")
                    ids = list(dict.fromkeys(ids))
                    rows = db.execute(
                        f"SELECT id, state FROM trash_items WHERE source_id=? AND id IN ({','.join('?' for _ in ids)}) "
                        "AND state NOT IN ('restored','emptied')", (source_id, *ids),
                    ).fetchall()
                    if len(rows) != len(ids):
                        raise ValueError("回收站条目不存在")
                if any(row["state"] not in ("trashed", action) for row in rows):
                    raise ValueError("所选条目有待完成的操作，请先重试")
                ids = [row["id"] for row in rows]
                if action == "restoring":
                    for entry_id in ids:
                        row = db.execute("SELECT * FROM trash_items WHERE id=?", (entry_id,)).fetchone()
                        original = checked_path(Path(row["source_root"]), row["original_relative_path"])
                        if row["state"] == "trashed" and original.exists():
                            raise ValueError(f"原路径已被占用：{row['original_relative_path']}")
                db.executemany("UPDATE trash_items SET state=?, error=NULL WHERE id=?", [(action, item) for item in ids])
            return self._finish(db, source_id, action, ids=ids)

    def recover(self, source_id, *, batch=None):
        result = {"updated": 0, "errors": []}
        with closing(self.store.connect()) as db:
            for state in ("moving", "restoring", "emptying"):
                current = self._finish(db, source_id, state, batch=batch, recovering=True)
                result["updated"] += current["updated"]
                result["errors"].extend(current["errors"])
        return result

    def _finish(self, db, source_id, operation, *, batch=None, ids=None, recovering=False):
        rows = db.execute("""
            SELECT * FROM trash_items WHERE source_id=? AND state=? ORDER BY id
        """, (source_id, operation)).fetchall()
        selected = set(ids or [])
        completed, errors = [], []
        for row in rows:
            if (batch and row["batch_id"] != batch) or (ids is not None and row["id"] not in selected):
                continue
            try:
                with db:
                    db.execute("BEGIN IMMEDIATE")
                    if db.execute("SELECT state FROM trash_items WHERE id=?", (row["id"],)).fetchone()[0] != operation:
                        continue
                    self._complete_item(db, row, operation, recovering=recovering or bool(row["error"]))
                completed.append(row["id"])
            except (OSError, ValueError, sqlite3.Error) as error:
                with db:
                    db.execute("UPDATE trash_items SET error=? WHERE id=?", (str(error), row["id"]))
                errors.append({"id": row["id"], "error": str(error)})
        result = {"updated": len(completed), "errors": errors}
        if operation == "moving":
            result["trashIds"] = completed
        return result

    def _complete_item(self, db, row, operation, *, recovering):
        root = Path(row["source_root"])
        trash_root = Path(row["trash_root"])
        self._validate_root(db, trash_root)
        target = checked_path(trash_root, Path(row["trash_path"]).relative_to(trash_root))
        sha = row["sha256"]
        if operation == "emptying":
            if target.exists():
                if not _matches(target, sha):
                    raise ValueError("回收站文件内容已变化")
                target.unlink()
            db.execute("DELETE FROM assets WHERE source_id=? AND sha256=? AND relative_path=? AND state='trashed'",
                       (row["source_id"], sha, row["original_relative_path"]))
            state = "emptied"
        else:
            original = checked_path(root, row["original_relative_path"])
            incoming, outgoing = (original, target) if operation == "moving" else (target, original)
            operation_id = f"{row['batch_id']}-{row['id']}-{operation}"
            staged = _stage_path(outgoing, operation_id)
            if outgoing.exists():
                # The published staging link identifies an interrupted transfer.
                if not recovering or not _matches(outgoing, sha):
                    raise ValueError(f"目标路径已存在：{row['original_relative_path']}")
                if incoming.exists():
                    if not _matches(incoming, sha):
                        raise ValueError("待移动文件内容已变化")
                    if staged.is_symlink() or not staged.is_file() or not staged.samefile(outgoing):
                        raise ValueError("目标路径已被另一份文件占用")
                    incoming.unlink()
                if not staged.is_symlink() and staged.is_file() and staged.samefile(outgoing):
                    staged.unlink()
            else:
                if operation == "restoring" and db.execute("""
                    SELECT 1 FROM assets WHERE source_id=? AND relative_path=? AND
                    (state<>'trashed' OR sha256<>?)
                """, (row["source_id"], row["original_relative_path"], sha)).fetchone():
                    raise ValueError("原路径已被另一条图库记录占用")
                _transfer(incoming, outgoing, sha, operation_id)
            keys = (row["source_id"], row["original_relative_path"], sha)
            if operation == "moving":
                db.execute("UPDATE assets SET state='trashed' WHERE source_id=? AND relative_path=? AND sha256=?", keys)
                state = "trashed"
            else:
                updated = db.execute("""
                    UPDATE assets SET state='active' WHERE source_id=? AND relative_path=? AND sha256=? AND state='trashed'
                """, keys).rowcount
                if not updated:
                    self._restore_purged_asset(db, row, original)
                state = "restored"
        db.execute("UPDATE trash_items SET state=?, updated_at=?, error=NULL WHERE id=?",
                   (state, catalog.utc_now(), row["id"]))

    @staticmethod
    def _restore_purged_asset(db, row, original):
        now = catalog.utc_now()
        extension = original.suffix.lower()
        supported = extension in catalog.SUPPORTED_VISION_EXTENSIONS
        stat = original.stat()
        db.execute("""
            INSERT INTO assets(source_id, relative_path, sha256, state, size_bytes, mtime_ns,
                extension, media_kind, classifier_supported, first_seen_at, last_seen_at,
                last_seen_run_id, classification_status)
            VALUES (?, ?, ?, 'active', ?, ?, ?, ?, ?, ?, ?,
                (SELECT max(id) FROM scan_runs WHERE source_id=?), ?)
        """, (row["source_id"], row["original_relative_path"], row["sha256"], stat.st_size, stat.st_mtime_ns,
              extension, "image" if extension in catalog.IMAGE_EXTENSIONS else "other", int(supported),
              now, now, row["source_id"], "pending" if supported else "unsupported"))
