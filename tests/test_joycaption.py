from __future__ import annotations

import importlib.util
import sys
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
WSL = ROOT / "wsl"
if str(WSL) not in sys.path:
    sys.path.insert(0, str(WSL))

CATALOG_SPEC = importlib.util.spec_from_file_location("catalog", WSL / "catalog.py")
assert CATALOG_SPEC is not None and CATALOG_SPEC.loader is not None
catalog = importlib.util.module_from_spec(CATALOG_SPEC)
CATALOG_SPEC.loader.exec_module(catalog)
sys.modules["catalog"] = catalog

SPEC = importlib.util.spec_from_file_location("joycaption", WSL / "joycaption.py")
assert SPEC is not None and SPEC.loader is not None
joycaption = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(joycaption)


class JoyCaptionEvidenceTests(unittest.TestCase):
    def test_generation_profile_is_pinned_and_greedy(self) -> None:
        self.assertRegex(joycaption.REPOSITORY_REVISION, r"^[0-9a-f]{40}$")
        self.assertFalse(joycaption.GENERATION["doSample"])
        self.assertEqual(joycaption.GENERATION["numBeams"], 1)
        self.assertTrue(joycaption.QUANTIZATION["loadIn4Bit"])
        self.assertEqual(
            joycaption.PROFILE["descriptionPersistence"], "verbatim-model-output"
        )

    def test_rule34_tag_parser_preserves_raw_and_normalizes_search_tags(self) -> None:
        parsed = joycaption.parse_tags(
            "Character: Foo Bar, explicit, EXPLICIT, artist:Jane Doe, invalid tag!, "
            "meta:highres"
        )
        self.assertEqual(
            [item["name"] for item in parsed],
            [
                "character:foo_bar",
                "explicit",
                "artist:jane_doe",
                "invalid_tag",
                "meta:highres",
            ],
        )
        self.assertEqual(parsed[0]["raw"], "Character: Foo Bar")


if __name__ == "__main__":
    unittest.main()
