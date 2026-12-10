#!/usr/bin/env python3
"""Reconcile Apple Photos exports with a catalog. Manifest inputs are read-only."""

from __future__ import annotations

import argparse
import ast
from collections import Counter, defaultdict
from contextlib import closing
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
import time
from typing import Any

try:
    import catalog
    from library_registry import local_path
    from library_scope import shared_sha_sql, worker_connection
    import timing_events
except ModuleNotFoundError:  # package entry point
    from . import catalog, timing_events
    from .library_registry import local_path
    from .library_scope import shared_sha_sql, worker_connection


IMPORT = "apple-metadata-import"
REUSE = "reuse-analysis-by-sha256"
DIGEST = re.compile(r"[a-f0-9]{64}")
VIDEO_SUFFIXES = {".mov", ".mp4", ".m4v", ".webm", ".avi", ".mkv"}
BUNDLE_TO_LABEL: dict[str, str] = {
    "com.apple.camera": "相机",
    "com.apple.springboard": "截屏",
    "com.atebits.tweetie2": "X",
    "com.tencent.mqq": "QQ",
    "com.tencent.xin": "微信",
    "com.baidu.tieba": "百度贴吧",
    "net.pxv.iphone": "Pixiv",
    "com.bilibili.inter": "哔哩哔哩",
    "tv.danmaku.bilianime": "哔哩哔哩",
    "com.openai.chat": "ChatGPT",
    "com.apple.mobileslideshow": "苹果相册",
    "ph.telegra.telegraph": "Telegram",
    "com.apple.sharingd": "AirDrop",
    "com.apple.mobilesafari": "Safari",
    "com.microsoft.skydrive": "OneDrive",
    "jp.naver.line": "LINE",
    "com.taobao.fleamarket": "闲鱼",
    "com.hammerandchisel.discord": "Discord",
    "com.reddit.reddit": "Reddit",
    "com.apple.documentsapp": "文件",
    "com.chiangchoyi.scam": "SCamera",
    "com.panasonic.jp.imageapp": "松下相机",
}

OPPO_APPS = {
    "com.oplus.camera": "相机",
    "com.oplus.screenshot": "截屏",
    "com.oplus.screenrecorder": "屏幕录制",
    "com.coloros.gallery3d": "OPPO 相册",
    "com.oplus.encryption": "私密保险箱",
    "com.microsoft.emmx": "Microsoft Edge",
}


NAME_NORMALIZE: dict[str, str] = {
    "カメラ": "相机",
    "camera": "相机",
    "springboard": "截屏",
    "wechat": "微信",
    "twitter": "X",
    "x": "X",
    "qq": "QQ",
    "pixiv": "Pixiv",
    "bilibili": "哔哩哔哩",
    "哔哩哔哩": "哔哩哔哩",
    "写真": "苹果相册",
    "ファイル": "文件",
}


APPLE_FIELDS = (
    "added_date", "source_app_bundle", "apple_device_hint", "apple_timezone_name",
    "apple_timezone_offset", "apple_favorite", "apple_hidden", "apple_screenshot",
    "apple_albums_json", "apple_persons_json", "apple_place",
)
SCHEMA = """
CREATE TABLE IF NOT EXISTS apple_asset_metadata (
    source_id INTEGER NOT NULL REFERENCES sources(id) ON DELETE CASCADE,
    sha256 TEXT NOT NULL,
    added_date TEXT,
    source_app_bundle TEXT,
    apple_device_hint TEXT,
    apple_timezone_name TEXT,
    apple_timezone_offset INTEGER,
    apple_favorite INTEGER CHECK(apple_favorite IN (0,1)),
    apple_hidden INTEGER CHECK(apple_hidden IN (0,1)),
    apple_screenshot INTEGER CHECK(apple_screenshot IN (0,1)),
    apple_albums_json TEXT,
    apple_persons_json TEXT,
    apple_place TEXT,
    PRIMARY KEY (source_id, sha256)
) WITHOUT ROWID
"""


def _text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _integer(value: Any) -> int | None:
    if type(value) is int:
        return value
    if isinstance(value, str) and re.fullmatch(r"-?[0-9]{1,18}", value.strip()):
        return int(value)
    return None


def _bool(value: Any) -> bool | None:
    if type(value) is bool:
        return value
    if type(value) is int and value in (0, 1):
        return bool(value)
    return None


def _path(value: Any) -> tuple[str, ...]:
    parts = tuple(part for part in _text(value).replace("\\", "/").split("/") if part and part != ".")
    return parts if ".." not in parts else ()


def _datetime(value: Any) -> datetime | None:
    text = _text(value)
    if len(text) < 19:
        return None
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        return None


def _has_date(value: Any) -> bool:
    if _datetime(value):
        return True
    text = _text(value)
    if len(text) == 10:
        try:
            return datetime.strptime(text, "%Y-%m-%d") is not None
        except ValueError:
            pass
    return False


def _labels(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    return list(dict.fromkeys(label for item in value
                              if (label := _text(item.get("name") if isinstance(item, dict) else item))))


def _app(row: dict, screenshot: bool | None) -> tuple[str, str]:
    name = _text(row.get("imported_by_name") or row.get("cloud_app_name") or row.get("local_app_name"))
    bundle = _text(row.get("imported_by_bundle") or row.get("cloud_app_bundle") or row.get("local_app_bundle"))
    if name.startswith("(") and name.endswith(")"):
        try:
            pair = ast.literal_eval(name)
            if isinstance(pair, tuple) and len(pair) == 2:
                name, bundle = _text(pair[0]), bundle or _text(pair[1])
        except (ValueError, SyntaxError, RecursionError):
            pass
    if name.casefold() in ("none", "null"):
        name = ""
    bundle = bundle.casefold()
    if bundle in ("none", "null"):
        bundle = ""
    label = BUNDLE_TO_LABEL.get(bundle) or NAME_NORMALIZE.get(name.casefold()) or name or bundle
    if not bundle:
        bundle = {
            "相机": "com.apple.camera", "截屏": "com.apple.springboard",
            "微信": "com.tencent.xin", "QQ": "com.tencent.mqq",
            "X": "com.atebits.tweetie2", "AirDrop": "com.apple.sharingd",
        }.get(label, "")
    if not label and screenshot:
        label = "截屏"
    return label, bundle


def _coordinates(value: Any) -> dict:
    if isinstance(value, dict):
        value = [value.get("latitude"), value.get("longitude")]
    if isinstance(value, (list, tuple)) and len(value) >= 2:
        try:
            lat, lon = float(value[0]), float(value[1])
        except (TypeError, ValueError, OverflowError):
            return {}
        if -90 <= lat <= 90 and -180 <= lon <= 180:
            return {"gps_lat": lat, "gps_lon": lon}
    return {}


@dataclass(frozen=True)
class Export:
    kind: str
    uuid: str
    linked_uuid: str
    sha: str
    path: tuple[str, ...]
    name: str
    size: int | None
    saved_size: int | None
    captured: datetime | None
    values: dict


def normalize_oppo(row: dict) -> Export | None:
    media = row["phone_media_store"]
    embedded = row.get("embedded_metadata")
    embedded = embedded if isinstance(embedded, dict) else {}
    path = _path(row.get("relative_file"))
    size = _integer(row.get("size_bytes"))
    if not path or size is None or size <= 0 or media.get("pending") or media.get("trashed"):
        return None
    sha = _text(row.get("sha256") or row.get("sample_sha256")).casefold()
    original = _text(embedded.get("datetime_original"))
    original = original[:10].replace(":", "-") + original[10:]
    offset = _text(embedded.get("offset_time_original"))
    local = _datetime(original + offset)
    capture = local if local and local.tzinfo else (
        _datetime(media.get("taken_utc")) or local or _datetime(embedded.get("creation_time"))
    )
    added = _datetime(media.get("added_utc"))
    app = _text(media.get("owner_package_name")).casefold()
    owner = OPPO_APPS.get(app) or _text(media.get("owner_app_label")) or app
    album = _text(media.get("album"))
    values = {
        "taken_at": capture.isoformat() if capture else None,
        "added_date": added.isoformat() if added else None,
        "source_app": owner, "source_app_bundle": app,
        "apple_albums_json": [album] if album else [],
        "apple_favorite": _bool(media.get("favorite")),
        "apple_screenshot": True if app == "com.oplus.screenshot" else None,
    }
    if capture and capture.utcoffset() is not None:
        values["apple_timezone_offset"] = int(capture.utcoffset().total_seconds())
    if path[0].casefold() != "oppo":
        path = ("OPPO", *path)
    return Export("OPPO", _text(str(media["id"])) if media.get("id") is not None else "", "",
                  sha, path, path[-1].casefold(), size, size, capture, values)


def _normalize(row: dict) -> Export | None:
    if isinstance(row.get("phone_media_store"), dict):
        return normalize_oppo(row)
    if row.get("ismissing") is True:
        return None
    phone = "taken_utc" in row or "existing_export_uuid" in row
    ipad = not phone and ("saved_relative_path" in row or "photo_subtype" in row)
    kind = "iPhone" if phone else "iPad" if ipad else "Mac"
    original = _path(row.get("original_filename"))
    saved = _path(row.get("saved_relative_path"))
    sha = _text(row.get("sha256")).casefold()
    size = _integer(row.get("original_filesize"))
    name = original[-1].casefold() if original else ""
    if not (sha or saved or (name and size and size > 0)):
        return None

    captured = _datetime(row.get("taken_utc" if phone else "date"))
    added = _datetime(row.get("added_utc" if phone else "added_date"))
    offset = _integer(row.get("timezone_offset"))
    if offset is not None and abs(offset) >= 86400:
        offset = None
    if phone:
        # The phone exports UTC timestamps and the capture-time offset separately.
        if captured:
            captured = captured if captured.tzinfo else captured.replace(tzinfo=timezone.utc)
            if offset is not None:
                captured = captured.astimezone(timezone(timedelta(seconds=offset)))
        if added and not added.tzinfo:
            added = added.replace(tzinfo=timezone.utc)
    subtype = _integer(row.get("photo_subtype"))
    screenshot = True if subtype == 10 else _bool(row.get("screenshot"))
    app, bundle = _app(row, screenshot)
    values = {
        "taken_at": captured.isoformat() if captured else None,
        "added_date": added.isoformat() if added else None,
        "source_app": app,
        "source_app_bundle": bundle,
        "apple_timezone_name": _text(row.get("timezone_name")),
        "apple_timezone_offset": offset,
        "apple_favorite": _bool(row.get("favorite")),
        "apple_hidden": _bool(row.get("hidden")),
        "apple_screenshot": screenshot,
        "apple_albums_json": _labels(row.get("albums")),
        "apple_persons_json": _labels(row.get("persons")),
        "apple_place": _text(row.get("place")),
        **_coordinates(row.get("location")),
    }
    return Export(kind, _text(row.get("uuid")).casefold(), _text(row.get("existing_export_uuid")).casefold(),
                  sha, saved, name, size, _integer(row.get("device_filesize")), captured, values)


def discover_manifests(root: Path) -> list[Path]:
    # Separate metadata folders may be siblings of the library or of each device
    # folder inside a combined library. Stop at the first library level.
    patterns = ("*-apple-metadata", "OPPO-metadata")
    folders = [path for pattern in patterns for path in sorted(root.parent.glob(pattern))]
    with os.scandir(root) as entries:
        children = sorted(Path(entry.path) for entry in entries if entry.is_dir(follow_symlinks=False))
    for folder in children:
        if folder.name.casefold().endswith("-apple-metadata") or folder.name.casefold() == "oppo-metadata":
            folders.append(folder)
        else:
            folders.extend(path for pattern in patterns for path in sorted(folder.glob(pattern)) if not path.is_symlink())
    return list(dict.fromkeys(path for folder in folders if folder.is_dir() and not folder.is_symlink()
                              for path in sorted(folder.glob("*.json")) if path.is_file()))


def _manifest_rows(payload: Any) -> list:
    if isinstance(payload, dict):
        payload = payload.get("records")
    return payload if isinstance(payload, list) else []


def read_manifests(root: Path, paths: list[Path]) -> list[list[Export]]:
    discovered = paths or discover_manifests(root)
    batches = []
    loaded = set()
    for path in discovered:
        path = path.resolve()
        if path in loaded:
            continue
        loaded.add(path)
        try:
            rows = _manifest_rows(json.loads(path.read_text(encoding="utf-8-sig")))
        except (OSError, ValueError, RecursionError) as error:
            if paths:
                raise ValueError(f"无法读取 JSON 清单 {path.name}：{error}") from error
            continue
        batch = [record for row in rows if isinstance(row, dict) and (record := _normalize(row))]
        if batch:
            batches.append(batch)
        elif paths:
            raise ValueError(f"清单没有可匹配的 相册记录：{path.name}")
    if not batches:
        raise ValueError("未发现可用的 相册清单，请指定 JSON 文件路径")
    return batches


def _device(parts: tuple[str, ...]) -> str:
    if len(parts) < 2 or re.fullmatch(r"DCIM|[0-9]{3}[a-z0-9]{5}", parts[0], re.I):
        return ""
    return parts[0]


def _device_kind(value: str) -> str:
    match = re.search(r"ipad|iphone|mac|^oppo(?:$|[-_ ])", value, re.I)
    return match[0].casefold().strip(' -_') if match else ""


def _matches_time(left: datetime | None, right: datetime | None) -> bool:
    if left is None or right is None:
        return False
    if left.tzinfo is None or right.tzinfo is None:
        left, right = left.replace(tzinfo=None), right.replace(tzinfo=None)
    return abs((left - right).total_seconds()) <= 2


@dataclass
class Targets:
    paths: dict = field(default_factory=lambda: defaultdict(list))
    names: dict = field(default_factory=lambda: defaultdict(list))
    hashes: dict = field(default_factory=lambda: defaultdict(list))
    dates: dict = field(default_factory=dict)
    relative: dict = field(default_factory=dict)
    sizes: dict = field(default_factory=dict)
    images: set = field(default_factory=set)
    device: str = ""

    @classmethod
    def read(cls, db, source_id):
        targets = cls(device=_device_kind(_source_root(db, source_id).name))
        for sha, relative, size, kind, extension, taken in db.execute("""
            SELECT a.sha256, a.relative_path, a.size_bytes, a.media_kind, a.extension, m.taken_at
            FROM assets a LEFT JOIN asset_metadata m ON m.source_id=a.source_id AND m.sha256=a.sha256
            WHERE a.source_id=? AND a.state='active' ORDER BY a.relative_path
        """, (source_id,)):
            if not sha or (kind != "image" and extension.casefold() not in VIDEO_SUFFIXES):
                continue
            path = _path(relative)
            if not path:
                continue
            target = (sha, relative)
            targets.hashes[sha].append(target)
            targets.relative[target] = path
            targets.sizes[target] = size
            targets.dates[sha] = taken
            if kind == "image":
                targets.images.add(sha)
            parts = tuple(part.casefold() for part in path)
            for index in range(len(parts) - 1):
                targets.paths[parts[index:]].append(target)
            targets.names[(parts[-1], size)].append(target)
        return targets

    def resolve(self, record: Export):
        if record.sha:
            if not DIGEST.fullmatch(record.sha):
                return "unmatched", []
            return "sha256", self.hashes.get(record.sha, [])
        if record.path:
            parts = tuple(part.casefold() for part in record.path)
            if record.kind == "OPPO" and self.device == "oppo":
                parts = parts[1:]
            if len(parts) >= 2:
                candidates = self.paths.get(parts, [])
            else:
                expected = record.saved_size or record.size
                candidates = self.names.get((record.path[-1].casefold(), expected), [])
            if candidates:
                expected = record.saved_size or record.size
                return "suffix", [key for key in candidates if not expected or self.sizes[key] == expected]
        return "name_size", self.names.get((record.name, record.size), [])

    def compatible(self, candidates, record):
        compatible = []
        for key in candidates:
            target_device = _device_kind(_device(self.relative[key])) or self.device
            if (record.kind == "OPPO") != (target_device == "oppo"):
                continue
            if target_device == "ipad" and record.kind != "iPad":
                continue
            if target_device == "iphone" and record.kind == "iPad":
                continue
            compatible.append(key)
        return compatible

    def pick(self, candidates, record, trusted_dates):
        if len({sha for sha, _ in candidates}) <= 1:
            return candidates[0] if candidates else None
        timed = [key for key in candidates if any(
            _matches_time(record.captured, value) for value in trusted_dates.get(key[0], ())
        )]
        if len({sha for sha, _ in timed}) == 1:
            return timed[0]
        return None


def _combine(result: dict, incoming: dict) -> None:
    for key, value in incoming.items():
        if value is None or value == "" or value == []:
            continue
        if key.endswith("_json"):
            result[key] = list(dict.fromkeys([*result.get(key, []), *value]))
        else:
            result.setdefault(key, value)


def match_exports(targets: Targets, batches: list[list[Export]]) -> tuple[dict, Counter]:
    result = {}
    stats = Counter()
    linked = defaultdict(set)
    dates = defaultdict(list)
    for sha, taken in targets.dates.items():
        if stamp := _datetime(taken):
            dates[sha].append(stamp)

    def accept(target, record, method):
        sha = target[0]
        hints = [_device(targets.relative[target])]
        if method == "sha256":
            hints.extend(_device(targets.relative[key]) for key in targets.hashes[sha])
        hint = next((value for value in hints if _device_kind(value) == record.kind.casefold()), hints[0])
        _combine(result.setdefault(sha, {}), {**record.values, "apple_device_hint": hint or record.kind})
        if record.captured:
            dates[sha].append(record.captured)
        if record.uuid and record.kind == "Mac":
            linked[record.uuid].add(sha)
        stats[method] += 1

    exports = [record for batch in batches for record in batch]
    # Hash and relative-path evidence are processed first. A phone comparison
    # UUID supplements a matched Mac asset and never overrides a conflicting key.
    main = [row for row in exports if row.kind != "iPhone"]
    phones = [row for row in exports if row.kind == "iPhone"]
    for records in (main, phones):
        by_method = defaultdict(list)
        for record in records:
            method, candidates = targets.resolve(record)
            if method != "sha256" or record.kind == "OPPO":
                candidates = targets.compatible(candidates, record)
            paired = linked.get(record.linked_uuid, set()) if record.kind == "iPhone" and not record.sha else set()
            if len(paired) == 1:
                sha = next(iter(paired))
                if not targets.compatible(targets.hashes[sha], record) or (
                    candidates and sha not in {key[0] for key in candidates}
                ) or (dates[sha] and not any(_matches_time(record.captured, stamp) for stamp in dates[sha])):
                    stats["ambiguous"] += 1
                    continue
                method, candidates = "export_uuid", targets.hashes[sha]
            by_method[method].append((record, candidates))

        for method in ("sha256", "suffix", "export_uuid", "name_size", "unmatched"):
            staged = defaultdict(list)
            for record, candidates in by_method[method]:
                target = targets.pick(candidates, record, dates)
                if target:
                    staged[target[0]].append((target, record))
                else:
                    stats["ambiguous" if candidates else "unmatched"] += 1
            for sha, entries in staged.items():
                # Distinct weak claims to the same SHA may represent different
                # originals. With no independent date to resolve them, skip.
                identities = {record.uuid or (record.name, record.captured) for _, record in entries}
                if method in {"suffix", "name_size"} and len(identities) > 1:
                    timed = [item for item in entries if any(
                        _matches_time(item[1].captured, stamp) for stamp in dates[sha]
                    )]
                    chosen = timed if len(timed) == 1 else []
                    stats["ambiguous"] += len(entries) - len(chosen)
                    entries = chosen
                if method == "name_size" and sha in result:
                    # Avoid blending weak name-size claims from different devices.
                    compatible = [item for item in entries if any(
                        _matches_time(item[1].captured, stamp) for stamp in dates[sha]
                    )]
                    stats["ambiguous"] += len(entries) - len(compatible)
                    entries = compatible
                for target, record in entries:
                    accept(target, record, method)
    return result, stats


def _serialized(values):
    return {key: json.dumps(value, ensure_ascii=False) if key.endswith("_json") else value
            for key, value in values.items()}


def _write_metadata(db, source_id, sha, values):
    values = _serialized(values)
    standard = {key: values[key] for key in ("taken_at", "source_app", "gps_lat", "gps_lon") if key in values}
    existing = db.execute("""
        SELECT taken_at, source_app, gps_lat, gps_lon FROM asset_metadata WHERE source_id=? AND sha256=?
    """, (source_id, sha)).fetchone()
    if existing:
        if (existing["gps_lat"] is None) != (existing["gps_lon"] is None):
            anchor = "gps_lat" if existing["gps_lat"] is not None else "gps_lon"
            if anchor in standard and abs(existing[anchor] - standard[anchor]) > 0.0001:
                standard.pop("gps_lat", None)
                standard.pop("gps_lon", None)
        standard = {key: value for key, value in standard.items() if (
            not _has_date(existing[key]) if key == "taken_at" else existing[key] is None or existing[key] == ""
        )}
        if standard:
            db.execute("UPDATE asset_metadata SET " + ", ".join(f"{key}=?" for key in standard)
                       + " WHERE source_id=? AND sha256=?", (*standard.values(), source_id, sha))
    elif standard:
        columns = ", ".join(standard)
        placeholders = ", ".join("?" for _ in standard)
        db.execute(f"""
            INSERT INTO asset_metadata(source_id, sha256, status, extractor_version, extracted_at, {columns})
            VALUES (?, ?, 'ok', 0, ?, {placeholders})
        """, (source_id, sha, catalog.utc_now(), *standard.values()))

    extras = {key: values[key] for key in APPLE_FIELDS if key in values}
    if not extras:
        return bool(standard)
    existing = db.execute("SELECT * FROM apple_asset_metadata WHERE source_id=? AND sha256=?",
                          (source_id, sha)).fetchone()
    if existing is None:
        columns = ", ".join(extras)
        placeholders = ", ".join("?" for _ in extras)
        db.execute(f"INSERT INTO apple_asset_metadata(source_id, sha256, {columns}) VALUES (?, ?, {placeholders})",
                   (source_id, sha, *extras.values()))
        return True
    changes = {key: value for key, value in extras.items() if existing[key] is None or existing[key] == ""}
    for key in ("apple_albums_json", "apple_persons_json"):
        if key in extras and existing[key]:
            old = json.loads(existing[key])
            merged = list(dict.fromkeys([*old, *json.loads(extras[key])]))
            if merged != old:
                changes[key] = json.dumps(merged, ensure_ascii=False)
    if changes:
        db.execute("UPDATE apple_asset_metadata SET " + ", ".join(f"{key}=?" for key in changes)
                   + " WHERE source_id=? AND sha256=?", (*changes.values(), source_id, sha))
    return bool(standard or changes)


def detail_fields(db, source_id, sha):
    if "apple_asset_metadata" not in _tables(db):
        return {}
    row = db.execute("SELECT * FROM apple_asset_metadata WHERE source_id=? AND sha256=?",
                     (source_id, sha)).fetchone()
    return {key: row[key] for key in APPLE_FIELDS} if row else {}


def _tables(db):
    return {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def _source_root(db, source_id):
    return Path(db.execute("SELECT linux_root FROM sources WHERE id=?", (source_id,)).fetchone()[0])


def import_plan(db, source_id, paths):
    root = _source_root(db, source_id)
    batches = read_manifests(root, paths)
    targets = Targets.read(db, source_id)
    matches, counts = match_exports(targets, batches)
    new_dates = {sha for sha, values in matches.items()
                 if values.get("taken_at") and not _has_date(targets.dates.get(sha))}
    images = targets.images
    oppo_records = [record for batch in batches for record in batch if record.kind == "OPPO"]
    oppo_matches = [values for values in matches.values() if values.get("apple_device_hint") == "OPPO"]
    return matches, {
        **({"oppo": {"records": len(oppo_records), "matched": len(oppo_matches),
                     "recordsWithSourceApp": sum(bool(record.values.get("source_app_bundle")) for record in oppo_records),
                     "matchedWithSourceApp": sum(bool(values.get("source_app_bundle")) for values in oppo_matches),
                     "matchedWithAlbum": sum(bool(values.get("apple_albums_json")) for values in oppo_matches),
                     "matchedWithTakenAt": sum(bool(values.get("taken_at")) for values in oppo_matches)}} if oppo_records else {}),
        "manifests": len(batches), "records": sum(map(len, batches)),
        "eligible": len(targets.hashes), "matched": len(matches),
        "eligibleImages": len(images), "matchedImages": len(matches.keys() & images),
        "backfillTakenAt": len(new_dates), "backfillImageTakenAt": len(new_dates & images),
        "byMatch": dict(counts),
        "byApp": Counter(values["source_app"] for values in matches.values()
                         if "source_app" in values).most_common(25),
    }


# Only content-addressed data is portable. OCR sidecars, people/cluster IDs and
# manual review, classification and privacy state remain with their library.
REUSABLE = {
    "specialized_analysis": (("model_id", "model_revision", "preprocessing_version"), "analyzed_at",
        "AND d.status='succeeded' AND d.analysis_kind<>'text_safety_ocr' "
        "AND CASE WHEN json_valid(d.result_json) THEN json_type(d.result_json,'$.ocrSidecar') IS NULL ELSE 1 END"),
    "asset_embeddings": (("model_id",), "indexed_at", ""),
    "asset_color_spectrum": ((), "", ""),
    "perceptual_hashes": (("algorithm",), "computed_at", ""),
    "asset_colors": ((), "indexed_at", ""),
}


def _missing_result(table, keys):
    identity = " ".join(f"AND t.{key}=d.{key}" for key in keys)
    return f"NOT EXISTS (SELECT 1 FROM main.{table} t WHERE t.source_id=:source AND t.sha256=d.sha256 {identity})"


def _active_reuse_target():
    return """EXISTS (SELECT 1 FROM assets a WHERE a.source_id=:source
                      AND a.state='active' AND a.sha256=d.sha256)"""


def _reuse_eligibility(db, table, keys, extra):
    missing = _missing_result(table, keys)
    shared = shared_sha_sql(getattr(db, "sub_scope", ""), ":source", "d.sha256")
    return f"d.source_id<>:source {extra} AND {_active_reuse_target()}", missing, shared


def reuse_plan(db, source_id, limit=0):
    tables = _tables(db)
    queries = []
    for table, (keys, _, extra) in REUSABLE.items():
        if table not in tables:
            continue
        donors, missing, shared = _reuse_eligibility(db, table, keys, extra)
        queries.append(f"""
            SELECT d.sha256, ({missing}) AS missing, ({shared}) AS shared
            FROM main.{table} d WHERE {donors}
        """)
    eligible, existing, skipped = [], 0, 0
    if queries:
        union = " UNION ALL ".join(queries)
        for sha, missing, present, shared in db.execute(f"""
            SELECT sha256, max(missing), max(NOT missing), max(shared)
            FROM ({union}) GROUP BY sha256 ORDER BY sha256
        """, {"source": source_id}):
            existing += present
            if missing and shared:
                skipped += 1
            elif missing:
                eligible.append(sha)
    return eligible[:limit or None], {
        "matched": len(eligible), "existingCompatibleCount": existing, "scopeSkippedCount": skipped,
    }


def reuse_candidates(db, source_id, limit=0):
    return reuse_plan(db, source_id, limit)[0]


def reuse_analysis(db, source_id, shas, *, from_source_id=None):
    tables = _tables(db)
    result = {}
    for table, (keys, timestamp, extra) in REUSABLE.items():
        if table not in tables:
            continue
        columns = [row[1] for row in db.execute(f"PRAGMA main.table_info({table})") if row[1] not in ("id", "source_id")]
        bindings = {"source": source_id, "shas": json.dumps(shas), "donor": from_source_id}
        newest = f"d.{timestamp} DESC, " if timestamp else ""
        partition = ", ".join("d." + key for key in ("sha256", *keys))
        donors, missing, shared = _reuse_eligibility(db, table, keys, extra)
        selection = f"""
            SELECT d.*, row_number() OVER (
                PARTITION BY {partition} ORDER BY {newest}d.source_id
            ) AS donor_rank
            FROM json_each(:shas) wanted JOIN main.{table} d ON d.sha256=wanted.value
            WHERE {donors} AND (:donor IS NULL OR d.source_id=:donor) AND {missing} AND NOT ({shared})
        """
        if table == "asset_color_spectrum" and "ai_input_provenance" in tables:
            # Spectrum and its provenance must come from the same donor.
            db.execute(f"""
                WITH donors AS ({selection})
                INSERT INTO main.ai_input_provenance(source_id, sha256, tool_id, result_json)
                SELECT :source, d.sha256, p.tool_id, p.result_json FROM donors d
                JOIN main.ai_input_provenance p ON p.sha256=d.sha256 AND p.source_id=d.source_id AND p.tool_id='color-spectrum'
                WHERE d.donor_rank=1 ON CONFLICT DO NOTHING
            """, bindings)
            result["ai_input_provenance"] = db.execute("SELECT changes()").fetchone()[0]
        col_sql = ", ".join(columns)
        db.execute(f"""
            WITH donors AS ({selection})
            INSERT INTO main.{table}(source_id, {col_sql})
            SELECT :source, {col_sql} FROM donors WHERE donor_rank=1 ON CONFLICT DO NOTHING
        """, bindings)
        result[table] = db.execute("SELECT changes()").fetchone()[0]
    return result


def _manifest_options(parameters):
    values = parameters.get("manifestPaths", "")
    if not isinstance(values, str) or len(values) > 8192:
        raise ValueError("清单路径应为文本，总长不得超过 8192 字符")
    paths = [line.strip() for line in values.splitlines() if line.strip()]
    if len(paths) > 16:
        raise ValueError("每次最多指定 16 份清单")
    return [local_path(path) for path in paths]


def _command(reuse=False):
    def build(manager, spec, parameters, limit):
        command = [sys.executable, str(Path(__file__).resolve()), "--database", manager.database,
                   "--source-identity", manager.source_identity, "--limit", str(limit), "--apply"]
        if reuse:
            return [*command, "--reuse-analysis"]
        for path in _manifest_options(parameters):
            command.extend(["--manifest", str(path)])
        return command
    return build


def tool_spec(catalog_tool):
    return (
        catalog_tool(
            id=IMPORT, group="整理与诊断", label="导入相册元数据 · Apple / OPPO",
            note="从 Mac、iPad、iPhone 与 OPPO 导出清单补齐已扫描内容的拍摄与入库信息。",
            allow_full=True, manifest_paths=True, command=_command(),
            plan=lambda db, source, params: import_plan(db, source, _manifest_options(params))[1]["matched"],
        ),
        catalog_tool(
            id=REUSE, group="整理与诊断", label="沿用相同文件的分析结果",
            note="其他图库里有一模一样的文件时，补齐已有的分析结果，省去重复处理。",
            allow_full=True, manifest_paths=False, command=_command(reuse=True),
            plan=lambda db, source, params: len(reuse_candidates(db, source)),
        ),
    )


def run(database, identity, paths, *, apply=False, reuse=False, limit=0, immutable=False):
    if type(limit) is not int or limit < 0:
        raise ValueError("处理数量必须为非负整数")
    database = Path(database).expanduser().resolve(strict=True)
    if immutable:
        wal = database.with_name(database.name + "-wal")
        if apply or (wal.exists() and wal.stat().st_size):
            raise ValueError("不可变模式仅用于无待提交 WAL 记录的只读快照")
    uri = database.as_uri() + ("?mode=ro&immutable=1" if immutable else "?mode=ro")
    reader = sqlite3.connect(uri, uri=True, timeout=30) if immutable else worker_connection(database, readonly=True)
    with closing(reader) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        source_id = catalog.get_source_id(db, identity)
        if reuse:
            candidates, report = reuse_plan(db, source_id, limit if apply else 0)
            report["planned"] = len(candidates)
        else:
            matches, report = import_plan(db, source_id, paths)
    if not apply:
        return report

    started = time.monotonic()
    db, _ = catalog.connect_database(str(database))
    with closing(db), db:
        db.execute("BEGIN IMMEDIATE")
        if reuse:
            report["copied"] = reuse_analysis(db, source_id, candidates)
        else:
            db.execute(SCHEMA)
            selected = sorted(matches)
            if limit:
                selected = selected[:limit]
            active_shas = {row[0] for row in db.execute(
                "SELECT DISTINCT sha256 FROM assets WHERE source_id=? AND state='active'", (source_id,),
            )}
            report["updated"] = sum(_write_metadata(db, source_id, sha, matches[sha])
                                    for sha in selected if sha in active_shas)
    task = REUSE if reuse else IMPORT
    count = len(candidates) if reuse else len(selected)
    elapsed = time.monotonic() - started
    if reuse:
        timing_events.progress(count, total=count, written=sum(report["copied"].values()),
                               skipped=report["scopeSkippedCount"], failed=0, written_by_type=report["copied"])
    else:
        timing_events.progress(count, total=count, written=report["updated"], failed=0)
    timing_events.run(analysis_kind=task, task=task, status="succeeded", total_seconds=elapsed)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", required=True, type=Path)
    parser.add_argument("--source-identity", required=True)
    parser.add_argument("--manifest", action="append", default=[], type=Path)
    parser.add_argument("--reuse-analysis", action="store_true")
    parser.add_argument("--limit", type=int, default=0)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--apply", action="store_true")
    mode.add_argument("--dry-run", action="store_true")
    parser.add_argument("--immutable", action="store_true", help="Read a quiescent snapshot without touching WAL/SHM")
    args = parser.parse_args()
    try:
        result = run(args.database, args.source_identity, args.manifest, apply=args.apply,
                     reuse=args.reuse_analysis, limit=args.limit, immutable=args.immutable)
    except (OSError, ValueError, sqlite3.Error) as error:
        parser.error(str(error))
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
