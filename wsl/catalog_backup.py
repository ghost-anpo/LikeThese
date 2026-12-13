#!/usr/bin/env python3
"""Create a consistent SQLite snapshot for the local image library backup."""

from __future__ import annotations

import argparse
from contextlib import closing
import json
from pathlib import Path
import sqlite3


def snapshot(source: Path, destination: Path) -> dict:
    with closing(sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True)) as original:
        with closing(sqlite3.connect(destination)) as target:
            original.backup(target)
        return {
            "schemaVersion": original.execute("PRAGMA user_version").fetchone()[0],
            "journalMode": original.execute("PRAGMA journal_mode").fetchone()[0],
        }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", required=True)
    parser.add_argument("--destination", required=True)
    arguments = parser.parse_args()

    print(json.dumps(snapshot(Path(arguments.source), Path(arguments.destination))))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
