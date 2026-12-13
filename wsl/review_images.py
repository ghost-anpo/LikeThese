from __future__ import annotations

import math
import mimetypes
import os
import shutil
import subprocess
import tempfile
import heif_decode
from pathlib import Path
from rendered_pixels import visible_pixels
from typing import Any
from platform_compat import fast_temp_dir
from review_common import SHA256_RE


class ReviewImages:
    def ensure_thumbnail(self, sha256: str, force: bool = False) -> Path:
        target = self.thumbnail_root / f"{sha256}.jpg"
        if not force and self._valid_jpeg(target):
            return target
        with self.thumbnail_lock:
            if not force and self._valid_jpeg(target):
                return target
            target.unlink(missing_ok=True)
            source = self.store.source_path(sha256)
            from thumb_prewarm import render_thumbnail

            try:
                render_thumbnail(source, target, 720, 85)
                if self._valid_jpeg(target):
                    return target
            except (OSError, ValueError):
                pass  # Unsupported image formats and videos can still use FFmpeg.
            descriptor, temporary_name = tempfile.mkstemp(prefix=f".{sha256}.", suffix=".jpg", dir=self.thumbnail_root)
            os.close(descriptor)
            temporary = Path(temporary_name)
            try:
                if source.suffix.lower() in {".heic", ".heif"} and heif_decode.decode_with_pillow_heif(
                    source, temporary, thumbnail_size=720,
                ):
                    os.replace(temporary, target)
                    return target
                if source.suffix.lower() in {".heic", ".heif"} and (
                    shutil.which("heif-convert") or shutil.which("heif-thumbnailer") or shutil.which("ffmpeg")
                ):
                    with tempfile.TemporaryDirectory(
                        prefix="image-library-review-heif-", dir=fast_temp_dir(),
                    ) as directory:
                        primary = Path(directory) / "primary.jpg"
                        decoded_ok = heif_decode.decode_heif(source, primary, quality=95)
                        if decoded_ok and primary.is_file() and shutil.which("ffmpeg"):
                            resized = subprocess.run([
                                "ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
                                "-i", str(primary),
                                "-vf", "scale=720:720:force_original_aspect_ratio=decrease",
                                "-frames:v", "1", "-map_metadata", "-1", "-pix_fmt", "yuvj420p",
                                str(temporary),
                            ], capture_output=True, timeout=60, check=False)
                            if resized.returncode == 0 and self._valid_jpeg(temporary):
                                os.replace(temporary, target)
                                return target
                commands: list[list[str]] = []
                if source.suffix.lower() in {".heic", ".heif"} and shutil.which("heif-thumbnailer"):
                    commands.append(["heif-thumbnailer", "-s", "720", str(source), str(temporary)])
                if shutil.which("ffmpeg"):
                    commands.append([
                        "ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
                        "-i", str(source), "-vf", "scale=720:720:force_original_aspect_ratio=decrease",
                        "-frames:v", "1", "-map_metadata", "-1", "-pix_fmt", "yuvj420p", str(temporary),
                    ])
                for command in commands:
                    temporary.unlink(missing_ok=True)
                    result = subprocess.run(command, capture_output=True, timeout=60, check=False)
                    if result.returncode == 0 and self._valid_jpeg(temporary):
                        os.replace(temporary, target)
                        return target
                raise RuntimeError("本地缩略图生成失败")
            finally:
                temporary.unlink(missing_ok=True)

    def inspect_images(self, body: dict, *, sheet: bool) -> bytes:
        """Return only visible pixels, without paths, embedded metadata or persistent sheets."""
        from io import BytesIO
        from PIL import Image, ImageDraw

        hashes = body.get("shas") if sheet else [body.get("sha256")]
        if (not isinstance(hashes, list) or not 1 <= len(hashes) <= 12
                or not all(isinstance(h, str) and SHA256_RE.fullmatch(h) for h in hashes)):
            raise ValueError("请提供有效的图片指纹，每批最多 12 张")
        size = body.get("size", 640 if sheet else 2048)
        if type(size) is not int or not 128 <= size <= (1024 if sheet else 4096):
            raise ValueError("预览尺寸超出范围")
        crop = body.get("crop")
        if crop is not None:
            if (sheet or not isinstance(crop, list) or len(crop) != 4
                    or not all(type(v) in (float, int) and 0 <= v <= 1 for v in crop)
                    or not (crop[0] < crop[2] and crop[1] < crop[3])):
                raise ValueError("单张裁切范围应为左、上、右、下四个 0 到 1 的相对坐标")
        columns = body.get("columns", min(3, len(hashes)))
        if sheet and (type(columns) is not int or not 1 <= columns <= 4):
            raise ValueError("对照图支持 1 到 4 列")

        # Limit simultaneous full-resolution decodes across all library contexts.
        with self.inspection_lock:
            self.store.require_inspectable(hashes)
            if sheet:
                columns = min(columns, len(hashes))
                height = size + 32
                canvas = Image.new("RGB", (columns * size, math.ceil(len(hashes) / columns) * height), "#18191c")
                draw = ImageDraw.Draw(canvas)
            for index, sha in enumerate(hashes):
                original, _ = self.original_image(sha)
                with Image.open(original) as source:
                    if source.width * source.height > 80_000_000:
                        raise ValueError("图片过大，无法生成复核图")
                    frame = visible_pixels(source)
                if crop:
                    left, top, right, bottom = crop
                    frame = frame.crop((math.floor(left * frame.width), math.floor(top * frame.height),
                                        math.ceil(right * frame.width), math.ceil(bottom * frame.height)))
                frame.thumbnail((size, size), Image.Resampling.LANCZOS)
                if sheet:
                    x, y = index % columns * size, index // columns * height
                    canvas.paste(frame, (x + (size - frame.width) // 2, y + (size - frame.height) // 2))
                    draw.text((x + 8, y + size + 5), f"{index + 1:02d}  {sha[:10]}", fill="white", font_size=18)
                else:
                    canvas = frame
            data = BytesIO()
            canvas.info.clear()
            canvas.save(data, "JPEG", quality=92, subsampling=0)
            self.store.require_inspectable(hashes)
            return data.getvalue()

    def sanitized_image(self, sha256: str, fmt: str = "png", *, clipboard: bool = False) -> tuple[bytes, str, str]:
        """Return a metadata-stripped (no EXIF/GPS/XMP/IPTC) copy in memory without touching originals."""
        import io
        from PIL import Image

        if clipboard:
            item = self.store.get_gallery_item(sha256, "safe", v2_detail=True)
            if item.get("visualRating") != "safe" or item.get("ocrPrivacy") is not False:
                raise FileNotFoundError("当前照片不允许复制")
        original, content_type = self.original_image(sha256, False)
        if content_type.startswith("video/"):
            raise ValueError("视频暂不支持去隐私图片复制")
        fmt_norm = "jpg" if fmt.lower() in {"jpg", "jpeg"} else "png"
        with Image.open(original) as im:
            transposed = visible_pixels(im, keep_alpha=fmt_norm == "png")
            transposed.info.clear()
            icc = im.info.get("icc_profile")
            buffer = io.BytesIO()
            if fmt_norm == "jpg":
                save_kwargs: dict[str, Any] = {"format": "JPEG", "quality": 94, "subsampling": 0}
                if icc:
                    save_kwargs["icc_profile"] = icc
                transposed.save(buffer, **save_kwargs)
                mime = "image/jpeg"
                ext = "jpg"
            else:
                save_kwargs = {"format": "PNG", "compress_level": 4}
                if icc:
                    save_kwargs["icc_profile"] = icc
                transposed.save(buffer, **save_kwargs)
                mime = "image/png"
                ext = "png"
        return buffer.getvalue(), mime, f"{sha256[:12]}_clean.{ext}"

    def original_image(self, sha256: str, force: bool = False) -> tuple[Path, str]:
        """Return a browser-readable original; HEIC/HEIF is decoded locally at full resolution."""
        source = self.store.source_path(sha256)
        extension = source.suffix.lower()
        video_types = {
            ".mp4": "video/mp4", ".webm": "video/webm",
            ".mov": "video/quicktime", ".m4v": "video/mp4",
        }
        if extension in video_types:
            return source, video_types[extension]
        if extension not in {".heic", ".heif"}:
            return source, mimetypes.guess_type(source.name)[0] or "application/octet-stream"
        target = self.full_resolution_root / f"{sha256}.jpg"
        if not force and self.detail_cache.hit(target, self._valid_jpeg):
            return target, "image/jpeg"
        with self.thumbnail_lock:
            if not force and self.detail_cache.hit(target, self._valid_jpeg):
                return target, "image/jpeg"
            target.unlink(missing_ok=True)
            descriptor, temporary_name = tempfile.mkstemp(
                prefix=f".{sha256}.", suffix=".jpg", dir=self.full_resolution_root,
            )
            os.close(descriptor)
            temporary = Path(temporary_name)
            try:
                if heif_decode.decode_with_pillow_heif(source, temporary, quality=100):
                    os.replace(temporary, target)
                    self.detail_cache.published()
                    return target, "image/jpeg"
                if shutil.which("heif-convert") or shutil.which("heif-thumbnailer") or shutil.which("ffmpeg"):
                    with tempfile.TemporaryDirectory(prefix="image-library-detail-heif-", dir=fast_temp_dir()) as directory:
                        decoded_target = Path(directory) / "primary.jpg"
                        decoded_ok = heif_decode.decode_heif(source, decoded_target, quality=100)
                        decoded_candidates = [decoded_target, *sorted(Path(directory).glob("primary-*.jpg"))]
                        primary = next((path for path in decoded_candidates if self._valid_jpeg(path)), None)
                        if decoded_ok and primary is not None and shutil.which("ffmpeg"):
                            stripped = subprocess.run([
                                "ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
                                "-i", str(primary), "-frames:v", "1", "-map_metadata", "-1",
                                "-map_chapters", "-1", "-q:v", "1", "-pix_fmt", "yuvj420p",
                                str(temporary),
                            ], capture_output=True, timeout=180, check=False)
                            if stripped.returncode == 0 and self._valid_jpeg(temporary):
                                os.replace(temporary, target)
                                self.detail_cache.published()
                                return target, "image/jpeg"
                if shutil.which("ffmpeg"):
                    temporary.unlink(missing_ok=True)
                    result = subprocess.run([
                        "ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
                        "-i", str(source), "-frames:v", "1", "-map_metadata", "-1",
                        "-q:v", "1", "-pix_fmt", "yuvj420p", str(temporary),
                    ], capture_output=True, timeout=180, check=False)
                    if result.returncode == 0 and self._valid_jpeg(temporary):
                        os.replace(temporary, target)
                        self.detail_cache.published()
                        return target, "image/jpeg"
                raise RuntimeError("HEIC/HEIF 全分辨率本地解码失败")
            finally:
                temporary.unlink(missing_ok=True)

    @staticmethod
    def _valid_jpeg(path: Path) -> bool:
        if not path.is_file() or path.is_symlink() or path.stat().st_size < 4:
            return False
        with path.open("rb") as stream:
            return stream.read(3) == b"\xff\xd8\xff"
