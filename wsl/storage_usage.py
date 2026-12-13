"""On-demand accounting for known local application files only."""
import os
from pathlib import Path
import shutil
import stat
import subprocess

from catalog import IMAGE_EXTENSIONS
from platform_compat import to_wsl_path


def storage_usage(app):
    database = Path(app.store.database_path)
    root = database.parent
    rows = []
    incomplete = False

    images = 0
    sources_incomplete = False

    def measure(path, entry=None, *, source=False):
        nonlocal incomplete, images, sources_incomplete
        try:
            info = entry.stat(follow_symlinks=False) if entry is not None else path.lstat()
            if (getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
                    or stat.S_ISLNK(info.st_mode)):
                return 0
            if stat.S_ISDIR(info.st_mode):
                with os.scandir(path) as files:
                    return sum(measure(child.path, child, source=source) for child in files)
            if source and stat.S_ISREG(info.st_mode) and Path(path).suffix.lower() in IMAGE_EXTENSIONS:
                images += info.st_size
            return info.st_size if stat.S_ISREG(info.st_mode) else 0
        except OSError as error:
            if source:
                sources_incomplete = True
            elif not isinstance(error, FileNotFoundError):
                incomplete = True
            return 0

    # Only count registered roots once, even when a child still has its own legacy index.
    libraries = app.libraries.switcher(None, tree=False)["libraries"]
    roots = {Path(item["linuxPath"]) for item in libraries}
    original = sum(measure(path, source=True) for path in roots if roots.isdisjoint(path.parents))

    def add(label, *paths, group="index"):
        size = sum(measure(p) for p in paths if p is not None)
        if size:
            rows.append({"label": label, "bytes": size, "group": group})

    def sqlite_files(path):
        return [Path(str(path) + suffix) for suffix in ("", "-wal", "-shm")] if path else []

    add("目录库", *sqlite_files(database))
    add("搜索与人脸索引", *sqlite_files(app.ocr_index_path), root / "faces", root / "pattern-ocr-terms.json")
    add("高清缓存", app.hq_cache_root, group="cache")
    add("万图概览", *sqlite_files(root / "overview-tiles.sqlite3"), group="cache")
    add("视频帧", root / "video-frames-v1", group="cache")
    detail = app.detail_cache.summary()
    preview = app.runtime_root / "preview"
    previews = measure(preview)
    if app.full_resolution_root.is_relative_to(preview):
        previews = max(0, previews - detail["bytes"])
    if previews:
        rows.append({"label": "缩略图与其他预览", "bytes": previews, "group": "cache"})
    if detail["bytes"]:
        rows.append({"kind": "detail", "label": "全尺寸预览", "bytes": detail["bytes"], "group": "cache"})
    add("智能相册", root / "collection-covers", root / "collection-queries", group="cache")
    add("数据备份", root / "backups", *root.glob("*.schema-v*-backup-*.sqlite3"), group="extra")
    add("分析任务", root / "worker-runs", group="extra")
    add("本机运行环境与模型", *(root / name for name in ("venv", "venv-core", "venvs", "models")), group="install")
    add("默认回收站", root / "trash", group="extra")
    add("开发副本与归档", root / "development", group="extra")
    add("依赖下载缓存", root / "pip-cache", group="extra")
    add("临时文件", root / "temporary", group="extra")
    wsl_incomplete = False
    # WSL keeps its own plugin environments. Measure there to avoid traversing
    # tens of thousands of files over the Windows filesystem bridge.
    if app.tasks.wsl_prefix:
        paths = [to_wsl_path(app.tasks.worker_install / name) for name in ("models", "venvs")]
        try:
            result = subprocess.run([*app.tasks.wsl_prefix, "du", "-sb", "--", *paths],
                                    capture_output=True, timeout=30)
            for line in result.stdout.splitlines():
                size, path = line.split(b"\t", 1)
                label = "WSL 识别模型" if path.endswith(b"/models") else "WSL 插件环境"
                rows.append({"label": label, "bytes": int(size), "group": "install"})
            wsl_incomplete = bool(result.returncode)
        except (OSError, subprocess.TimeoutExpired, ValueError):
            wsl_incomplete = True

    return {"detailCache": detail, "originalBytes": original, "imageBytes": images, "sourcesIncomplete": sources_incomplete,
            "wslIncomplete": wsl_incomplete, "wslOffline": os.name == "nt" and not app.tasks.wsl_prefix,
            "root": str(root), "free": shutil.disk_usage(root).free, "incomplete": incomplete,
            "items": sorted(rows, key=lambda item: -item["bytes"])}
