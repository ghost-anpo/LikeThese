from contextlib import closing, redirect_stdout
from dataclasses import replace
from io import StringIO
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "wsl"))
import ai_tool_registry
import ai_tool_runner
import catalog
import florence_tagger as florence
import input_provenance
import review_server


class FlorenceTaggerTests(unittest.TestCase):
    def test_normalized_bilingual_tags_and_scene_word_boundaries(self):
        tags = florence.make_tags([" CAR ", "car", "dog", "unknown prop", ""], "A street by a parkway.")["tags"]
        self.assertEqual(tags, [
            {"en": "car", "zh": "汽车", "kind": "object"},
            {"en": "dog", "zh": "狗", "kind": "object"},
            {"en": "unknown prop", "zh": "", "kind": "object"},
            {"en": "street", "zh": "街道", "kind": "scene"},
        ])

    def test_registration_search_and_resume(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "source"
            source.mkdir()
            Image.new("RGB", (120, 90), "tan").save(source / "fixture.jpg")
            database = root / "catalog.sqlite3"
            catalog.command_scan(SimpleNamespace(database=database, source=source, source_identity="florence-test"))
            marker = florence.make_tags(["car"], "A quiet city.")
            spec = replace(ai_tool_registry.TOOLS[florence.TASK], prepare=None,
                           analyze=lambda _: input_provenance.AnalysisOutput({**marker, "provider": "test"}, (96, 96)))
            kwargs = dict(database=database, source_identity="florence-test", source_root=source,
                          preview_root=root / "preview", hq_cache_root=root / "hq")
            with redirect_stdout(StringIO()):
                self.assertEqual(ai_tool_runner.run_tool(spec, limit=1, **kwargs)["indexed"], 1)
                self.assertEqual(ai_tool_runner.run_tool(spec, limit=0, **kwargs)["attempted"], 0)
            with closing(catalog.connect_database(database)[0]) as db:
                self.assertEqual(florence.pending(db, 1, processed_width=100),
                                 [db.execute("SELECT sha256 FROM assets").fetchone()[0]])
                sha = db.execute("SELECT sha256 FROM assets").fetchone()[0]
                details = florence.detail(db, 1, sha)
                self.assertEqual(details["input_provenance"]["source_tier"], "original")
                self.assertEqual(details["input_provenance"]["processed_width"], 96)
                self.assertEqual(details["input_provenance"]["processed_height"], 96)
            app = review_server.ReviewApplication({
                "host": "127.0.0.1", "port": 0, "token": "unit-florence-token-1234567890abcdef",
                "database": str(database), "sourceIdentity": "florence-test", "previewRoot": str(root / "preview"),
                "taxonomyPath": str(ROOT / "config/taxonomy.json"), "windowsEntry": str(ROOT / "image-library.ps1"),
                "runtimeRoot": str(root / "runtime"),
            })
            self.assertIn(florence.TASK, {task["name"] for task in app.tasks.task_catalog()})
            self.assertEqual(app.store.get_gallery_item(sha, v2_detail=True)["toolDetails"][0]["tags"], marker["tags"])
            for term in ("car", "汽车", "城市"):
                gallery = app.store.list_gallery("all", "", "", term, "recent", 10, 0)
                self.assertEqual([item["sha256"] for item in gallery["items"]], [sha])

    def test_preflight_reports_missing_offline_model(self):
        with patch.object(florence, "model_directory", return_value=None), patch.object(
            florence, "runtime_available", return_value=True,
        ):
            self.assertIn(florence.MODEL_ID, florence.preflight()[0])
