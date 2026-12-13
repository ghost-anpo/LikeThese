import json
import io
import hashlib
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from contextlib import closing, redirect_stdout
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "wsl"))

import ocr_semantic_index as osi
import catalog
import review_server
import semantic_index


def line(text, x1, y1, x2, y2, confidence=0.9):
    return {
        "text": text,
        "confidence": confidence,
        "bbox": [[x1, y1], [x2, y1], [x2, y2], [x1, y2]],
    }


class PersistentIndexTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        source = self.root / "images"
        source.mkdir()
        self.ocr_root = self.root / "images.ocr"
        self.ocr_root.mkdir()
        self.database = self.root / "catalog.sqlite3"
        self.index = self.root / "ocr-index.sqlite3"
        self.target = hashlib.sha256(b"target image").hexdigest()
        self.noise = hashlib.sha256(b"noise image").hexdigest()
        for name, data in (("target.jpg", b"target image"), ("noise.jpg", b"noise image")):
            (source / name).write_bytes(data)
        with redirect_stdout(io.StringIO()):
            catalog.command_scan(SimpleNamespace(database=str(self.database), source=str(source), source_identity="fixture"))
        with closing(sqlite3.connect(self.database)) as db, db:
            self.source_id = catalog.get_source_id(db, "fixture")
            for sha, name in ((self.target, "target.jpg"), (self.noise, "noise.jpg")):
                db.execute(
                    """INSERT INTO specialized_analysis
                       (source_id, sha256, model_id, model_revision, preprocessing_version,
                        provider, status, analyzed_at, analysis_kind, result_json)
                       VALUES (?, ?, 'fixture', '1', 1, 'test', 'succeeded', 'now', 'text_safety_ocr', ?)""",
                    (self.source_id, sha, json.dumps({"ocrSidecar": {"relativePath": name + ".ocr.json"}})),
                )
        self.write_sidecar("target.jpg", self.target, "荷物の受け取り番号 AX-2025-Z9")
        self.write_sidecar("noise.jpg", self.noise, "公開商品一覧 instructions")
        self.encoded = []

    def write_sidecar(self, name, sha, text):
        path = self.ocr_root / (name + ".ocr.json")
        path.write_text(json.dumps({"sha256": sha, "lines": [line(text, 1, 2, 8, 5)]}), encoding="utf-8")
        return path

    def encode_documents(self, texts, batch_size):
        self.encoded.extend(texts)
        return [[1, 0] if "荷物" in text else [0, 1] for text in texts]

    def build(self, **options):
        with redirect_stdout(io.StringIO()):
            return osi.build_index(
                self.database, "fixture", self.index, performance_tier="full",
                encoder_factory=lambda _: self, **options,
            )

    def test_core_rejects_index_inside_photo_source(self):
        with closing(sqlite3.connect(self.database)) as catalog_db:
            source = Path(catalog_db.execute("SELECT linux_root FROM sources WHERE id=?", (self.source_id,)).fetchone()[0])
        index = source / "unsafe.sqlite3"
        with self.assertRaisesRegex(ValueError, "原图目录之外"):
            osi.build_index(self.database, "fixture", index, encoder_factory=lambda _: self)
        self.assertFalse(index.exists())


if __name__ == "__main__":
    unittest.main()
