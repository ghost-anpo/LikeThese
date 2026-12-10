from __future__ import annotations

import hashlib
import sys
import tempfile
import unittest
from argparse import Namespace
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "wsl"))

WORKER_IMPORT_ERROR = ""
try:
    import catalog  # noqa: E402
    import joycaption  # noqa: E402
    import metadata_scanner  # noqa: E402
    import perceptual_hash  # noqa: E402
    import photo_safety_scanner  # noqa: E402
    import ram_tagger  # noqa: E402
    import text_scanner  # noqa: E402
    import text_semantics  # noqa: E402
    import wd_tagger  # noqa: E402
except Exception as error:  # noqa: BLE001 - optional heavy model deps
    WORKER_IMPORT_ERROR = f"{type(error).__name__}: {error}"


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


CATEGORIZED = "done.jpg"
UNCATEGORIZED_PENDING = "pending.png"
UNCATEGORIZED_DEFERRED = "deferred.jpg"
PAYLOADS = {
    CATEGORIZED: b"worker-categorized",
    UNCATEGORIZED_PENDING: b"worker-pending",
    UNCATEGORIZED_DEFERRED: b"worker-deferred",
}


class WorkerClassificationFixture(unittest.TestCase):
    """Synthetic catalog that exercises the manual organization axis per worker."""

    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.source = self.root / "source"
        self.source.mkdir()
        self.database = self.root / "catalog.sqlite3"
        self.identity = "synthetic-worker-source"
        for name, payload in PAYLOADS.items():
            (self.source / name).write_bytes(payload)
        catalog.command_scan(Namespace(
            database=str(self.database), source=str(self.source), source_identity=self.identity,
        ))
        connection, _ = catalog.connect_database(str(self.database))
        try:
            source_id = catalog.get_source_id(connection, self.identity)
            decisions = {
                CATEGORIZED: ("photo", "done"),
                UNCATEGORIZED_PENDING: (None, "pending"),
                UNCATEGORIZED_DEFERRED: (None, "deferred"),
            }
            for name, (category, status) in decisions.items():
                basis = "manual" if category else None
                connection.execute(
                    """INSERT INTO organization_state(
                           source_id, sha256, category, status, basis, note, updated_at)
                       VALUES (?, ?, ?, ?, ?, NULL, ?)""",
                    (source_id, digest(PAYLOADS[name]), category, status, basis, catalog.utc_now()),
                )
            # OCR evidence so the sidecar-only semantic worker has real candidates.
            for name in PAYLOADS:
                connection.execute(
                    """INSERT INTO specialized_analysis(
                           source_id, sha256, model_id, model_revision, preprocessing_version,
                           provider, status, analyzed_at, analysis_kind,
                           result_schema_version, result_json)
                       VALUES (?, ?, 'synthetic-ocr', 'rev', 1, 'synthetic', 'succeeded', ?,
                               'text_safety_ocr', 1,
                               json_object('ocrSidecar', json_object('relativePath', ?)))""",
                    (source_id, digest(PAYLOADS[name]), catalog.utc_now(), name + ".ocr.json"),
                )
            connection.commit()
        finally:
            connection.close()

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def connect(self):
        return catalog.connect_database(str(self.database))

    def expected(self, classification: str) -> set[str]:
        if classification == "categorized":
            return {digest(PAYLOADS[CATEGORIZED])}
        return {
            digest(PAYLOADS[UNCATEGORIZED_PENDING]),
            digest(PAYLOADS[UNCATEGORIZED_DEFERRED]),
        }


@unittest.skipIf(WORKER_IMPORT_ERROR, f"worker model dependencies unavailable: {WORKER_IMPORT_ERROR}")
class WorkerParserTests(unittest.TestCase):
    def parse(self, module, launch: list[str], classification: str | None) -> Namespace:
        command = [*launch, "analyze", "--source-identity", "unused"]
        if classification is not None:
            command.extend(["--classification", classification])
        return module.build_parser().parse_args(command)

    def assert_accepts_classification(self, module, launch: list[str]) -> None:
        self.assertEqual(self.parse(module, launch, None).classification, "uncategorized")
        self.assertEqual(self.parse(module, launch, "categorized").classification, "categorized")
        self.assertEqual(self.parse(module, launch, "all").classification, "all")

    def test_wd_tagger(self) -> None:
        self.assert_accepts_classification(wd_tagger, ["--model-dir", "model"])

    def test_ram_tagger(self) -> None:
        self.assert_accepts_classification(ram_tagger, ["--model-dir", "model"])

    def test_joycaption(self) -> None:
        self.assert_accepts_classification(joycaption, ["--model-dir", "model"])

    def test_metadata_scanner(self) -> None:
        self.assert_accepts_classification(metadata_scanner, [])

    def test_perceptual_hash(self) -> None:
        self.assert_accepts_classification(perceptual_hash, [])

    def test_photo_safety_scanner(self) -> None:
        self.assert_accepts_classification(
            photo_safety_scanner, ["--model", "nudenet", "--model-dir", "model"],
        )

    def test_text_scanner(self) -> None:
        self.assert_accepts_classification(text_scanner, [
            "--detection-model-dir", "det", "--recognition-model-dir", "rec",
            "--rules", "rules.json", "--output-root", "out", "--sidecar-root", "side",
        ])

    def test_text_semantics(self) -> None:
        self.assert_accepts_classification(text_semantics, [
            "--sidecar-root", "side", "--safety-model-dir", "safety",
            "--privacy-model-dir", "privacy",
        ])


@unittest.skipIf(WORKER_IMPORT_ERROR, f"worker model dependencies unavailable: {WORKER_IMPORT_ERROR}")
class WorkerSelectionTests(WorkerClassificationFixture):
    def base(self, **overrides) -> Namespace:
        values = {
            "sha256": None, "album": "", "input_path": "", "extension": None,
            "force": True, "random": False, "limit": 1000, "scope": "active",
            "all_content": True, "classification": "uncategorized",
        }
        values.update(overrides)
        return Namespace(**values)

    @staticmethod
    def selected(rows) -> set[str]:
        return {str(row["sha256"]) for row in rows}

    def run_worker(self, name: str, connection, source_id: int, classification: str):
        arguments = self.base(classification=classification)
        if name == "photo_safety_scanner":
            return photo_safety_scanner.select_candidates(
                connection, source_id, arguments, "synthetic-model", "rev",
            )
        if name == "text_scanner":
            return text_scanner.select_candidates(
                connection, source_id, self.base(classification=classification, extension=["jpg", "png"]),
                "rev",
            )
        return {
            "wd_tagger": wd_tagger.select_candidates,
            "ram_tagger": ram_tagger.select_candidates,
            "joycaption": joycaption.select_candidates,
            "metadata_scanner": metadata_scanner.select_candidates,
            "perceptual_hash": perceptual_hash.select_candidates,
            "text_semantics": text_semantics.select_candidates,
        }[name](connection, source_id, arguments)

    def test_every_specialized_worker_intersects_the_manual_axis(self) -> None:
        workers = [
            "wd_tagger", "ram_tagger", "joycaption", "metadata_scanner",
            "perceptual_hash", "photo_safety_scanner", "text_scanner", "text_semantics",
        ]
        connection, _ = self.connect()
        try:
            source_id = catalog.get_source_id(connection, self.identity)
            for name in workers:
                with self.subTest(worker=name):
                    uncategorized = self.selected(
                        self.run_worker(name, connection, source_id, "uncategorized")
                    )
                    categorized = self.selected(
                        self.run_worker(name, connection, source_id, "categorized")
                    )
                    everything = self.selected(
                        self.run_worker(name, connection, source_id, "all")
                    )
                    self.assertEqual(uncategorized, self.expected("uncategorized"), name)
                    self.assertEqual(categorized, self.expected("categorized"), name)
                    self.assertEqual(everything, uncategorized | categorized, name)
        finally:
            connection.close()

    def test_manual_sha_selection_is_not_blocked_by_the_axis(self) -> None:
        connection, _ = self.connect()
        try:
            source_id = catalog.get_source_id(connection, self.identity)
            sha256 = digest(PAYLOADS[CATEGORIZED])
            arguments = self.base(
                sha256=sha256, classification="uncategorized", all_content=False,
            )
            rows = wd_tagger.select_candidates(connection, source_id, arguments)
            self.assertEqual(self.selected(rows), {sha256})
        finally:
            connection.close()


if __name__ == "__main__":
    unittest.main()
