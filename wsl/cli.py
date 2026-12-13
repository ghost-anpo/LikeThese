"""Run the review core and manage locally available model plugins."""

import argparse
import os
from pathlib import Path
import shlex
import subprocess
import sys

import core_launcher
from platform_compat import to_wsl_path
import plugins


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    parser = argparse.ArgumentParser()
    parser.add_argument("--distribution", default="Ubuntu", help=argparse.SUPPRESS)
    parser.add_argument("--windows", action="store_true", help=argparse.SUPPRESS)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("setup")
    maintenance = ("init", "snapshot", "verify", "backup", "backup-verify")
    registry = tuple(f"{kind}-{action}" for kind in ("album", "library") for action in ("add", "list", "remove"))
    for command in maintenance:
        entry = commands.add_parser(command)
        entry.add_argument("--runtime-root", help=argparse.SUPPRESS)
        if command == "init":
            entry.add_argument("--source", required=True)
        elif command == "backup":
            entry.add_argument("--data-root")
            entry.add_argument("--library", help=argparse.SUPPRESS)
        elif command == "backup-verify":
            entry.add_argument("path")
    for command in registry:
        entry = commands.add_parser(command)
        entry.add_argument("--runtime-root", help=argparse.SUPPRESS)
        if command.startswith("album"):
            entry.add_argument("--library")
        if not command.endswith("-list"):
            entry.add_argument("--name", required=True)
        if command.endswith("-add"):
            entry.add_argument("--path", required=True)
            entry.add_argument("--force", action="store_true")
    for command in ("start", "stop", "status", "serve"):
        entry = commands.add_parser(command)
        entry.add_argument("--port", type=int, default=8910)
        entry.add_argument("--runtime-root", help=argparse.SUPPRESS)
        if command in {"start", "serve"}:
            entry.add_argument("--wsl-workers", action="store_true", help="在 Windows 上使用 WSL 分析插件")
            entry.add_argument("--data-root")
            entry.add_argument("--library", help=argparse.SUPPRESS)
            entry.add_argument("--source-root", help=argparse.SUPPRESS)
            entry.add_argument("--source-identity", help=argparse.SUPPRESS)
            entry.add_argument("--album-registry-path", help=argparse.SUPPRESS)
            entry.add_argument("--ollama-uri", default="http://127.0.0.1:11434", help=argparse.SUPPRESS)
            entry.add_argument("--model", default="gemma3:12b", help=argparse.SUPPRESS)
            entry.add_argument("--ffmpeg-path", help=argparse.SUPPRESS)
        if command == "start":
            entry.add_argument("--prepare", action="store_true", help="首次运行时安装基础依赖")
            entry.add_argument("--open", action=argparse.BooleanOptionalAction, default=False)
        if command == "serve":
            entry.add_argument("--config-base64", help=argparse.SUPPRESS)
            entry.add_argument("--stderr-log", help=argparse.SUPPRESS)
    plugin = commands.add_parser("plugin")
    actions = plugin.add_subparsers(dest="action", required=True)
    actions.add_parser("list")
    install = actions.add_parser("install")
    install.add_argument("id")
    install.add_argument("--dry-run", action="store_true")
    install.add_argument("--data-root")
    use = actions.add_parser("use")
    use.add_argument("capability", choices=plugins._CAPABILITY_NAMES)
    use.add_argument("ids", nargs="+")
    args = parser.parse_args(argv)

    if args.command != "plugin":
        try:
            if args.windows:
                return core_launcher.run_windows([arg for arg in argv if arg != "--windows"])
            if args.command == "setup":
                core_launcher.setup()
            elif args.command in maintenance:
                import local_maintenance
                getattr(local_maintenance, args.command.replace("-", "_"))(args)
            elif args.command in registry:
                import local_maintenance
                local_maintenance.manage_registry(args)
            else:
                getattr(core_launcher, args.command)(args)
        except (ValueError, OSError, subprocess.CalledProcessError) as error:
            parser.exit(1, f"{error}\n")
        return 0

    try:
        manifests = plugins.all_plugins()
        if args.action == "install":
            if os.name == "nt":
                command = ["wsl.exe", "-d", args.distribution, "--exec", "python3",
                           to_wsl_path(Path(__file__).resolve()), "plugin", "install", args.id]
                if args.data_root:
                    command.extend(["--data-root", to_wsl_path(args.data_root)])
                if args.dry_run:
                    command.append("--dry-run")
                try:
                    code = subprocess.run(command, check=False).returncode
                except FileNotFoundError:
                    raise ValueError("安装识别插件需要 WSL 和 Ubuntu，基础图库仍可使用。") from None
                if code:
                    print(f"安装未完成。请查看上方提示，确认 WSL 中的 {args.distribution} 可启动。"
                          "如需登录，请在该发行版终端执行提示中的登录命令。", file=sys.stderr)
                elif not args.dry_run:
                    print(r"等待任务结束，在 PowerShell 依次运行 .\start.cmd stop 和 .\start.cmd --wsl-workers。")
                return code
            manifest = manifests.get(args.id)
            if manifest is None:
                raise ValueError(f"找不到模型插件 {args.id}")
            install_plugin(manifest, args.data_root, args.dry_run)
            return 0

        if os.name == "nt":
            from review_server import PreflightChecker
            plugins._preflight = PreflightChecker.for_worker_platform(args.distribution)
        if args.action == "use":
            plugins.set_active(args.capability, args.ids)
            return 0
        for capability, name in plugins._CAPABILITY_NAMES.items():
            enabled = set(plugins.active(capability))
            for id, manifest in manifests.items():
                if manifest["capability"] != capability:
                    continue
                readiness = "已装好" if plugins.installed(id) else "没装"
                active = "在用" if id in enabled else "—"
                recommended = "推荐" if manifest["recommended"] else "—"
                print(f"{name}  {manifest['name']}  {readiness}  {active}  {recommended}")
        return 0
    except ValueError as error:
        parser.exit(1, f"{error}\n")
    except (OSError, subprocess.CalledProcessError) as error:
        if args.action == "install":
            parser.exit(1, f"模型安装失败：{error}\n")
        parser.exit(1, f"无法读取模型环境或更新本机模型设置：{error}\n")


def install_plugin(manifest, data_root, dry_run):
    install = manifest.get("install")
    if not install:
        raise ValueError("插件清单没有安装说明")
    platform = {"linux": "linux", "darwin": "macos"}[sys.platform]
    minimum = tuple(map(int, install["python"].removeprefix(">=").split(".")))
    if sys.version_info[:len(minimum)] < minimum:
        raise ValueError(f"插件需要 Python {install['python']}")
    root = Path(data_root or core_launcher.default_data_root()).expanduser().resolve()
    venv = root / "venvs" / manifest["runtime"]["venv"]
    python = venv / "bin/python"
    pip = [str(python), "-m", "pip", "--disable-pip-version-check"]
    hf = str(venv / "bin/hf")
    requirements = install["requirements"][platform]
    env = {key: value for key, value in os.environ.items() if key != "HF_HUB_OFFLINE"}

    def run(command, **kwargs):
        if dry_run:
            print(shlex.join(command))
        else:
            subprocess.run(command, env=env, check=True, **kwargs)

    model = manifest["model"]
    if model["gated"]:
        print(f"请先登录 Hugging Face，并在模型页同意许可：{model['license_url']}", flush=True)
    run([sys.executable, "-m", "venv", str(venv)])
    if model["gated"]:
        hub = next(item for item in requirements if item.startswith("huggingface-hub"))
        run([*pip, "install", hub])
        repo = install.get("access_repo", model["repo"])
        try:
            run([hf, "auth", "whoami"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except subprocess.CalledProcessError:
            login = shlex.join([hf, "auth", "login"])
            raise ValueError(f"请先运行 {login} 登录 Hugging Face") from None
        try:
            run([str(python), "-c",
                 "import sys; from huggingface_hub import HfApi; HfApi().auth_check(sys.argv[1], token=True)",
                 repo], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except subprocess.CalledProcessError:
            raise ValueError(f"无法访问 {repo}，请在模型页确认已同意许可：{model['license_url']}") from None
    run([*pip, "install", *requirements])
    if platform == "linux" and manifest["id"] == "insightface":
        # InsightFace pulls in the CPU wheel, which shares files with the GPU wheel.
        ort_gpu = next(item for item in requirements if item.startswith("onnxruntime-gpu"))
        run([*pip, "uninstall", "-y", "onnxruntime"])
        run([*pip, "install", "--force-reinstall", "--no-deps", ort_gpu])
    for group in install.get("models", []):
        directory = root / group["local_dir"]
        files = group["files"]
        if "url" in group:
            target = directory / files[0]
            partial = target.with_suffix(target.suffix + ".part")
            run(["curl", "--fail", "--location", "--create-dirs", "--output",
                 str(partial), group["url"]])
            run(["mv", "-f", str(partial), str(target)])
        else:
            run([hf, "download", group["repo"], *files, "--revision", group["revision"],
                 "--local-dir", str(directory)])
        if dry_run:
            continue
        paths = [directory / name for name in files] if files else [
            path for path in directory.rglob("*")
            if path.is_file() and ".cache" not in path.relative_to(directory).parts
        ]
        if not paths or any(not path.is_file() or path.stat().st_size == 0 for path in paths):
            raise ValueError(f"模型文件没有下完整：{directory}")
    if not dry_run:
        print(f"已安装 {manifest['name']}：{venv}")
        print("约 20 秒后刷新图库，在「设置 → 分析插件」确认已启用。")


if __name__ == "__main__":
    if os.name == "nt":
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    raise SystemExit(main())
