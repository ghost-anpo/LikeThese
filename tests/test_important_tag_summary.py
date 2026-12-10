from __future__ import annotations

import importlib.util
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "image_library_important_tag_summary", ROOT / "wsl" / "important_tag_summary.py"
)
assert SPEC is not None and SPEC.loader is not None
summary = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(summary)


class ImportantTagSummaryTests(unittest.TestCase):
    def test_summary_is_deterministic_deduplicated_and_bounded(self) -> None:
        tags = [
            {"name": "cat", "score": 0.91},
            {"name": "indoor", "score": 0.87},
            {"name": "sleeping", "score": 0.84},
            {"name": "Cat", "score": 0.82},
            {"name": "photo", "score": 0.99},
            *({"name": f"attribute_{index}", "score": 0.7 - index / 100}
              for index in range(30)),
        ]
        first = summary.summarize_tag_scores(tags)
        second = summary.summarize_tag_scores(reversed(tags))
        self.assertEqual(first, second)
        self.assertLessEqual(len(first), summary.MAX_SUMMARY_TAGS)
        self.assertEqual(sum(tag["name"].lower() == "cat" for tag in first), 1)
        self.assertNotIn("photo", {tag["name"] for tag in first})
        self.assertRegex(summary.policy_fingerprint(), r"^[0-9a-f]{64}$")


if __name__ == "__main__":
    unittest.main()
