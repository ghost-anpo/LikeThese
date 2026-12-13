"""Shared video sampling and content-addressed frame cache."""

from __future__ import annotations

import io
import json
import math
import os
import subprocess
import tempfile
from fractions import Fraction
from pathlib import Path
from typing import TYPE_CHECKING
from zipfile import BadZipFile, ZipFile

from platform_compat import lock_file

if TYPE_CHECKING:
    from PIL import Image

VIDEO_EXTENSIONS = (".mov", ".mp4", ".m4v", ".webm", ".mkv", ".avi")
CLIPSTRAL_FRAMES = 8
BLUE_EYE_FRAMES = 6
PROFILES = ((CLIPSTRAL_FRAMES, 768), (BLUE_EYE_FRAMES, 640))
CACHE_ROOT = Path(os.environ.get('IMAGE_LIBRARY_VIDEO_FRAME_CACHE', Path.home() / ".local/share/image-library/video-frames-v1"))


def _sample_times(duration: float, count: int) -> list[float]:
    if not math.isfinite(duration) or duration <= 0:
        raise ValueError("无法确定视频时长")
    return [duration * (index + 0.5) / count for index in range(count)]


def _times(duration, count, fractions):
    if fractions is None:
        return _sample_times(duration, count)
    if not math.isfinite(duration) or duration <= 0:
        raise ValueError("Cannot determine video duration")
    return [duration * fraction for fraction in fractions]


def _resize_frame(image: Image.Image, max_side: int) -> Image.Image:
    from PIL import Image

    width, height = image.size
    longest = max(width, height)
    if longest <= max_side:
        return image
    return image.resize(
        (max(1, round(width * max_side / longest)), max(1, round(height * max_side / longest))),
        Image.Resampling.LANCZOS,
    )


def _av_frames(path: Path, count: int, max_side: int, *, fractions=None, sizes=None) -> list[Image.Image]:
    import av

    with av.open(str(path)) as container:
        stream = container.streams.video[0]
        time_base = float(stream.time_base)
        duration = float(stream.duration or 0) * time_base
        if duration <= 0:
            duration = float(container.duration or 0) / av.time_base
        start = stream.start_time or 0
        frames = []
        for seconds, side in zip(_times(duration, count, fractions), sizes or [max_side] * count, strict=True):
            target = start + round(seconds / time_base)
            container.seek(target, stream=stream, backward=True, any_frame=False)
            selected = None
            for frame in container.decode(stream):
                selected = frame
                if frame.pts is None or frame.pts >= target:
                    break
            if selected is None:
                raise ValueError("找不到指定时刻的视频画面")
            image = selected.to_image()
            rotation = getattr(selected, "rotation", None)
            if rotation is None:
                rotation = float(stream.metadata.get("rotate", 0))
            if rotation:
                image = image.rotate(rotation, expand=True)
            frames.append(_resize_frame(image, side))
        return frames


def _ffmpeg_frames(path: Path, count: int, max_side: int, *, fractions=None, sizes=None) -> list[Image.Image]:
    from PIL import Image

    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
         "stream=duration:format=duration", "-of", "json", str(path)],
        check=True, capture_output=True, timeout=30,
    )
    metadata = json.loads(probe.stdout)
    stream = next(iter(metadata.get("streams", [])), {})
    duration = stream.get("duration") or "0"
    if duration == "N/A" or float(duration) <= 0:
        duration = metadata.get("format", {}).get("duration", "0")

    def read_frame(seconds: float, max_side: int) -> Image.Image | None:
        result = subprocess.run(
            ["ffmpeg", "-nostdin", "-v", "error", "-threads", "1", "-ss", f"{seconds:.6f}",
             "-i", str(path), "-map", "0:v:0", "-frames:v", "1", "-an",
             "-vf", f"scale=w='min(iw,{max_side})':h='min(ih,{max_side})':force_original_aspect_ratio=decrease",
             "-threads", "1", "-f", "image2pipe", "-vcodec", "png", "pipe:1"],
            check=True, capture_output=True, timeout=30,
        )
        if result.stdout:
            with Image.open(io.BytesIO(result.stdout)) as image:
                return image.convert("RGB")
        return None

    frames = []
    for seconds, side in zip(_times(float(duration), count, fractions), sizes or [max_side] * count, strict=True):
        frame = read_frame(seconds, side)
        if frame is None:
            # An accurate seek can land after the last presentation timestamp.
            frame = frames[-1].copy() if sizes is None and frames else read_frame(0, side)
        if frame is None:
            raise ValueError("无法读取视频画面")
        frames.append(frame)
    return frames


def extract_video_frames(
    path: str | Path, num_frames: int = CLIPSTRAL_FRAMES, max_side: int = 768,
    *, sha256: str | None = None,
) -> list[Image.Image]:
    if num_frames < 1 or max_side < 1:
        raise ValueError("抽取帧数和画面尺寸必须大于零")
    path = Path(path).resolve()
    if sha256 is not None and (num_frames, max_side) in PROFILES:
        return _cached_profile(path, sha256, (num_frames, max_side))
    try:
        return _av_frames(path, num_frames, max_side)
    except (ImportError, OSError, ValueError, IndexError, TypeError, RuntimeError):
        return _ffmpeg_frames(path, num_frames, max_side)


def _cached_profile(path, sha256, profile):
    """Populate both default midpoint schedules together; dispense exact profile inputs."""
    if len(sha256) != 64 or any(ch not in "0123456789abcdef" for ch in sha256):
        raise ValueError("Invalid video SHA-256")
    target = CACHE_ROOT / sha256[:2] / f"{sha256}.zip"
    target.parent.mkdir(parents=True, exist_ok=True)
    lock = target.with_suffix(".lock")
    with lock.open("a+b") as stream:
        lock_file(stream, blocking=True)
        try:
            with ZipFile(target) as archive:
                from PIL import Image

                count, side = profile
                images = []
                for index in range(count):
                    with Image.open(io.BytesIO(archive.read(f"{count}-{side}-{index}.png"))) as frame:
                        images.append(frame.convert("RGB"))
                return images
        except (OSError, KeyError, BadZipFile):
            pass
        schedule = {(count, side): [Fraction(2*i+1, 2*count) for i in range(count)]
                    for count, side in PROFILES}
        fractions = sorted({item for profile in schedule.values() for item in profile})
        sizes = [max(side for (_, side), points in schedule.items() if point in points) for point in fractions]
        try:
            frames = _av_frames(path, len(fractions), 768, fractions=fractions, sizes=sizes)
        except (ImportError, OSError, ValueError, IndexError, TypeError, RuntimeError):
            frames = _ffmpeg_frames(path, len(fractions), 768, fractions=fractions, sizes=sizes)
        frame_by_time = dict(zip(fractions, frames, strict=True))
        profiles = {
            (count, side): [_resize_frame(frame_by_time[point], side) for point in points]
            for (count, side), points in schedule.items()
        }
        with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as stream:
            temporary = Path(stream.name)
        try:
            with ZipFile(temporary, "w") as archive:
                for (count, side), images in profiles.items():
                    for index, image in enumerate(images):
                        payload = io.BytesIO()
                        image.save(payload, "PNG", compress_level=1)
                        archive.writestr(f"{count}-{side}-{index}.png", payload.getvalue())
            os.replace(temporary, target)
        finally:
            temporary.unlink(missing_ok=True)
        return profiles[profile]
