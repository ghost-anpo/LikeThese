#!/usr/bin/env python3
"""Compatibility entry point for the Apple metadata importer."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

try:
    from apple_metadata_importer import BUNDLE_TO_LABEL, NAME_NORMALIZE, _app, run
except ModuleNotFoundError:  # imported through the wsl package
    from .apple_metadata_importer import BUNDLE_TO_LABEL, NAME_NORMALIZE, _app, run


def normalize_source_app(record):
    return _app(record, record.get("screenshot") is True)[0]


def import_metadata(database: Path, source_identity: str, apple_json: Path):
    result = run(database, source_identity, [apple_json], apply=True)
    return {"matched": result["matched"], "byApp": result["byApp"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", required=True, type=Path)
    parser.add_argument("--source-identity", required=True)
    parser.add_argument("--apple-json", required=True, type=Path)
    args = parser.parse_args()
    print(json.dumps(import_metadata(args.database, args.source_identity, args.apple_json), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
