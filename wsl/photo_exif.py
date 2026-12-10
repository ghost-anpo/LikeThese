"""Read inspector metadata without decoding or writing image pixels."""

import json
import subprocess
import sys
from io import BytesIO
from pathlib import Path

from PIL import ExifTags, Image, ImageCms

HEIF_SUFFIXES = {".heic", ".heif"}


def capture_tags(path: Path, include_gps: bool) -> dict[str, str]:
    if path.suffix.lower() in HEIF_SUFFIXES:
        try:
            import pillow_heif
        except ImportError:
            python = Path.home() / ".local/share/image-library/venvs/face-cluster/bin/python"
            if not python.is_file():
                return {}
            try:
                output = subprocess.check_output(
                    [str(python), __file__, str(path), "1" if include_gps else "0"],
                    stderr=subprocess.DEVNULL,
                    timeout=5,
                )
                return json.loads(output)
            except (OSError, ValueError, subprocess.SubprocessError):
                return {}
        pillow_heif.register_heif_opener()

    try:
        with Image.open(path) as image:
            exif = image.getexif()
            tags = {**exif, **exif.get_ifd(0x8769)}
            tags.pop(0x8769, None)
            tags.pop(0x8825, None)
            tags.pop(0xA005, None)
            readable = {
                ExifTags.TAGS.get(tag, str(tag)): str(value)[:500]
                for tag, value in list(tags.items())[:128] if not isinstance(value, bytes)
            }
            if profile := image.info.get("icc_profile"):
                try:
                    description = ImageCms.getProfileDescription(BytesIO(profile)).strip()
                    if description:
                        readable["ColorProfile"] = description[:500]
                except (OSError, ValueError, ImageCms.PyCMSError):
                    pass
            if include_gps:
                for tag, value in exif.get_ifd(0x8825).items():
                    if tag == 5 and isinstance(value, bytes):
                        value = int.from_bytes(value, "big")
                    if not isinstance(value, bytes):
                        readable[ExifTags.GPSTAGS.get(tag, f"GPS {tag}")] = str(value)[:500]
            return readable
    except (OSError, ValueError, SyntaxError):
        return {}


if __name__ == "__main__":
    print(json.dumps(capture_tags(Path(sys.argv[1]), sys.argv[2] == "1")))
