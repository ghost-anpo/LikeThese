#!/usr/bin/env python3
"""Create a consistent SQLite snapshot for the local image library backup."""

from __future__ import annotations

import argparse
import json
import sqlite3


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", required=True)
    parser.add_argument("--destination", required=True)
    arguments = parser.parse_args()

    source = sqlite3.connect(f"file:{arguments.source}?mode=ro", uri=True)
    try:
        destination = sqlite3.connect(arguments.destination)
        try:
            source.backup(destination)
        finally:
            destination.close()
        schema_version = int(source.execute("PRAGMA user_version").fetchone()[0])
        journal_mode = str(source.execute("PRAGMA journal_mode").fetchone()[0])
    finally:
        source.close()

    print(json.dumps({"schemaVersion": schema_version, "journalMode": journal_mode}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
