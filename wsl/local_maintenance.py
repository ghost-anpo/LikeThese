"""Local source verification and backup commands."""

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
from tempfile import TemporaryDirectory
from zipfile import BadZipFile, ZIP_DEFLATED, ZipFile

import catalog_backup
from core_launcher import PROJECT, default_data_root, read_runtime_env, runtime_root


def init(args):
    source = Path(args.source).expanduser().resolve()
    if not source.is_dir() or source.is_relative_to(PROJECT) or PROJECT.is_relative_to(source):
        raise ValueError("请选择项目目录之外的现有图片目录。")
    root = runtime_root(args.runtime_root)
    if root.is_relative_to(source):
        raise ValueError("运行目录不能放在图片源内。")
    root.mkdir(parents=True, exist_ok=True)
    config = root / "runtime.env"
    lines = config.read_text(encoding="utf-8-sig").splitlines() if config.is_file() else []
    lines = [line for line in lines if line.partition("=")[0].strip() != "IMAGE_LIBRARY_SOURCE"]
    value = source.as_posix().replace("'", "\\'")
    lines.append(f"IMAGE_LIBRARY_SOURCE='{value}'")
    config.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"已设置图片源：{source}")


def source_root(root):
    source = read_runtime_env(root).get("IMAGE_LIBRARY_SOURCE")
    if not source or not Path(source).is_dir():
        raise ValueError("图片源不可用，请先运行 init --source <目录>。")
    return Path(source).resolve()


def registry(path, key, source=None):
    document = {"schemaVersion": 1, key: []}
    if source is not None:
        document["sourceRoot"] = str(source)
    if path.is_file():
        document = json.loads(path.read_text(encoding="utf-8-sig"))
        if document["schemaVersion"] != 1 or (source is not None and Path(document["sourceRoot"]) != source):
            raise ValueError(f"登记文件与当前图库不符：{path}")
    return document


def manage_registry(args):
    kind, action = args.command.split("-")
    runtime = runtime_root(args.runtime_root)
    libraries_file = runtime / "libraries.json"
    libraries = registry(libraries_file, "libraries")
    source = None
    if kind == "library":
        path, key, document, label = libraries_file, "libraries", libraries, "图片库"
    else:
        path = runtime / "albums.json"
        if args.library:
            match = next((item for item in libraries["libraries"] if item["name"].casefold() == args.library.casefold()), None)
            if match is None:
                raise ValueError(f"未注册图片库：{args.library}")
            source = Path(match["path"])
            storage_key = hashlib.sha256(match["name"].lower().encode()).hexdigest()[:16]
            path = runtime / "albums/libraries" / f"{storage_key}.json"
        else:
            source = source_root(runtime)
        key, document, label = "albums", registry(path, "albums", source), "相册"
    entries = document[key]
    if action == "list":
        if kind == "library":
            print(f"default：{source_root(runtime)}")
        for item in sorted(entries, key=lambda item: item["name"].casefold()):
            print(f"{item['name']}：{item['path']}")
        return

    name = (args.name or "").strip()
    if not name or len(name) > 80 or re.search(r"[\x00-\x1f\x7f]", name) or name.casefold() == ("default" if kind == "library" else "全部"):
        raise ValueError(f"请输入非保留的{label}名称。")
    existing = next((item for item in entries if item["name"].casefold() == name.casefold()), None)
    if action == "remove" and existing is None:
        raise ValueError(f"未注册{label}：{name}")
    remaining = [item for item in entries if item is not existing]
    if action == "add":
        if existing is not None and not args.force:
            raise ValueError(f"{label}名称已注册：{name}，可以用 --force 更新。")
        if source is None:
            raw_path = Path(args.path).expanduser().absolute()
            candidate = raw_path.resolve()
            if candidate.is_relative_to(PROJECT) or PROJECT.is_relative_to(candidate):
                raise ValueError("请选择项目目录之外的图片库。")
            value = str(candidate)
        else:
            relative = Path(args.path.replace("\\", "/"))
            if relative.is_absolute() or relative.drive or ".." in relative.parts or not relative.parts:
                raise ValueError("请选择图片源内的相对目录。")
            raw_path = source / relative
            candidate = raw_path.resolve()
            value = relative.as_posix()
        if candidate != raw_path or not raw_path.is_dir() or getattr(raw_path.lstat(), "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError(f"{label}路径不是普通目录：{args.path}")
        duplicate = next((item for item in remaining if os.path.normcase(item["path"]) == os.path.normcase(value)), None)
        if duplicate is not None:
            raise ValueError(f"该目录已经注册为{label}：{duplicate['name']}")
        remaining.append({"name": name, "path": value, "registeredAtUtc": datetime.now(timezone.utc).isoformat()})
    document[key] = sorted(remaining, key=lambda item: item["name"].casefold())
    document["updatedAtUtc"] = datetime.now(timezone.utc).isoformat()
    path.parent.mkdir(parents=True, exist_ok=True)
    pending = path.with_suffix(".tmp")
    pending.write_text(json.dumps(document, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    pending.replace(path)
    print(f"{'已注册' if action == 'add' else '已移除'}{label}：{name}")


def file_hash(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def inventory(source):
    def walk_error(error):
        raise error

    result = []
    for directory, folders, files in os.walk(source, onerror=walk_error):
        for name in folders + files:
            path = Path(directory) / name
            info = path.lstat()
            if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                raise ValueError(f"图片源含有符号链接或重解析点：{path}")
            if stat.S_ISREG(info.st_mode):
                seconds, nanoseconds = divmod(info.st_mtime_ns, 1_000_000_000)
                timestamp = datetime.fromtimestamp(seconds, timezone.utc)
                result.append({
                    "path": path.relative_to(source).as_posix(), "length": info.st_size,
                    "lastWriteTimeUtc": f"{timestamp:%Y-%m-%dT%H:%M:%S}.{nanoseconds // 100:07d}Z",
                    "lastWriteTimeUtcTicks": 621355968000000000 + info.st_mtime_ns // 100,
                    "sha256": file_hash(path),
                })
    return sorted(result, key=lambda item: os.path.normcase(item["path"]))


def snapshot(args):
    root = runtime_root(args.runtime_root)
    source = source_root(root)
    if root.is_relative_to(source):
        raise ValueError("运行目录不能放在图片源内。")
    files = inventory(source)
    baseline = root / "audit/source-baseline.json"
    baseline.parent.mkdir(parents=True, exist_ok=True)
    manifest = {
        "schemaVersion": 2, "generatedAtUtc": datetime.now(timezone.utc).isoformat(),
        "sourceRoot": str(source), "hashAlgorithm": "SHA256", "fileCount": len(files),
        "totalBytes": sum(item["length"] for item in files), "files": files,
    }
    baseline.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"基线已保存：{baseline}（{len(files)} 个文件）")


def verify(args):
    root = runtime_root(args.runtime_root)
    source = source_root(root)
    baseline = json.loads((root / "audit/source-baseline.json").read_text(encoding="utf-8-sig"))
    if baseline["schemaVersion"] != 2 or baseline["hashAlgorithm"] != "SHA256":
        raise ValueError("无法识别基线清单格式。")
    if Path(baseline["sourceRoot"]) != source:
        raise ValueError(f"基线图片源与当前配置不同：{baseline['sourceRoot']}")

    def signatures(files):
        return {os.path.normcase(item["path"]): (item["length"], item["lastWriteTimeUtcTicks"], item["sha256"])
                for item in files}

    before, after = signatures(baseline["files"]), signatures(inventory(source))
    changes = [f"missing: {path}" for path in sorted(before.keys() - after.keys())]
    changes += [f"changed: {path}" for path in sorted(before.keys() & after.keys()) if before[path] != after[path]]
    changes += [f"added: {path}" for path in sorted(after.keys() - before.keys())]
    if changes:
        print("\n".join(changes[:20]))
        raise ValueError(f"原图片源发生 {len(changes)} 项变化。")
    print(f"图片源复核通过：{len(after)} 个文件的路径、大小、时间戳和 SHA-256 均未变化。")


def backup(args):
    runtime = runtime_root(args.runtime_root)
    data = Path(args.data_root or default_data_root()).expanduser().resolve()
    destination = runtime / "backups"
    destination.mkdir(parents=True, exist_ok=True)
    now = datetime.now(timezone.utc)
    archive_path = destination / f"image-library-backup-{now:%Y%m%d-%H%M%S}.zip"
    library = "default"
    source_path = read_runtime_env(runtime).get("IMAGE_LIBRARY_SOURCE", "")
    if args.library:
        registry = json.loads((runtime / "libraries.json").read_text(encoding="utf-8-sig"))
        item = next((item for item in registry["libraries"] if item["name"].casefold() == args.library.casefold()), None)
        if item is None:
            raise ValueError(f"未注册图片库：{args.library}")
        library, source_path = item["name"], item["path"]
    files = {
        f"runtime/{name}": runtime / name for name in ("runtime.env", "libraries.json", "albums.json")
    }
    files.update({f"runtime/albums/libraries/{path.name}": path
                  for path in (runtime / "albums/libraries").glob("*.json")})
    files.update({f"config/{name}": PROJECT / "config" / name for name in ("taxonomy.json", "text_scan_rules.json")})
    files.update({f"audit/{name}": runtime / "audit" / name for name in (
        "source-baseline.json", "wsl-classification-latest.json", "review-split-latest.json",
    )})
    manifests = runtime / "audit/manifests"
    files.update({f"audit/manifests/{path.relative_to(manifests).as_posix()}": path
                  for path in manifests.rglob("*.json") if path.is_file()})
    with TemporaryDirectory(prefix="image-library-backup-") as temporary:
        staged = Path(temporary)
        catalog = staged / "catalog.sqlite3"
        info = catalog_backup.snapshot(data / "catalog.sqlite3", catalog)
        entries = {"catalog/catalog.sqlite3": catalog}
        for name, source in files.items():
            if source.is_file():
                target = staged / name
                target.parent.mkdir(parents=True, exist_ok=True)
                entries[name] = Path(shutil.copyfile(source, target))
        metadata = [{"path": name, "size": path.stat().st_size, "sha256": file_hash(path)}
                    for name, path in entries.items()]
        manifest = {
            "schemaVersion": 1, "createdAtUtc": now.isoformat(), "library": library,
            "sourceRoot": source_path,
            "catalogSchemaVersion": info["schemaVersion"], "fileCount": len(metadata),
            "totalBytes": sum(item["size"] for item in metadata), "files": metadata,
        }
        with ZipFile(archive_path, "x", compression=ZIP_DEFLATED) as archive:
            for name, path in entries.items():
                archive.write(path, name)
            archive.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False))
    print(f"本地备份已完成：{archive_path}（{len(metadata)} 个文件）")


def backup_verify(args):
    try:
        with ZipFile(args.path) as archive:
            manifest = json.loads(archive.read("manifest.json"))
            for item in manifest["files"]:
                info = archive.getinfo(item["path"])
                with archive.open(info) as stream:
                    if info.file_size != item["size"] or hashlib.file_digest(stream, "sha256").hexdigest() != item["sha256"]:
                        raise ValueError(f"备份校验失败：{item['path']}")
    except (KeyError, BadZipFile) as error:
        raise ValueError(f"备份校验失败：{error}") from error
    print(f"备份校验通过：{manifest['fileCount']} 个文件，SQLite 模式 v{manifest['catalogSchemaVersion']}")
