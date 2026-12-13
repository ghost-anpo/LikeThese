"""SQLite projections over a library directory and its descendants."""

import re
import sqlite3



_MUTATION = re.compile(
    r"^(\s*(?:INSERT(?:\s+OR\s+\w+)?\s+INTO|REPLACE\s+INTO|"
    r"UPDATE(?:\s+OR\s+\w+)?|DELETE\s+FROM)\s+)([a-z_][a-z_0-9]*)\b(?!\s*\.)",
    re.IGNORECASE,
)
_PATHS = {"assets": "relative_path", "archive_items": "original_relative_path",
          "trash_items": "original_relative_path"}


class ScopeViolation(ValueError):
    """A scoped operation tried to mutate a row outside its boundary."""


def _translate(error):
    if str(error) == "数据超出当前子作用域":
        raise ScopeViolation(str(error)) from error


class ScopeConnection(sqlite3.Connection):
    scoped_tables = frozenset()

    def _write_to_main(self, sql):
        match = _MUTATION.match(sql)
        if match and match[2].lower() in self.scoped_tables:
            sql = sql[:match.start(2)] + "main." + sql[match.start(2):]
        if self.scoped_tables:
            # TEMP views have no named indexes. SQLite can still use the main
            # table's indexes after flattening these projections.
            sql = re.sub(r"\s+INDEXED\s+BY\s+[a-z_][a-z_0-9]*", "", sql, flags=re.IGNORECASE)
        return sql

    def execute(self, sql, parameters=()):
        try:
            return super().execute(self._write_to_main(sql), parameters)
        except sqlite3.IntegrityError as error:
            _translate(error)
            raise

    def executemany(self, sql, parameters):
        try:
            return super().executemany(self._write_to_main(sql), parameters)
        except sqlite3.IntegrityError as error:
            _translate(error)
            raise


def shared_sha_sql(scope, source, sha):
    """A source-wide SHA result would also affect an active path outside this node."""
    if not scope:
        return "0"
    from library_registry import paths_below

    low, high = ("'" + value.replace("'", "''") + "'" for value in paths_below(scope))
    return (
        f"EXISTS (SELECT 1 FROM main.assets other WHERE other.source_id={source}"
        f" AND other.sha256={sha} AND other.state='active'"
        f" AND NOT (other.relative_path COLLATE BINARY >= {low}"
        f" AND other.relative_path COLLATE BINARY < {high}))"
    )


def restrict(db, source_id, scope, *, writable=False):
    """Keep legacy SQL joins/CTEs on scope-filtered TEMP views.

    Mutations of those tables still target the catalog so UPSERT works. Per-row
    TEMP triggers reject out-of-scope mutations within the same transaction.
    Globals used for filesystem safety can be queried explicitly in main.
    """
    from library_registry import paths_below

    low, high = db.execute("SELECT quote(?), quote(?)", paths_below(scope)).fetchone()
    source_id = int(source_id)

    def path_test(column):
        return f"{column} COLLATE BINARY >= {low} AND {column} COLLATE BINARY < {high}"

    def has_sha(column):
        return f"EXISTS (SELECT 1 FROM assets scoped_asset WHERE scoped_asset.sha256={column})"

    def condition(table, columns, alias, *, write=False):
        field = lambda name: f"{alias}.{name}"
        if table in _PATHS:
            extra = path_test(field(_PATHS[table]))
        elif table == "face_clusters":
            extra = f"EXISTS (SELECT 1 FROM face_detections f WHERE f.cluster_id={field('id')})"
            if write:
                extra += (
                    f" AND NOT EXISTS (SELECT 1 FROM main.face_detections f WHERE f.cluster_id={field('id')}"
                    " AND NOT EXISTS (SELECT 1 FROM face_detections scoped_face WHERE scoped_face.id=f.id))"
                )
        elif table == "archive_batches":
            extra = f"EXISTS (SELECT 1 FROM archive_items i WHERE i.batch_id={field('id')})"
        elif table == "archive_history":
            extra = f"EXISTS (SELECT 1 FROM archive_items i WHERE i.id={field('item_id')})"
        elif table == "ignored_contents":
            return f"EXISTS (SELECT 1 FROM archive_items i WHERE i.batch_id={field('batch_id')} AND i.sha256={field('sha256')})"
        elif table == "manual_privacy_undo_entries":
            return f"EXISTS (SELECT 1 FROM manual_privacy_history h WHERE h.id={field('history_id')})"
        elif table == "live_photo_pairs":
            extra = f"{has_sha(field('photo_sha256'))} AND {has_sha(field('video_sha256'))}"
            if write:
                for key in ("photo_sha256", "video_sha256"):
                    extra += " AND NOT " + shared_sha_sql(scope, source_id, field(key))
        elif "source_id" in columns and "sha256" in columns:
            extra = has_sha(field("sha256"))
            if write:
                extra += " AND NOT " + shared_sha_sql(scope, source_id, field("sha256"))
        elif table == "smart_collections" and "sub_scope" in columns:
            extra = f"{field('sub_scope')} || '/' = {low}"
        elif table in {"smart_collections", "scan_runs"}:
            extra = "0"
        else:
            return None
        return f"{field('source_id')}={source_id} AND ({extra})"

    tables = {}
    for (table,) in db.execute("SELECT name FROM main.sqlite_schema WHERE type='table'"):
        if not re.fullmatch(r"[a-z_][a-z_0-9]*", table):
            continue
        columns = {row[1] for row in db.execute(f"PRAGMA main.table_info({table})")}
        predicate = condition(table, columns, "row")
        if predicate is None:
            continue
        db.execute(f"CREATE TEMP VIEW {table} AS SELECT row.* FROM main.{table} AS row WHERE {predicate}")
        tables[table] = columns
    if writable:
        for table, columns in tables.items():
            for operation, rows in (("INSERT", ("NEW",)), ("UPDATE", ("OLD", "NEW")), ("DELETE", ("OLD",))):
                allowed = " AND ".join(condition(table, columns, row, write=True) for row in rows)
                db.execute(f"""CREATE TEMP TRIGGER scope_{operation}_{table}
                    BEFORE {operation} ON main.{table}
                    WHEN ({allowed}) IS NOT TRUE
                    BEGIN SELECT RAISE(ABORT, '数据超出当前子作用域'); END""")
    db.scoped_tables = frozenset(tables)
    db.sub_scope = scope
    return db


def worker_connection(path, *, readonly=False, timeout=30, check_same_thread=True):
    """Open the configured catalog under the subprocess's review scope."""
    import os
    from pathlib import Path

    path = Path(path).expanduser().resolve()
    mode = "ro" if readonly else "rw"
    db = sqlite3.connect(path.as_uri() + "?mode=" + mode, uri=True, timeout=timeout,
                         check_same_thread=check_same_thread, factory=ScopeConnection)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    scope = os.environ.get("IMAGE_LIBRARY_REVIEW_SUB_SCOPE")
    target_catalog = os.environ.get("IMAGE_LIBRARY_REVIEW_CATALOG")
    if target_catalog and path == Path(target_catalog).expanduser().resolve():
        from library_registry import resolve_directory

        try:
            source = db.execute("SELECT id,linux_root FROM sources WHERE id=? AND identity=?", (
                int(os.environ["IMAGE_LIBRARY_REVIEW_SOURCE_ID"]), os.environ["IMAGE_LIBRARY_REVIEW_IDENTITY"],
            )).fetchone()
            if source is None:
                raise ValueError("任务的图库已移除")
            directory = resolve_directory(source["linux_root"], scope or "")
            expected = os.environ.get("IMAGE_LIBRARY_REVIEW_TARGET")
            if expected and str(directory) != expected:
                raise ValueError("任务目标目录已改变")
            if scope:
                restrict(db, source["id"], scope, writable=not readonly)
        except BaseException:
            db.close()
            raise
    return db
