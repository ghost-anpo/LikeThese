"""Platform-specific operations used by the review core and workers."""

import ctypes
import errno
import os
import subprocess
import sys
import threading
import time
from pathlib import Path, PurePosixPath, PureWindowsPath

if os.name == "nt":
    import msvcrt
else:
    import fcntl


def default_data_root():
    if local := os.environ.get("IMAGE_LIBRARY_LOCAL_DATA"):
        return Path(local)
    if os.name == "nt":
        root = Path(os.environ["LOCALAPPDATA"]) / "image-library"
        # Keep the stable launcher path while giving workers the physical drive.
        if os.path.lexists(root) and not root.is_dir():
            raise OSError(f"图库数据目录不可用，请检查磁盘连接：{root}")
        return root.resolve()
    if sys.platform == "darwin":
        return Path.home() / "Library/Application Support/image-library"
    return Path.home() / ".local/share/image-library"


def worker_model_root():
    value = os.environ.get("IMAGE_LIBRARY_WORKER_ROOT")
    return (Path(value) if value else default_data_root()) / "models"


def local_model(name, repo):
    path = worker_model_root() / name
    return str(path) if path.is_dir() else repo


def torch_device(torch):
    if torch.cuda.is_available():
        return "cuda"
    return "mps" if torch.backends.mps.is_available() else "cpu"


def torch_inference_dtype(torch, device):
    if device == "cuda" and torch.cuda.is_bf16_supported():
        return torch.bfloat16
    return torch.float32 if device == "cpu" else torch.float16


def onnx_providers(runtime, *, coreml=True):
    available = runtime.get_available_providers()
    return [provider for provider in ("CUDAExecutionProvider", "CoreMLExecutionProvider", "CPUExecutionProvider")
            if provider in available and (coreml or provider != "CoreMLExecutionProvider")]


def lock_file(stream, blocking):
    if os.name == "nt":
        stream.seek(0)
        try:
            msvcrt.locking(stream.fileno(), msvcrt.LK_LOCK if blocking else msvcrt.LK_NBLCK, 1)
        except OSError as error:
            if not blocking and error.errno == errno.EACCES:
                raise BlockingIOError(error.errno, error.strerror) from error
            raise
    else:
        fcntl.flock(stream.fileno(), fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB))


def unlock_file(stream):
    if os.name == "nt":
        stream.seek(0)
        msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
    else:
        fcntl.flock(stream.fileno(), fcntl.LOCK_UN)


def fast_temp_dir():
    shared_memory = Path("/dev/shm")
    return shared_memory if shared_memory.is_dir() else None


def cpu_busy():
    """Sample host load between background batches, outside the task lock."""
    if os.name != "nt":
        return os.getloadavg()[0] >= (os.cpu_count() or 1)

    def times():
        idle, kernel, user = (ctypes.c_ulonglong() for _ in range(3))
        if not ctypes.windll.kernel32.GetSystemTimes(
                ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)):
            raise ctypes.WinError()
        return idle.value, kernel.value + user.value

    idle, total = times()
    time.sleep(0.3)
    new_idle, new_total = times()
    return new_idle - idle < (new_total - total) * 0.25


def lower_thread_priority():
    if os.name == "nt":
        kernel = ctypes.windll.kernel32
        kernel.GetCurrentThread.restype = ctypes.c_void_p
        kernel.SetThreadPriority(ctypes.c_void_p(kernel.GetCurrentThread()), -2)
    elif sys.platform == "darwin":
        qos_class_background = 0x09
        ctypes.CDLL("/usr/lib/libSystem.B.dylib").pthread_set_qos_class_self_np(qos_class_background, 0)
    else:
        os.setpriority(os.PRIO_PROCESS, threading.get_native_id(), 19)


def to_wsl_path(value):
    path = PureWindowsPath(value)
    if len(path.drive) == 2 and path.is_absolute():
        return str(PurePosixPath("/mnt", path.drive[0].lower(), *path.parts[1:]))
    if path.drive.casefold().startswith(("\\\\wsl.localhost\\", "\\\\wsl$\\")):
        return str(PurePosixPath("/", *path.parts[1:]))
    return str(value)


def to_windows_path(value):
    path = PurePosixPath(value)
    if len(path.parts) >= 3 and path.parts[:2] == ("/", "mnt") and len(path.parts[2]) == 1:
        return str(PureWindowsPath(path.parts[2].upper() + ":\\", *path.parts[3:]))
    return str(value)


def worker_executable(path, wsl_prefix):
    if wsl_prefix:
        return subprocess.run([*wsl_prefix, "test", "-x", to_wsl_path(path)], check=False).returncode == 0
    return path.is_file()
