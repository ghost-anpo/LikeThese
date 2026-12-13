#!/usr/bin/env python3
"""Copy WSL library data to a Windows data directory and convert stored paths."""

import argparse
from contextlib import closing
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import time

from platform_compat import to_windows_path, to_wsl_path

DATABASES = ("catalog.sqlite3", "ocr-semantic-index.sqlite3", "overview-tiles.sqlite3")
CACHES = ("hq-cache", "video-frames-v1", "faces")
PATH_COLUMNS = {
    "sources": ("linux_root",),
    "trash_items": ("source_root", "original_path", "trash_path", "trash_root"),
}


def table_counts(db):
    names = [row[0] for row in db.execute("SELECT name FROM sqlite_schema WHERE type='table' ORDER BY name")]
    return {name: db.execute('SELECT count(*) FROM "' + name.replace('"', '""') + '"').fetchone()[0]
            for name in names}


def backup(source, target):
    with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as src, \
         closing(sqlite3.connect(target)) as dst:
        src.execute("BEGIN")
        counts = table_counts(src)
        src.backup(dst)
        dst.execute("PRAGMA journal_mode=DELETE")
        return counts


def copy_database(source, target):
    if os.name == "nt" and source.drive.casefold().startswith(("\\\\wsl.localhost\\", "\\\\wsl$\\")):
        # The live WAL and its shared-memory locks stay on the source's platform.
        distribution = source.drive.rsplit("\\", 1)[-1]
        result = subprocess.run([
            "wsl.exe", "-d", distribution, "--exec", "/usr/bin/python3", "-c",
            "import json, sys; from pathlib import Path; sys.path.insert(0, sys.argv[1]); "
            "from migrate_to_windows import backup; print(json.dumps(backup(Path(sys.argv[2]), Path(sys.argv[3]))))",
            to_wsl_path(Path(__file__).resolve().parent), to_wsl_path(source), to_wsl_path(target),
        ], check=True, stdout=subprocess.PIPE, text=True, encoding="utf-8")
        return json.loads(result.stdout)
    return backup(source, target)


def rewrite_catalog(db):
    changed = 0
    with db:
        for table, columns in PATH_COLUMNS.items():
            for column in columns:
                rows = db.execute(f"SELECT id, {column} FROM {table} WHERE {column} LIKE '/mnt/%'").fetchall()
                updates = [(new, key) for key, old in rows if (new := to_windows_path(old)) != old]
                db.executemany(f"UPDATE {table} SET {column}=? WHERE id=?", updates)
                changed += len(updates)
    return changed


def rewrite_runtime(path, records, key, data):
    changed = 0
    for record in records:
        if isinstance(value := record.get(key), str) and (converted := to_windows_path(value)) != value:
            record[key] = converted
            changed += 1
    shutil.copy2(path, path.with_name(path.stem + ".before-windows.json"))
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return changed


def migrate(source, destination, runtime):
    for name in (*DATABASES, *CACHES):
        if os.path.lexists(destination / name):
            raise FileExistsError(f"目标目录里已经有 {name}，不覆盖")
    destination.mkdir(parents=True, exist_ok=True)
    files = copied_bytes = catalog_paths = runtime_paths = 0
    for name in DATABASES:
        target = destination / name
        before = copy_database(source / name, target)
        with closing(sqlite3.connect(target)) as db:
            if name == "catalog.sqlite3":
                catalog_paths = rewrite_catalog(db)
            after = table_counts(db)
        print(f"{name} 各表行数（迁移前 → 迁移后）", flush=True)
        for table in sorted(before.keys() | after.keys()):
            print(f"  {table} {before.get(table)} → {after.get(table)}", flush=True)
        if before != after:
            raise RuntimeError(f"{name} 迁移前后各表行数不一致")
        files += 1
        copied_bytes += target.stat().st_size

    def copy_cache_file(src, dst):
        nonlocal files, copied_bytes
        copied = shutil.copy2(src, dst)
        files += 1
        copied_bytes += Path(copied).stat().st_size
        return copied

    for name in CACHES:
        shutil.copytree(source / name, destination / name, copy_function=copy_cache_file)
    albums = runtime / "albums.json"
    if albums.is_file():
        data = json.loads(albums.read_text(encoding="utf-8-sig"))
        runtime_paths += rewrite_runtime(albums, [data], "sourceRoot", data)
    for history in sorted(runtime.rglob("task-history.json")):
        data = json.loads(history.read_text(encoding="utf-8-sig"))
        targets = (entry["target"] for entry in data["entries"] if entry.get("target"))
        runtime_paths += rewrite_runtime(history, targets, "directory", data)
    print(f"改写路径 {catalog_paths + runtime_paths} 处（目录库 {catalog_paths}，运行目录 {runtime_paths}）")
    print(f"复制 {files} 个数据库和缓存文件，{copied_bytes} 字节")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--from", dest="source", type=Path, required=True)
    parser.add_argument("--to", dest="destination", type=Path, required=True)
    parser.add_argument("--runtime-root", type=Path, required=True)
    arguments = parser.parse_args()
    start = time.monotonic()
    try:
        migrate(arguments.source.resolve(), arguments.destination.resolve(), arguments.runtime_root.resolve())
    except FileExistsError as error:
        raise SystemExit(str(error)) from None
    print(f"耗时 {time.monotonic() - start:.1f} 秒")


if __name__ == "__main__":
    main()
