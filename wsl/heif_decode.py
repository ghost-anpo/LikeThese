#!/usr/bin/env python3
"""Tolerant HEIC/HEIF decoding shared by every local pipeline.

Some Apple-format files reference auxiliary images (depth, tone map) that are
missing or malformed. libheif 1.17+ rejects the whole file in that case, while
the primary image data is intact. This helper retries the decode with the
`auxl` references renamed to an inert type on a temporary copy, so the broken
auxiliary graph is ignored. Originals are never modified.
"""

from __future__ import annotations

import argparse
import shutil
import struct
import subprocess
import sys
import tempfile
from pathlib import Path
from rendered_pixels import visible_pixels

from platform_compat import fast_temp_dir


AUXL = b"auxl"
INERT = b"zzzz"


def _box_at(buffer: bytes | bytearray, offset: int, end: int) -> tuple[int, bytes, int] | None:
    end = min(end, len(buffer))
    if offset < 0 or offset + 8 > end:
        return None
    size, box_type = struct.unpack_from(">I4s", buffer, offset)
    header = 8
    if size == 1:
        header = 16
        if offset + header > end:
            return None
        size = struct.unpack_from(">Q", buffer, offset + 8)[0]
    elif size == 0:
        size = end - offset
    if size < header or offset + size > end:
        return None
    return size, box_type, header


def _find_box(
    buffer: bytes | bytearray, kind: bytes, start: int = 0, end: int | None = None,
) -> tuple[int, int, int] | None:
    end = len(buffer) if end is None else end
    offset = start
    while (box := _box_at(buffer, offset, end)) is not None:
        size, box_type, header = box
        if box_type == kind:
            return offset, size, header
        offset += size
    return None


def patch_auxl_references(data: bytes) -> tuple[bytes, int]:
    """Rename `auxl` reference entries so libheif skips the broken auxiliary graph."""
    buffer = bytearray(data)
    meta = _find_box(buffer, b"meta")
    if meta is None:
        return bytes(buffer), 0
    meta_start = meta[0] + meta[2] + 4
    meta_end = meta[0] + meta[1]
    iref = _find_box(buffer, b"iref", meta_start, meta_end)
    if iref is None:
        return bytes(buffer), 0
    offset, size, header = iref
    limit = offset + size
    cursor = offset + header + 4
    changed = 0
    while (entry := _box_at(buffer, cursor, limit)) is not None:
        entry_size, entry_type, entry_header = entry
        if entry_size < entry_header + 2:
            break
        if entry_type == AUXL:
            buffer[cursor + 4:cursor + 8] = INERT
            changed += 1
        cursor += entry_size
    return bytes(buffer), changed


def _run(command: list[str], timeout: int = 180) -> bool:
    try:
        result = subprocess.run(command, capture_output=True, timeout=timeout, check=False)
    except (OSError, subprocess.SubprocessError):
        return False
    return result.returncode == 0


def decode_with_pillow_heif(source: Path, target: Path, quality: int = 95, thumbnail_size: int = 0) -> bool:
    """Try the libheif bundled with pillow-heif (handles Apple 10-bit/48MP HEIC)."""
    from PIL import Image

    try:
        import pillow_heif
        pillow_heif.register_heif_opener()
        with Image.open(source) as img:
            img = visible_pixels(img)
            if thumbnail_size and thumbnail_size > 0:
                img.thumbnail((thumbnail_size, thumbnail_size))
            img.save(target, format="JPEG", quality=quality)
        return target.is_file()
    except Image.DecompressionBombError:
        raise
    except (ImportError, OSError, ValueError, RuntimeError, SyntaxError):
        return False


def _decode_with_venv(source: Path, target: Path, quality: int, thumbnail_size: int) -> bool:
    venv_py = Path.home() / ".local/share/image-library/venvs/face-cluster/bin/python"
    if venv_py.is_file():
        script = (
            "import sys, pillow_heif; from PIL import Image; sys.path.insert(0, sys.argv[5]); from rendered_pixels import visible_pixels; "
            "pillow_heif.register_heif_opener(); "
            "im = visible_pixels(Image.open(sys.argv[1])); "
            "sz = int(sys.argv[4]); "
            "im.thumbnail((sz, sz)) if sz > 0 else None; "
            "im.save(sys.argv[2], format='JPEG', quality=int(sys.argv[3]))"
        )
        if _run([str(venv_py), "-c", script, str(source), str(target), str(quality), str(thumbnail_size), str(Path(__file__).resolve().parent)]) and target.is_file():
            return True
    return False


def decode_heif(source: Path, target: Path, quality: int = 95, thumbnail_size: int = 0) -> bool:
    """Decode a HEIC/HEIF into a JPEG, tolerating broken auxiliary references."""
    target.parent.mkdir(parents=True, exist_ok=True)
    if decode_with_pillow_heif(source, target, quality, thumbnail_size):
        return True
    if shutil.which("heif-convert"):
        if _run(["heif-convert", "--quiet", "--quality", str(quality), str(source), str(target)]) and target.is_file():
            return True
        try:
            patched, changed = patch_auxl_references(source.read_bytes())
        except OSError:
            patched, changed = b"", 0
        if changed:
            with tempfile.TemporaryDirectory(prefix="image-library-heif-", dir=fast_temp_dir()) as directory:
                patched_path = Path(directory) / "patched.heic"
                patched_path.write_bytes(patched)
                if _run(["heif-convert", "--quiet", "--quality", str(quality), str(patched_path), str(target)]) and target.is_file():
                    return True
    if _decode_with_venv(source, target, quality, thumbnail_size):
        return True
    if thumbnail_size and shutil.which("heif-thumbnailer"):
        if _run(["heif-thumbnailer", "-s", str(thumbnail_size), str(source), str(target)]) and target.is_file():
            return True
    if shutil.which("ffmpeg"):
        if _run([
            "ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
            "-i", str(source), "-frames:v", "1", str(target),
        ]) and target.is_file():
            return True
    return False


def main() -> int:
    parser = argparse.ArgumentParser(description="Tolerant local HEIC/HEIF to JPEG decode")
    parser.add_argument("--input", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--quality", type=int, default=95)
    parser.add_argument("--thumbnail-size", type=int, default=0)
    arguments = parser.parse_args()
    success = decode_heif(
        Path(arguments.input), Path(arguments.output),
        quality=arguments.quality, thumbnail_size=arguments.thumbnail_size,
    )
    return 0 if success else 1


if __name__ == "__main__":
    raise SystemExit(main())
