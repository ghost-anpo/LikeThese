"""Prepare the platform-specific FFmpeg and FFprobe pair inside the core environment."""

from contextlib import redirect_stdout
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
import subprocess
import sys


def prepare():
    if sys.prefix == sys.base_prefix:
        raise RuntimeError("需要图库虚拟环境")
    release = "0.5.0"
    try:
        installed = version("portable-ffmpeg-full")
    except PackageNotFoundError:
        installed = None
    if installed != release:
        print("首次准备视频工具 FFmpeg 和 FFprobe…", file=sys.stderr, flush=True)
        subprocess.run(
            [sys.executable, "-I", "-m", "pip", "install", "--only-binary=:all:",
             "--disable-pip-version-check", "--retries", "1", f"portable-ffmpeg-full=={release}"],
            stdout=sys.stderr, check=True, timeout=100,
        )
    from portable_ffmpeg import get_ffmpeg

    ffmpeg, ffprobe = get_ffmpeg()
    for program in (ffmpeg, ffprobe):
        subprocess.run([program, "-version"], stdout=subprocess.DEVNULL, check=True, timeout=6)
    return Path(ffmpeg).parent


if __name__ == "__main__":
    with redirect_stdout(sys.stderr):
        directory = prepare()
    print(directory)
