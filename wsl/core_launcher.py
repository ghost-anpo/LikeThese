"""Configure and run the native review core."""

import base64
import hashlib
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
import time
from urllib.parse import urlencode
from urllib.request import ProxyHandler, Request, build_opener
import webbrowser

from platform_compat import default_data_root, to_windows_path


PROJECT = Path(__file__).resolve().parents[1]
WINDOWS = os.name == "nt"
LOCAL_HTTP = build_opener(ProxyHandler({}))


def core_python():
    relative = "venv/Scripts/python.exe" if WINDOWS else "venv-core/bin/python"
    return default_data_root() / relative


def prepare_windows_environment(root):
    """Scope installer downloads and scratch files to this CLI process and children."""
    scratch = root / "temporary"
    scratch.mkdir(parents=True, exist_ok=True)
    os.environ.update(TEMP=str(scratch), TMP=str(scratch), TMPDIR=str(scratch),
                      PIP_CACHE_DIR=str(root / "pip-cache"))


def setup(*, if_needed=False):
    python = core_python()
    environment = python.parent.parent
    requirements = PROJECT / "wsl/requirements-core.txt"
    installed = environment / ".core-requirements"
    dependencies = requirements.read_bytes()
    if if_needed and python.is_file() and installed.is_file() and installed.read_bytes() == dependencies:
        return
    print("正在准备图库运行环境，首次安装需要联网…", flush=True)
    if WINDOWS and not if_needed:
        prepare_windows_environment(environment.parent)
    if not python.is_file():
        environment.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run([sys.executable, "-m", "venv", str(environment)], check=True)
    subprocess.run([str(python), "-m", "pip", "install", "--only-binary=:all:", "-r", str(requirements)], check=True)
    installed.write_bytes(dependencies)


def runtime_root(value=None):
    legacy = PROJECT / ".runtime"
    use_legacy = legacy.is_dir() and not os.environ.get("IMAGE_LIBRARY_LOCAL_DATA")
    default = legacy if use_legacy else default_data_root() / "runtime"
    return Path(value or os.environ.get("IMAGE_LIBRARY_RUNTIME_ROOT") or default).expanduser().resolve()


def read_runtime_env(root):
    path = root / "runtime.env"
    values = {}
    if path.is_file():
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            key, separator, value = line.strip().partition("=")
            if separator and not key.startswith("#"):
                value = value.strip()
                if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
                    quote = value[0]
                    value = value[1:-1]
                    if quote == "'":
                        value = value.replace("\\'", "'")
                values[key.strip()] = value
    return values


def native_library_path(value, distribution):
    if WINDOWS and value.startswith("/"):
        value = to_windows_path(value)
        if value.startswith("/"):
            value = f"//wsl.localhost/{distribution}{value}"
    return Path(value)


def build_config(args):
    root = Path(args.data_root or default_data_root()).expanduser().resolve()
    runtime = runtime_root(args.runtime_root)
    name = args.source_identity if args.source_root else args.library
    if args.source_root:
        source = native_library_path(args.source_root, args.distribution)
    elif args.library:
        registry = json.loads((runtime / "libraries.json").read_text(encoding="utf-8-sig"))
        library = next((item for item in registry["libraries"] if item["name"].casefold() == args.library.casefold()), None)
        if library is None:
            raise ValueError(f"未注册图片库：{args.library}")
        source = Path(library["path"])
        name = library["name"]
    else:
        source = Path(read_runtime_env(runtime).get("IMAGE_LIBRARY_SOURCE") or Path.home() / "Pictures")
    source = source.expanduser().resolve()
    preview = runtime / "preview"
    album_file = runtime / "albums.json"
    if args.source_root or args.library:
        key = hashlib.sha256((name or "").lower().encode()).hexdigest()[:16]
        album_file = runtime / "albums/libraries" / f"{key}.json"
        preview = preview / "libraries" / key
    if args.album_registry_path:
        album_file = native_library_path(args.album_registry_path, args.distribution).expanduser().resolve()
    albums = []
    if album_file.is_file():
        registry = json.loads(album_file.read_text(encoding="utf-8-sig"))
        if registry["schemaVersion"] != 1 or Path(registry["sourceRoot"]) != source:
            raise ValueError(f"相册登记与当前图库不符：{album_file}")
        albums = sorted(({"name": item["name"], "path": item["path"]} for item in registry["albums"]),
                        key=lambda item: item["name"].casefold())
    worker_home = (
        subprocess.check_output(["wsl.exe", "-d", args.distribution, "--exec", "printenv", "HOME"],
                                encoding="utf-8").strip()
        if WINDOWS and args.wsl_workers else None
    )
    return {
        "host": "127.0.0.1", "port": args.port, "token": secrets.token_hex(32),
        "database": str(root / "catalog.sqlite3"),
        "ocrIndexPath": str(root / "ocr-semantic-index.sqlite3"),
        "hqCacheRoot": str(root / "hq-cache"), "trashRoot": str(root / "trash"),
        "sourceIdentity": str(source).replace("/", "").replace("\\", ""),
        "legacyAssetsRoot": str(PROJECT / "archive/review-ui-v1"),
        "v2AssetsRoot": str(PROJECT / "review-ui-v2"), "previewRoot": str(preview),
        "taxonomyPath": str(PROJECT / "config/taxonomy.json"), "albumRegistryPath": str(album_file),
        "libraryName": name or "default", "albums": albums,
        "windowsEntry": str(PROJECT / "image-library.ps1"),
        "windowsPowerShell": (shutil.which("pwsh.exe") or "pwsh.exe") if WINDOWS else "pwsh.exe",
        "runtimeRoot": str(runtime), "distribution": args.distribution, "wslHome": worker_home,
        "ollamaUri": args.ollama_uri, "ollamaModel": args.model,
    }


def state_file(args):
    platform = "windows" if WINDOWS else "linux"
    return runtime_root(args.runtime_root) / f"review-server-{platform}-{args.port}.json"


def load_state(path):
    if path.is_file():
        return json.loads(path.read_text(encoding="utf-8-sig"))
    return None


def request(state, endpoint, data=None):
    req = Request(state["baseUrl"] + endpoint, data=data,
                  headers={"X-Review-Token": state["token"], "Content-Type": "application/json"})
    with LOCAL_HTTP.open(req, timeout=2) as result:
        return json.load(result)


def service_status(state):
    try:
        return request(state, "/api/health").get("status") if state else None
    except (OSError, ValueError):
        return None


def backend_alive(state):
    pid = (state or {}).get("backendProcessId")
    if not isinstance(pid, int) or pid <= 0:
        return False
    if WINDOWS:
        import ctypes
        from ctypes import wintypes

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.restype = wintypes.HANDLE
        handle = kernel.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
        if not handle:
            return ctypes.get_last_error() != 87  # ERROR_INVALID_PARAMETER: no such PID
        try:
            return kernel.WaitForSingleObject(wintypes.HANDLE(handle), 0) != 0
        finally:
            kernel.CloseHandle(wintypes.HANDLE(handle))
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def announce(state, open_browser, *, existing=False):
    action = "已在运行" if existing else "已启动"
    print(f"本地图库控制台{action}：{state['baseUrl']}", flush=True)
    if open_browser:
        url = state["baseUrl"] + "/?" + urlencode({"token": state["token"]})
        if WINDOWS:
            os.startfile(url)
        else:
            webbrowser.open(url)


def media_path(explicit, prepare):
    """Prefer an existing toolchain, including Homebrew outside Finder's PATH."""
    paths = os.get_exec_path()
    if explicit:
        paths.insert(0, str(Path(explicit).expanduser().resolve().parent))
    if WINDOWS:
        paths.append("C:/ffmpeg/bin")
    elif sys.platform == "darwin":
        paths.extend(["/opt/homebrew/bin", "/usr/local/bin"])
    search = os.pathsep.join(paths)
    if not prepare or all(shutil.which(tool, path=search) for tool in ("ffmpeg", "ffprobe")):
        return search

    # The launcher itself runs under system Python. Only install into the core venv.
    try:
        folder = subprocess.check_output(
            [str(core_python()), "-I", "-X", "utf8", str(PROJECT / "wsl/media_tools.py")],
            encoding="utf-8", timeout=120,
        ).strip()
    except (OSError, subprocess.SubprocessError):
        print("暂时无法准备视频工具，仍可浏览图片。下次启动会重试。", file=sys.stderr)
        return search
    return os.pathsep.join([search, folder]) if explicit else os.pathsep.join([folder, search])


def prepare_local_data():
    root = default_data_root()
    marker = root / ".likethese"
    if PROJECT.name != "app" or root != PROJECT.parent / "data":
        raise ValueError("请保留解压后的 app 目录结构，确保 data 与 app 同级。")
    if os.path.lexists(root):
        if root.resolve() != root or not marker.is_file():
            raise ValueError("相邻的 data 目录不是此发行包建立的独立数据目录，请在空文件夹解压。")
        return
    if WINDOWS:
        subprocess.run(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                        str(PROJECT / "tools/init-storage.ps1"), str(root), "-LocalOnly"], check=True)
    else:
        root.mkdir(mode=0o700)
    marker.touch(exist_ok=False)


def start(args):
    if os.environ.get("IMAGE_LIBRARY_LOCAL_DATA"):
        prepare_local_data()
    path = state_file(args)
    root = Path(args.data_root or default_data_root()).expanduser().resolve()
    state = load_state(path)
    current = service_status(state)
    if current == "stopping":
        raise ValueError("复核服务正在收尾，请等待关闭后再启动。")
    if current == "ok" and state.get("dataRoot") == str(root):
        if WINDOWS and args.wsl_workers and state.get("wslWorkers") is False:
            raise ValueError("图库正在使用本机模式。请先运行 .\\start.cmd stop，再用 --wsl-workers 启动。")
        announce(state, args.open, existing=True)
        return
    if current or backend_alive(state):
        raise ValueError("原服务进程仍在运行，请先确认运行状态，暂不重复启动。")
    config = build_config(args)
    if WINDOWS:
        prepare_windows_environment(root)
    if args.prepare:
        setup(if_needed=True)
    root.mkdir(parents=True, exist_ok=True)
    path.parent.mkdir(parents=True, exist_ok=True)
    state = {"baseUrl": f"http://127.0.0.1:{args.port}", "token": config["token"], "dataRoot": str(root)}
    state["wslWorkers"] = bool(config["wslHome"])
    encoded = base64.b64encode(json.dumps(config, ensure_ascii=False).encode()).decode()
    command = [str(core_python()), str(PROJECT / "wsl/cli.py"), "serve", "--config-base64", encoded]
    env = os.environ.copy()
    env["PATH"] = media_path(args.ffmpeg_path, args.prepare)
    if WINDOWS:
        log = path.with_suffix(".stderr.log")
        log.write_text("", encoding="utf-8")
        # Give the venv launcher a hidden console its Python child can inherit.
        # DETACHED_PROCESS leaves the child free to allocate a visible console.
        process = subprocess.Popen([*command, "--stderr-log", str(log)], cwd=path.parent, env=env,
                                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                   creationflags=subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP)
    else:
        log = root / f"review-server-{args.port}.log"
        with log.open("w", encoding="utf-8") as output:
            process = subprocess.Popen(command, cwd=path.parent, env=env, stdin=subprocess.DEVNULL,
                                       stdout=output, stderr=subprocess.STDOUT, start_new_session=True)
    state["backendProcessId"] = process.pid
    # A catalog backup and migration can run before the server binds its port.
    deadline = time.monotonic() + 180
    while time.monotonic() < deadline:
        code = process.poll()
        if code is not None:
            output = log.read_text(encoding="utf-8", errors="replace").splitlines()
            last_line = output[-1] if output else ""
            if "该数据目录已在使用" in last_line:
                raise ValueError("该数据目录已在使用或正在关闭，请稍后再试。")
            if "[WinError 10013]" in last_line or "[WinError 10048]" in last_line:
                raise ValueError(f"{args.port} 端口被 Windows 保留或占用，换一个端口，或者用管理员身份把它登记为手动预留")
            raise ValueError(f"图库启动失败，退出码 {code}。请查看日志 {log}")
        if service_status(state) == "ok":
            pending = path.with_suffix(".tmp")
            pending.write_text(json.dumps(state), encoding="utf-8")
            pending.replace(path)
            announce(state, args.open)
            return
        time.sleep(0.25)
    process.terminate()
    raise ValueError(f"复核服务没有起来：等不到 {args.port} 端口的回应")


def stop(args):
    path = state_file(args)
    state = load_state(path)
    current = service_status(state)
    if current == "ok":
        request(state, "/api/shutdown", b"{}")
    elif current != "stopping":
        if backend_alive(state):
            raise ValueError("服务暂时无响应，原进程仍在，已保留运行记录。")
        print("没有运行中的复核服务。")
        return

    deadline = time.monotonic() + 60
    while backend_alive(state) or service_status(state):
        if time.monotonic() >= deadline:
            raise ValueError("服务仍在收尾，已保留运行记录。请稍后用 status 确认。")
        time.sleep(0.2)
    if load_state(path) == state:
        path.unlink(missing_ok=True)
    print("复核服务已关闭。")


def status(args):
    state = load_state(state_file(args))
    current = service_status(state)
    if current == "ok":
        print(f"复核服务正在运行：{state['baseUrl']}")
    elif current == "stopping":
        print("复核服务正在关闭，等待后台任务收尾。")
    elif backend_alive(state):
        print("服务暂时无响应，原进程仍在。")
    else:
        print("复核服务未运行。")


def serve(args):
    if args.stderr_log:
        sys.stderr = Path(args.stderr_log).open("w", encoding="utf-8", buffering=1)
    from review_server import decode_config, run_service

    config = decode_config(args.config_base64) if args.config_base64 else build_config(args)
    Path(config["database"]).parent.mkdir(parents=True, exist_ok=True)
    # Only the new-schema transaction applies this, including after an interrupted first boot.
    config["privateOnCreate"] = True
    run_service(config)


def run_windows(arguments):
    project = PROJECT
    remote = subprocess.check_output(["git", "-C", str(PROJECT), "remote", "get-url", "origin"],
                                     encoding="utf-8").strip()
    if remote.startswith("/mnt/"):
        project = Path(remote)
    local_data = subprocess.check_output(["pwsh.exe", "-NoProfile", "-Command", "$env:LOCALAPPDATA"],
                                         encoding="utf-8").strip()
    windows_python = local_data + "\\image-library\\venv\\Scripts\\python.exe"
    python = subprocess.check_output(["wslpath", "-u", windows_python], encoding="utf-8").strip()
    return subprocess.run([python, to_windows_path(project / "wsl/cli.py"), *arguments], check=False).returncode
