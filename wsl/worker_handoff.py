"""Publish closed SQLite result batches and merge them in the catalog process."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, closing, contextmanager
from pathlib import Path
import shutil
import sqlite3
import json
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Event, RLock, Timer

from library_scope import ScopeConnection, restrict, shared_sha_sql
from platform_compat import default_data_root, to_wsl_path


KEYS = {
    "specialized_analysis": ("source_id", "sha256", "analysis_kind", "model_id",
                             "model_revision", "preprocessing_version"),
    "asset_embeddings": ("source_id", "sha256", "model_id"),
    "zero_shot_prompt_cache": ("model_id", "prompt_key"),
    "asset_ocr_text": ("source_id", "sha256"),
    "asset_colors": ("source_id", "sha256"),
    "asset_color_spectrum": ("source_id", "sha256"),
    "ai_input_provenance": ("source_id", "sha256", "tool_id"),
    "face_detections": ("source_id", "sha256", "face_index"),
    "analysis_run_history": (),
}

TASKS = {
    "clipstral-index", "color-spectrum", "blue-eye-nsfw", "wd-tagger", "wd-tagger-one",
    "aesthetic-scan", "face-scan", "ocr-semantic-index",
    "text-scan", "text-scan-one", "text-pipeline-one", "marqo-nsfw", "marqo-one",
}


def snapshot(database, destination):
    with closing(sqlite3.connect(Path(database).as_uri() + "?mode=ro", uri=True, timeout=30)) as source:
        with closing(sqlite3.connect(destination)) as target:
            source.backup(target)
            target.execute("PRAGMA journal_mode=DELETE")


class ResultBatches:
    def __init__(self, source, directory, tables):
        self.directory = Path(directory)
        self.schemas = [
            source.execute("SELECT sql FROM main.sqlite_schema WHERE name=?", (table,)).fetchone()[0]
            for table in tables
        ]
        self.number = 0
        self.count = 0
        self.connection = None
        self.lock = RLock()
        self.timer = None
        self.timer_error = None

    def __enter__(self):
        return self

    def __exit__(self, exc_type, *_):
        self.close(publish=exc_type is None)

    @property
    def db(self):
        if self.connection is None:
            self.number += 1
            self.path = self.directory / f"batch-{self.number:06d}.sqlite"
            self.connection = sqlite3.connect(self.path, check_same_thread=False)
            for schema in self.schemas:
                self.connection.execute(schema)
            self.count = 0
            self.timer = Timer(30, self._publish_elapsed, args=(self.number,))
            self.timer.daemon = True
            self.timer.start()
        return self.connection

    @property
    def artifacts(self):
        self.db
        return self.path.with_suffix(".files")

    @contextmanager
    def writing(self):
        with self.lock:
            if self.timer_error:
                raise self.timer_error
            try:
                yield
            except BaseException:
                self.close(publish=False)
                raise
            self.item()

    def item(self, count=1):
        with self.lock:
            if self.connection is not None:
                self.count += count
                if self.count >= 64:
                    self.close(publish=True)

    def _publish_elapsed(self, number):
        with self.lock:
            if self.connection is not None and self.number == number:
                try:
                    self.close(publish=True)
                except (OSError, sqlite3.Error) as error:
                    self.timer_error = error

    def close(self, *, publish):
        with self.lock:
            if publish and self.timer_error:
                raise self.timer_error
            if self.connection is None:
                return
            publish = publish and not (self.directory / "stop").exists()
            self.timer.cancel()
            connection, self.connection = self.connection, None
            with closing(connection):
                if publish:
                    connection.commit()
            if publish:
                self.path.rename(self.path.with_suffix(".done"))


def merge_batch(database, batch, *, source_id=None, scope="", publish=None):
    with closing(sqlite3.connect(database, timeout=30, uri=True, factory=ScopeConnection)) as target:
        target.execute("PRAGMA foreign_keys=ON")
        if scope:
            restrict(target, source_id, scope, writable=True)
        target.execute("ATTACH DATABASE ? AS results", (batch.as_uri() + "?mode=ro",))
        with target:
            tables = {row[0] for row in target.execute(
                "SELECT name FROM results.sqlite_schema WHERE type='table'"
            )}
            for table, keys in KEYS.items():
                if table not in tables or table == "face_detections":
                    continue
                columns = [
                    row[1] for row in target.execute(f"PRAGMA results.table_info({table})")
                    if row[1] != "id"
                ]
                names = ", ".join(columns)
                predicates = ["1"]
                if table in {"asset_color_spectrum", "ai_input_provenance"}:
                    predicates.append(
                        "EXISTS (SELECT 1 FROM main.assets a WHERE a.source_id=r.source_id "
                        "AND a.sha256=r.sha256 AND a.state='active')"
                    )
                if scope and "sha256" in columns:
                    predicates.append(
                        f"r.source_id={int(source_id)} AND EXISTS "
                        "(SELECT 1 FROM temp.assets a WHERE a.sha256=r.sha256) AND NOT "
                        + shared_sha_sql(scope, int(source_id), "r.sha256")
                    )
                conflict = ""
                if keys:
                    updates = {column: f"excluded.{column}" for column in columns if column not in keys}
                    if table == "specialized_analysis":
                        # These scanners used to preserve the preceding payload on a failed rescan.
                        updates["result_json"] = """CASE WHEN excluded.status='error' AND
                            excluded.analysis_kind IN ('aesthetic_quality', 'face_detection')
                            THEN specialized_analysis.result_json ELSE excluded.result_json END"""
                        updates["provider"] = """CASE WHEN excluded.analysis_kind IN ('aesthetic_quality', 'face_detection')
                            THEN specialized_analysis.provider ELSE excluded.provider END"""
                    assignments = ", ".join(f"{column}={value}" for column, value in updates.items())
                    conflict = f"ON CONFLICT ({', '.join(keys)}) DO UPDATE SET {assignments}"
                target.execute(
                    f"INSERT INTO main.{table} ({names}) SELECT {names} FROM results.{table} r "
                    f"WHERE {' AND '.join(predicates)} {conflict}"
                )
            if "face_detections" in tables:
                merge_faces(target)
            if publish:
                publish(batch.with_suffix(".files"), target)
    batch.unlink()



def merge_faces(target):
    """A successful detection replaces that image's complete set, including an empty set."""
    columns = "face_index, bbox_json, det_score, age, gender, embedding, crop_relpath"
    for source_id, sha in target.execute("""
        SELECT source_id, sha256 FROM results.specialized_analysis
        WHERE analysis_kind='face_detection' AND status='succeeded'
    """).fetchall():
        key = (source_id, sha)
        current = target.execute(
            f"SELECT {columns} FROM main.face_detections WHERE source_id=? AND sha256=? ORDER BY face_index", key,
        ).fetchall()
        incoming = target.execute(
            f"SELECT {columns} FROM results.face_detections WHERE source_id=? AND sha256=? ORDER BY face_index", key,
        ).fetchall()
        if current == incoming:
            continue
        target.execute("""
            DELETE FROM main.face_detections WHERE source_id=? AND sha256=? AND face_index NOT IN (
                SELECT face_index FROM results.face_detections WHERE source_id=? AND sha256=?
            )
        """, (*key, *key))
        target.execute(f"""
            INSERT INTO main.face_detections(source_id, sha256, {columns}, updated_at)
            SELECT source_id, sha256, {columns}, updated_at FROM results.face_detections
            WHERE source_id=? AND sha256=?
            ON CONFLICT(source_id, sha256, face_index) DO UPDATE SET
                bbox_json=excluded.bbox_json, det_score=excluded.det_score, age=excluded.age,
                gender=excluded.gender, embedding=excluded.embedding, crop_relpath=excluded.crop_relpath,
                updated_at=excluded.updated_at
        """, key)
        target.execute("""
            INSERT INTO main.face_cluster_pending VALUES (?, 1)
            ON CONFLICT(source_id) DO UPDATE SET generation=generation+1
        """, (source_id,))



def merge_ocr_batch(database, index_database, batch, source_id, scope):
    with closing(sqlite3.connect(database, timeout=30, uri=True, factory=ScopeConnection)) as catalog, catalog:
        if scope:
            restrict(catalog, source_id, scope)
            catalog.execute("BEGIN IMMEDIATE")
        with closing(sqlite3.connect(index_database, timeout=30, uri=True)) as index, index:
            index.execute("ATTACH DATABASE ? AS results", (batch.as_uri() + "?mode=ro",))
            for source, sha in index.execute("SELECT source_id, sha256 FROM results.ocr_indexed_assets").fetchall():
                key = (source, sha)
                if scope and not catalog.execute(
                    "SELECT 1 FROM temp.assets a WHERE a.source_id=? AND a.sha256=? AND NOT "
                    + shared_sha_sql(scope, int(source_id), "a.sha256"), key,
                ).fetchone():
                    continue
                index.execute("""
                    DELETE FROM main.ocr_lexical WHERE rowid IN (
                        SELECT id FROM main.ocr_chunks WHERE source_id=? AND sha256=?
                    )
                """, key)
                index.execute("DELETE FROM main.ocr_chunks WHERE source_id=? AND sha256=?", key)
                index.execute("""
                    INSERT INTO main.ocr_chunks
                        (source_id, sha256, chunk_index, line_start, line_end, bbox_json, text, vector_f16)
                    SELECT source_id, sha256, chunk_index, line_start, line_end, bbox_json, text, vector_f16
                    FROM results.ocr_chunks WHERE source_id=? AND sha256=?
                """, key)
                index.execute("""
                    INSERT INTO main.ocr_lexical(rowid, terms)
                    SELECT new.id, lex.terms FROM results.ocr_chunks old
                    JOIN results.ocr_lexical lex ON lex.rowid=old.id
                    JOIN main.ocr_chunks new USING(source_id, sha256, chunk_index)
                    WHERE old.source_id=? AND old.sha256=?
                """, key)
                index.execute("""
                    INSERT OR REPLACE INTO main.ocr_indexed_assets
                    SELECT * FROM results.ocr_indexed_assets WHERE source_id=? AND sha256=?
                """, key)
    batch.unlink()


class WorkerHandoff:
    def __init__(self, database, directory, *, source_id=None, scope="", index_database=None, hq_cache_root=None, cross_platform=False):
        self.database = Path(database).expanduser().resolve()
        self.directory = Path(directory).resolve()
        self.source_id = source_id
        self.scope = scope
        self.scan_storage = None
        self.hq_cache_root = hq_cache_root
        self.cross_platform = cross_platform
        self.resources = ExitStack()
        self.index_database = Path(index_database).expanduser().resolve() if index_database else None
        # macOS temporary directories can be spelled /var or /private/var.
        self.catalog_paths = {str(path) for path in (database, self.database, index_database, self.index_database) if path}

    def prepare(self, command, environment):
        self.directory.mkdir(parents=True, mode=0o700)
        catalog_snapshot = self.directory / "catalog.sqlite3"
        command = list(command)
        if any(Path(value).name in {"text_scanner.py", "ocr_fts.py"} for value in command):
            if not self.cross_platform:
                from text_scanner import exclusive_process_lock

                try:
                    worker_root = Path(environment.get("IMAGE_LIBRARY_WORKER_ROOT") or default_data_root())
                    self.resources.enter_context(exclusive_process_lock(worker_root / "locks/text-scan.lock"))
                except RuntimeError as error:
                    raise ValueError(str(error)) from error
            if "--sidecar-root" in command:
                self.prepare_text_scan(command)
        if any(Path(value).name == "clipstral_index.py" for value in command):
            from semantic_index import ensure_prompt_cache

            with closing(sqlite3.connect(self.database, timeout=30)) as db:
                ensure_prompt_cache(db)
        snapshot(self.database, catalog_snapshot)
        database_arg = command.index("--database") + 1
        command[database_arg:database_arg + 1] = [str(catalog_snapshot), "--worker-run", str(self.directory)]
        if "--only-failed-file" in command:
            retry_arg = command.index("--only-failed-file") + 1
            retry = self.directory / "retry.json"
            shutil.copyfile(command[retry_arg], retry)
            command[retry_arg] = str(retry)
        if self.index_database:
            from ocr_semantic_index import initialize_index, stage_index_sidecars

            if self.index_database == self.database or (
                self.index_database.exists() and self.index_database.samefile(self.database)
            ):
                raise ValueError("文字索引需使用独立的数据库")
            source_identity = command[command.index("--source-identity") + 1]
            with closing(sqlite3.connect(catalog_snapshot.as_uri() + "?mode=ro", uri=True)) as db:
                source = db.execute("SELECT linux_root FROM sources WHERE identity=?", (source_identity,)).fetchone()
            if source and self.index_database.is_relative_to(Path(source[0]).resolve()):
                raise ValueError("文字索引需放在原图目录之外")
            initialize_index(self.index_database)
            index_snapshot = self.directory / "ocr-index.sqlite3"
            snapshot(self.index_database, index_snapshot)
            command[command.index("--index-db") + 1] = str(index_snapshot)
            stage_index_sidecars(catalog_snapshot, index_snapshot, self.directory / "ocr-input",
                                 command, self.source_id, self.scope)
        if self.cross_platform:
            with closing(sqlite3.connect(catalog_snapshot)) as db, db:
                roots = db.execute("SELECT id, linux_root FROM sources").fetchall()
                db.executemany("UPDATE sources SET linux_root=? WHERE id=?",
                               [(to_wsl_path(root), source_id) for source_id, root in roots])
        environment = {
            name: value for name, value in environment.items()
            if name != "IMAGE_LIBRARY_REVIEW_CATALOG" and not any(path in value for path in self.catalog_paths)
        }
        if self.source_id is not None:
            environment["IMAGE_LIBRARY_REVIEW_CATALOG"] = str(catalog_snapshot)
        install = self.database.parent if self.cross_platform else Path(environment.get("IMAGE_LIBRARY_WORKER_ROOT") or default_data_root())
        environment.update(
            IMAGE_LIBRARY_HQ_CACHE_ROOT=str(self.hq_cache_root or install / "hq-cache"),
            IMAGE_LIBRARY_VIDEO_FRAME_CACHE=str(install / "video-frames-v1"),
            IMAGE_LIBRARY_FACE_CROP_ROOT=str(install / "faces"),
        )
        return command, environment

    def prepare_text_scan(self, command):
        from text_scanner import backfill_scan_index, source_storage

        def arg(flag, default=None):
            return command[command.index(flag) + 1] if flag in command else default

        identity = arg("--source-identity")
        output_root = Path(arg("--output-root")).expanduser().resolve()
        self.scan_sidecars = Path(arg("--sidecar-root")).expanduser().resolve()
        self.scan_key, self.scan_storage = source_storage(output_root, identity)
        with closing(sqlite3.connect(self.database, timeout=30, factory=ScopeConnection)) as db:
            db.row_factory = sqlite3.Row
            if self.scope:
                restrict(db, self.source_id, self.scope, writable=True)
            self.scan_source_id, source_root = db.execute(
                "SELECT id, linux_root FROM sources WHERE identity=?", (identity,)
            ).fetchone()
            source_root = Path(source_root).resolve()
            if output_root.is_relative_to(source_root) or self.scan_sidecars.is_relative_to(source_root):
                raise ValueError("OCR output and sidecar roots must be outside the image source")
            backfill_scan_index(db, identity, output_root, Path(arg("--rules")),
                                arg("--orientation-mode", "auto"), arg("--input-quality", "auto"))
        command[command.index("--output-root") + 1] = str(self.directory / "analysis")
        command[command.index("--sidecar-root") + 1] = str(self.directory / "sidecars")

    def publish_text_scan(self, directory, db):
        from text_scanner import atomic_json, load_index

        index_path = self.scan_storage / "index.json"
        index = load_index(index_path, self.scan_key)
        for log in directory.glob("*.jsonl"):
            applied = []
            for line in log.read_text(encoding="utf-8").splitlines(keepends=True):
                record = json.loads(line)
                if not db.execute("""
                    SELECT 1 FROM main.specialized_analysis WHERE source_id=? AND sha256=?
                      AND analysis_kind='text_safety_ocr' AND analyzed_at=?
                """, (self.scan_source_id, record["sha256"], record["analyzedAt"])).fetchone():
                    continue
                applied.append(line)
                relative = record.get("sidecarRelativePath")
                if relative:
                    path = directory / "sidecars" / relative
                    atomic_json(self.scan_sidecars / relative, json.loads(path.read_text(encoding="utf-8")))
                index["records"][record["sha256"]] = record
                index["updatedAt"] = record["analyzedAt"]
            if not applied:
                continue
            output = self.scan_storage / "runs" / log.name
            output.parent.mkdir(parents=True, exist_ok=True)
            with output.open("a", encoding="utf-8") as stream:
                stream.writelines(applied)
        atomic_json(index_path, index)

    def merge_ready(self):
        for batch in sorted(self.directory.glob("batch-*.done")):
            if self.index_database:
                merge_ocr_batch(self.database, self.index_database, batch, self.source_id, self.scope)
            else:
                merge_batch(self.database, batch, source_id=self.source_id, scope=self.scope,
                            publish=self.publish_text_scan if self.scan_storage else None)
                if self.scan_storage:
                    shutil.rmtree(batch.with_suffix(".files"))

    def stop(self):
        (self.directory / "stop").touch()

    def finish(self):
        self.merge_ready()
        for path in self.directory.glob("batch-*.sqlite*"):
            path.unlink()
        for directory in self.directory.glob("batch-*.files"):
            shutil.rmtree(directory)
        (self.directory / "stop").unlink(missing_ok=True)
        (self.directory / "pid").unlink(missing_ok=True)
        (self.directory / "retry.json").unlink(missing_ok=True)
        (self.directory / "catalog.sqlite3").unlink()
        if self.index_database:
            (self.directory / "ocr-index.sqlite3").unlink()
            if (self.directory / "ocr-input").exists():
                shutil.rmtree(self.directory / "ocr-input")

    @contextmanager
    def collecting(self):
        stopped = Event()

        def poll():
            while not stopped.wait(1):
                self.merge_ready()

        with self.resources, ThreadPoolExecutor(max_workers=1) as executor:
            future = executor.submit(poll)
            try:
                yield
            finally:
                stopped.set()
                future.result()
                self.finish()


def main():
    """Core entry point for the command-line launcher."""
    import os

    command = sys.argv[1:]
    database = command[command.index("--database") + 1]
    with TemporaryDirectory(prefix="image-library-worker-") as directory:
        handoff = WorkerHandoff(database, Path(directory) / "run")
        with handoff.resources:
            command, environment = handoff.prepare(command, os.environ)
            with handoff.collecting():
                return subprocess.call(command, env=environment)


if __name__ == "__main__":
    raise SystemExit(main())
