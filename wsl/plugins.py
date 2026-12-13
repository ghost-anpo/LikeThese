"""Built-in and local model manifests, with a per-machine selection."""

from functools import lru_cache
import json
import os
from pathlib import Path
import tempfile
import tomllib

from platform_compat import default_data_root as _data_directory, lock_file, unlock_file


_BUILT_INS = Path(__file__).resolve().parents[1] / "plugins"
_DEFAULT_RATING = ("blue-eye", "wd-tagger")
_CAPABILITY_NAMES = {
    "rating": "安全分级",
    "image_embedding": "按内容找图",
    "ocr": "文字识别",
    "text_embedding": "按文字意思找图",
    "faces": "人脸",
    "aesthetic": "美感",
    "color": "按颜色找图",
}
_preflight = None


@lru_cache(maxsize=64)
def _manifest(path, mtime_ns):
    with path.open("rb") as stream:
        return tomllib.load(stream)


def all_plugins():
    manifests = {}
    for directory in (_BUILT_INS, _data_directory() / "plugins"):
        for path in sorted(directory.glob("*/plugin.toml")):
            manifest = _manifest(path, path.stat().st_mtime_ns)
            manifests[manifest["id"]] = manifest
    return manifests


def installed(id):
    manifest = all_plugins()[id]
    global _preflight
    if _preflight is None:
        from review_server import PreflightChecker
        _preflight = PreflightChecker.for_worker_platform()
    return _preflight.plugin_ready(manifest["tasks"]["ids"][0], manifest["runtime"]["venv"])


def _read_active(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))["active"]
    except FileNotFoundError:
        return {}


def _active(capability, manifests, *, existing_results=False):
    configured = _read_active(_data_directory() / "plugins.json")
    if capability in configured:
        return [
            id for id in configured[capability]
            if id in manifests and manifests[id]["capability"] == capability
        ]
    if capability == "rating":
        return [id for id in _DEFAULT_RATING if id in manifests and (existing_results or installed(id))]
    return [
        id for id, manifest in manifests.items()
        if manifest["capability"] == capability and manifest["recommended"] and installed(id)
    ][:1]


def active(capability):
    return _active(capability, all_plugins())


def set_active(capability, ids):
    manifests = all_plugins()
    ids = list(dict.fromkeys(ids))
    if not ids:
        raise ValueError("至少选一个已装好的模型")
    if capability != "rating" and len(ids) != 1:
        raise ValueError("这项能力只能选一个模型")
    for id in ids:
        if id not in manifests or manifests[id]["capability"] != capability:
            raise ValueError(f"{id} 不属于这项模型能力")
    directory = _data_directory()
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "plugins.json"
    with (directory / "plugins.lock").open("a+b") as lock:
        lock_file(lock, blocking=True)
        try:
            configured = _read_active(path)
            previously_enabled = configured.get(capability, [])
            for id in ids:
                if id not in previously_enabled and not installed(id):
                    raise ValueError(f"{manifests[id]['name']} 没装好")
            configured[capability] = ids
            descriptor, name = tempfile.mkstemp(dir=directory)
            temporary = Path(name)
            try:
                with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
                    json.dump({"active": configured}, stream, ensure_ascii=False, indent=2)
                os.replace(temporary, path)
            finally:
                temporary.unlink(missing_ok=True)
        finally:
            unlock_file(lock)


def rating_plugins():
    # An offline worker must not make its saved private verdicts disappear.
    manifests = all_plugins()
    return [manifests[id] for id in _active("rating", manifests, existing_results=True)]
