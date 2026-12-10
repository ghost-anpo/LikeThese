from __future__ import annotations

import importlib.util
import struct
import sys
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "wsl"))
SPEC = importlib.util.spec_from_file_location(
    "image_library_heif_decode", ROOT / "wsl" / "heif_decode.py"
)
assert SPEC is not None and SPEC.loader is not None
heif_decode = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(heif_decode)


def make_iref(entries: list[tuple[bytes, int, list[int]]]) -> bytes:
    body = b"\x00\x00\x00\x00"
    for ref_type, from_id, targets in entries:
        size = 10 + 2 * len(targets)
        body += struct.pack(">I", size) + ref_type + struct.pack(">H", from_id)
        body += b"".join(struct.pack(">H", target) for target in targets)
    return struct.pack(">I", 8 + len(body)) + b"iref" + body


def make_meta(iref_bytes: bytes) -> bytes:
    payload = b"\x00\x00\x00\x00" + iref_bytes
    return struct.pack(">I", 8 + len(payload)) + b"meta" + payload


class HeifDecodeTests(unittest.TestCase):
    def test_patch_auxl_references_rewrites_only_auxl(self) -> None:
        iref = make_iref([
            (b"auxl", 46, [2, 124]),
            (b"dimg", 46, [1, 2, 3]),
            (b"auxl", 97, [2, 46, 124]),
        ])
        data = b"\x00\x00\x00\x08ftyp" + make_meta(iref) + b"\x00\x00\x00\x08mdat"
        patched, changed = heif_decode.patch_auxl_references(data)
        self.assertEqual(changed, 2)
        self.assertEqual(len(patched), len(data))
        self.assertEqual(patched.count(b"auxl"), 0)
        self.assertEqual(patched.count(b"dimg"), 1)
        self.assertEqual(patched.count(heif_decode.INERT), 2)

    def test_patch_auxl_references_keeps_files_without_auxl(self) -> None:
        iref = make_iref([(b"dimg", 46, [1, 2])])
        data = b"\x00\x00\x00\x08ftyp" + make_meta(iref) + b"\x00\x00\x00\x08mdat"
        patched, changed = heif_decode.patch_auxl_references(data)
        self.assertEqual(changed, 0)
        self.assertEqual(patched, data)

    def test_patch_auxl_references_tolerates_missing_iref(self) -> None:
        data = b"\x00\x00\x00\x08ftyp" + make_meta(b"") + b"\x00\x00\x00\x08mdat"
        patched, changed = heif_decode.patch_auxl_references(data)
        self.assertEqual(changed, 0)
        self.assertEqual(patched, data)

    def test_patch_auxl_references_tolerates_truncated_extended_headers(self) -> None:
        for remaining in range(8):
            with self.subTest(remaining=remaining):
                for data in (
                    bytes.fromhex("000000016d657461") + bytes(remaining),
                    make_meta(b"\x00\x00\x00\x01iref" + bytes(remaining)) + b"\x00\x00\x00\x08mdat",
                    make_meta(struct.pack(">I4sI", 20 + remaining, b"iref", 0)
                              + b"\x00\x00\x00\x01auxl" + bytes(remaining)),
                ):
                    self.assertEqual(heif_decode.patch_auxl_references(data), (data, 0))

    def test_patch_auxl_references_tolerates_malformed_boxes(self) -> None:
        cases = (
            b"\x00\x00\x00\x08met",
            struct.pack(">I4s", 4, b"meta"),
            struct.pack(">I4sQ", 1, b"meta", 15),
            struct.pack(">I4sQ", 1, b"meta", 100),
            make_meta(struct.pack(">I4s", 100, b"iref")),
            make_meta(struct.pack(">I4sI", 20, b"iref", 0) + struct.pack(">I4s", 4, b"auxl")),
        )
        for data in cases:
            with self.subTest(data=data):
                self.assertEqual(heif_decode.patch_auxl_references(data), (data, 0))


if __name__ == "__main__":
    unittest.main()
