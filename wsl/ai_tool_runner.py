"""Run registered image analysis tools with resumable writes and timing."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import importlib.util
import json
from pathlib import Path
import sqlite3
import subprocess
import os
import sys
from tempfile import TemporaryDirectory
import time

from PIL import Image

import catalog
from library_scope import worker_connection
import hq_cache
import input_provenance
from input_provenance import AnalysisOutput
import timing_events
from worker_handoff import ResultBatches, WorkerHandoff


def upgrade_options(parameters):
    tier = parameters.get("sourceTier") or None
    if tier is not None and tier not in ("original", "hq_cache", "thumbnail"):
        raise ValueError("未知输入来源")
    width = parameters.get("processedWidth")
    if width in (None, ""):
        return tier, None
    if type(width) not in (int, str) or not str(width).isdecimal() or int(width) < 1:
        raise ValueError("处理宽度必须为正整数")
    return tier, int(width)


def default_command(manager, spec, parameters, limit, *, python=None):
    classification = catalog.normalize_classification_scope(
        parameters.get("classification"), spec.default_classification,
    )
    command = [
        python or ("/usr/bin/python3" if os.name == "nt" else sys.executable), str(Path(__file__).resolve()), spec.id,
        "--database", manager.database, "--source-identity", manager.source_identity,
        "--source-root", manager._source_linux_root(), "--preview-root", manager.preview_root,
        "--classification", classification, "--limit", str(limit),
        "--hq-cache-root", str(manager.hq_cache_root),
    ]
    tier, width = upgrade_options(parameters)
    if tier:
        command.extend(["--source-tier", tier])
    if width is not None:
        command.extend(["--processed-width", str(width)])
    return command


def dependencies(*modules):
    return [module for module in modules if importlib.util.find_spec(module) is None]


def prepare_tool_catalog(database, spec):
    with closing(worker_connection(database)) as db, db:
        spec.setup(db)
        db.execute(input_provenance.SCHEMA)


def run_tool(spec, database, source_identity, source_root, preview_root, limit=0, workers=4,
             classification=None, source_tier=None, processed_width=None, hq_cache_root=None, worker_run=None):
    if limit < 0 or workers < 1 or (limit == 0 and not spec.allow_full):
        raise ValueError("invalid limit or worker count")
    source_tier, processed_width = upgrade_options({"sourceTier": source_tier, "processedWidth": processed_width})
    classification = catalog.normalize_classification_scope(classification, spec.default_classification)
    counts = dict(attempted=0, indexed=0, failed=0, hq=0, thumbnail=0, original=0)
    started = time.monotonic()
    database = Path(database).expanduser().resolve(strict=True)
    if worker_run is None:
        prepare_tool_catalog(database, spec)
        with TemporaryDirectory(prefix="image-library-tool-") as directory:
            run = Path(directory) / "worker"
            handoff = WorkerHandoff(database, run)
            command, _ = handoff.prepare(["--database", str(database)], {})
            with handoff.collecting():
                return run_tool(spec, command[1], source_identity, source_root, preview_root, limit,
                                workers, classification, source_tier, processed_width, hq_cache_root, run)
    errors = (OSError, ValueError, subprocess.SubprocessError)
    timing = dict(analysis_kind=spec.module, task=spec.id, profile_key=spec.id)
    with closing(worker_connection(database, readonly=True)) as db, ResultBatches(
        db, worker_run, ("asset_color_spectrum", "ai_input_provenance")
    ) as output:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        source_id = catalog.get_source_id(db, source_identity)
        pending = spec.pending(db, source_id, classification, source_tier, processed_width)
        total = min(len(pending), limit) if limit else len(pending)
        if total and spec.prepare is not None:
            with timing_events.StageTimer(stage="load", **timing):
                spec.prepare()

        def analyze(sha, originals):
            candidates = [
                ("hq_cache", hq_cache.hq_cache_path(sha, hq_cache_root)),
                ("thumbnail", preview_root / "thumbs" / f"{sha}.jpg"),
            ]
            if spec.module == "color_spectrum" and source_tier is None:
                candidates.reverse()
            for root, relative in originals:
                path = catalog.existing_content_path(root, relative)
                if path and path.suffix.lower() in catalog.IMAGE_EXTENSIONS:
                    candidates.append(("original", path))
            if source_tier:
                tiers = ("thumbnail", "hq_cache", "original")
                candidates = sorted(candidates, key=lambda pair: -tiers.index(pair[0]))
                candidates = [(tier, path) for tier, path in candidates
                              if tiers.index(tier) >= tiers.index(source_tier)]
            for tier, path in candidates:
                try:
                    if not path.is_file() or (tier == "original" and catalog.hash_file(path) != sha):
                        continue
                    with input_provenance.open_image(path, tier, spec.max_side) as (image, provenance):
                        if spec.module == "color_spectrum" and tier == "thumbnail":
                            if max(image.size) < spec.max_side:
                                continue
                        output = spec.analyze(image)
                        if not isinstance(output, AnalysisOutput):
                            output = AnalysisOutput(output, image.size)
                        if processed_width and output.processed_size[0] < processed_width:
                            continue
                        result = input_provenance.result_with_provenance(
                            output.result, provenance, *output.processed_size,
                        )
                        return result
                except Image.DecompressionBombError:
                    return timing_events.IMAGE_TOO_LARGE
                except errors:
                    continue
            return None

        with ThreadPoolExecutor(max_workers=workers) as executor:
            for offset in range(0, total, 32):
                batch_started = time.monotonic()
                batch = pending[offset:min(total, offset + 32)]
                jobs = {}
                for sha in batch:
                    originals = [(root, relative) for _, root, relative in
                                 catalog.content_path_candidates(db, source_id, source_root, sha)]
                    jobs[sha] = executor.submit(analyze, sha, originals)
                results = [(sha, job.result()) for sha, job in jobs.items()]
                seconds_per_item = (time.monotonic() - batch_started) / len(batch)
                for sha, result in results:
                    counts["attempted"] += 1
                    status = "succeeded"
                    if result == timing_events.IMAGE_TOO_LARGE:
                        counts["skipped"] = counts.get("skipped", 0) + 1
                        status = "skipped"
                    elif result is None:
                        counts["failed"] += 1
                        status = "failed"
                    elif db.execute("SELECT 1 FROM assets WHERE source_id=? AND sha256=? AND state='active'",
                                    (source_id, sha)).fetchone():
                        with output.writing():
                            spec.save(output.db, source_id, sha, result)
                            input_provenance.save_provenance(output.db, source_id, sha, spec.id, result)
                        counts["indexed"] += 1
                        tier = result["input_provenance"]["source_tier"]
                        counts["hq" if tier == "hq_cache" else tier] += 1
                    else:
                        counts["skipped"] = counts.get("skipped", 0) + 1
                        status = "skipped"
                    timing_events.item(**timing, index=counts["attempted"], total=total,
                                       status=status, seconds=seconds_per_item, sha256=sha,
                                       error_code=timing_events.IMAGE_TOO_LARGE if result == timing_events.IMAGE_TOO_LARGE else "")
                print(json.dumps(counts), flush=True)
    elapsed = time.monotonic() - started
    timing_events.run(**timing, status="failed" if counts["failed"] else "succeeded", total_seconds=elapsed)
    return dict(counts, elapsedSeconds=round(elapsed, 3), status="complete")


def main(tool=None):
    from ai_tool_registry import TOOLS, ToolSpec

    image_tools = {name: spec for name, spec in TOOLS.items() if isinstance(spec, ToolSpec)}
    parser = argparse.ArgumentParser(description=__doc__)
    if tool is None:
        parser.add_argument("tool", choices=image_tools)
    parser.add_argument("--database", required=True)
    parser.add_argument("--worker-run", required=True, type=Path)
    parser.add_argument("--source-identity", required=True)
    parser.add_argument("--source-root", required=True, type=Path)
    parser.add_argument("--preview-root", required=True, type=Path)
    parser.add_argument("--hq-cache-root", type=Path)
    parser.add_argument("--classification", choices=("all", "categorized", "uncategorized"))
    parser.add_argument("--source-tier", choices=("original", "hq_cache", "thumbnail"))
    parser.add_argument("--processed-width", type=int)
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--workers", type=int, default=4)
    args = vars(parser.parse_args())
    tool = tool or args.pop("tool")
    try:
        counts = run_tool(image_tools[tool], **args)
    except (OSError, ValueError, sqlite3.Error) as error:
        parser.error(str(error))
    print(json.dumps(counts), flush=True)
    return int(counts["failed"] > 0)


if __name__ == "__main__":
    raise SystemExit(main())
