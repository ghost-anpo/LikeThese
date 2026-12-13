from __future__ import annotations

from review_tasks import TaskManager

import json
import os
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
import blue_eye_scanner
import apple_metadata_importer
from pathlib import Path
from typing import Any
from ai_tool_registry import ToolSpec, TOOLS
from task_commands import SUB_SCOPE_TASKS, TASK_CAPABILITIES, task_batch_limit
from platform_compat import default_data_root, to_wsl_path, worker_executable
from catalog import utc_now
from review_common import (
    PREFLIGHT_CACHE_SECONDS,
    PREFLIGHT_GPU_TIMEOUT,
    TEXT_SCAN_DETECTION_REVISION,
    TEXT_SCAN_RECOGNITION_REVISION,
    MARQO_MODEL_REVISION,
    specialized_model_specs,
)


class PreflightChecker:
    """Lightweight, read-only readiness check for one selected task.

    It checks local files, tools and installed Ollama models, and can sample
    free GPU memory with ``nvidia-smi``. It never loads model weights. Results are
    cached briefly so clicking a task does not run an expensive doctor.
    """

    def __init__(
        self, task_manager: "TaskManager | None" = None, *, home: Path | None = None,
        which: Any = None, run: Any = None, wsl_prefix=(),
    ) -> None:
        self.tasks = task_manager
        self.home = home or (task_manager.worker_home if task_manager else Path.home())
        self.wsl_prefix = task_manager.wsl_prefix if task_manager else wsl_prefix
        self.which = which or shutil.which
        self.run = run or subprocess.run
        self.lock = threading.Lock()
        self.cache: dict[tuple[str, str], tuple[float, list[dict[str, Any]]]] = {}
        self.plugin_cache: dict[tuple[str, str], tuple[float, bool]] = {}
        self.gpu_cache: tuple[float, dict[str, Any]] | None = None

    @classmethod
    def for_worker_platform(cls, distribution="Ubuntu"):
        if os.name != "nt":
            return cls()
        prefix = ["wsl.exe", "-d", distribution, "--exec"]
        home = subprocess.check_output([*prefix, "printenv", "HOME"], text=True, encoding="utf-8").strip()
        return cls(home=Path(f"\\\\wsl.localhost\\{distribution}" + home.replace("/", "\\")), wsl_prefix=prefix)

    def _worker_executable(self, path):
        if self.tasks is not None:
            return self.tasks.worker_executable(path)
        return worker_executable(path, self.wsl_prefix)

    def plugin_ready(self, task, venv):
        key = (task, venv)
        now = time.monotonic()
        with self.lock:
            cached = self.plugin_cache.get(key)
            if cached and now - cached[0] < PREFLIGHT_CACHE_SECONDS:
                return cached[1]
        python = self._base() / "venvs" / venv / "bin/python" if venv else Path(self.home.anchor) / "usr/bin/python3"
        if venv == "color" and not self.wsl_prefix:
            python = Path(sys.executable)
        elif venv in {"text-embedding", "color"} and (sys.platform == "linux" or self.wsl_prefix):
            if not self._worker_executable(python):
                python = Path("/usr/bin/python3")
        ready = self._worker_executable(python) and not any(
            item["state"] == "missing" for item in self._capabilities(task, "")
        )
        with self.lock:
            self.plugin_cache[key] = (now, ready)
        return ready

    def _base(self) -> Path:
        if self.tasks is not None:
            return self.tasks.worker_install
        if not self.wsl_prefix and os.environ.get("IMAGE_LIBRARY_LOCAL_DATA"):
            return default_data_root()
        if sys.platform == "darwin":
            return self.home / "Library/Application Support/image-library"
        return self.home / ".local" / "share" / "image-library"

    @staticmethod
    def _check(
        key: str, label: str, problems: list[str], *, state: str | None = None,
        detail: str = "", fix: str = "", blocking: bool = True,
    ) -> dict[str, Any]:
        if state is None:
            state = "ok" if not problems else "missing"
        return {
            "key": key, "label": label, "state": state,
            "detail": detail or ("、".join(problems) if problems else "已具备"),
            "fix": fix if state != "ok" else "", "blocking": blocking and state == "missing",
        }

    def _model_check(
        self, key: str, label: str, python: Path, files: list[Path], fix: str,
        *, modules: tuple[str, ...] = (), index_file: Path | None = None,
        model_dir: Path | None = None,
    ) -> dict[str, Any]:
        problems: list[str] = []
        unknown_detail = ""
        executable = self._worker_executable(python)
        if not executable:
            problems.append(f"WSL 里找不到工人环境：{to_wsl_path(python)}" if self.wsl_prefix
                            else "运行环境缺少可执行解释器")
        missing = [path.name for path in files if not path.is_file()]
        if missing:
            problems.append("缺少文件 " + "、".join(sorted(set(missing))))
        if modules and executable:
            state, detail = self._worker_dependencies(python, modules)
            if state == "missing":
                problems.append(detail)
            elif state == "unknown":
                unknown_detail = detail
        if index_file is not None and model_dir is not None and index_file.is_file():
            shards = self._safetensors_shards(index_file)
            if shards is None:
                unknown_detail = unknown_detail or "权重索引无法解析，分片完整性未知"
            else:
                missing_shards = sorted(name for name in shards if not (model_dir / name).is_file())
                if missing_shards:
                    problems.append(
                        "缺少权重分片 " + "、".join(missing_shards[:4])
                        + ("…" if len(missing_shards) > 4 else "")
                    )
        if problems:
            return self._check(key, label, problems, fix=fix)
        if unknown_detail:
            return self._check(
                key, label, [], state="unknown", detail=unknown_detail, fix=fix, blocking=False,
            )
        return self._check(key, label, [], fix=fix)

    @staticmethod
    def _safetensors_shards(index_path: Path) -> list[str] | None:
        """Return the weight shard filenames listed by a safetensors index.

        ``None`` means the index exists but cannot be trusted/parsed, so shard
        completeness must be reported as unknown rather than complete.
        """
        try:
            payload = json.loads(index_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        weight_map = payload.get("weight_map") if isinstance(payload, dict) else None
        if not isinstance(weight_map, dict) or not weight_map:
            return None
        return sorted({str(name) for name in weight_map.values() if str(name)})

    def _worker_dependencies(self, python, modules):
        if not self.wsl_prefix:
            return self._venv_dependency(python, modules)
        completed = subprocess.run([
            *self.wsl_prefix, to_wsl_path(python), "-c",
            "import importlib.util, sys; "
            "print('、'.join(name for name in sys.argv[1:] if importlib.util.find_spec(name) is None))",
            *modules,
        ], capture_output=True, text=True, encoding="utf-8", check=True)
        detail = completed.stdout.strip()
        return ("missing", "运行环境缺少依赖 " + detail) if detail else ("ok", "")

    @staticmethod
    def _venv_dependency(python: Path, modules: tuple[str, ...]) -> tuple[str, str]:
        """Cheaply check a venv's site-packages for required top-level modules.

        This never imports the module or the model: it only stats directories.
        A missing site-packages is reported as *unknown*, never as runnable.
        """
        venv_root = python.parent.parent
        site_packages = sorted(venv_root.glob("lib/python*/site-packages"))
        if not site_packages:
            return "unknown", "未找到 site-packages，依赖未核实"
        site = site_packages[-1]
        search_dirs = [site]
        pyvenv_cfg = venv_root / "pyvenv.cfg"
        try:
            if pyvenv_cfg.is_file() and "include-system-site-packages = true" in pyvenv_cfg.read_text(
                encoding="utf-8", errors="ignore"
            ).lower():
                import site as _site_mod
                for extra in [_site_mod.getusersitepackages(), *_site_mod.getsitepackages()]:
                    cand = Path(extra)
                    if cand.is_dir() and cand not in search_dirs:
                        search_dirs.append(cand)
        except OSError:
            pass
        for pth in sorted(site.glob("*.pth")):
            try:
                for raw_line in pth.read_text(encoding="utf-8", errors="ignore").splitlines():
                    line = raw_line.strip()
                    if not line or line.startswith("#") or line.startswith("import "):
                        continue
                    candidate = Path(line) if os.path.isabs(line) else (site / line)
                    if candidate.is_dir() and candidate not in search_dirs:
                        search_dirs.append(candidate)
            except OSError:
                continue
        missing: list[str] = []
        for module in modules:
            names = {module, module.replace("_", "-"), module.replace("-", "_")}
            found = any(
                next(directory.glob(name), None) is not None
                or next(directory.glob(name + ".py"), None) is not None
                or next(directory.glob(name + "*dist-info"), None) is not None
                for directory in search_dirs
                for name in names
            )
            if not found:
                missing.append(module)
        if missing:
            return "missing", "运行环境缺少依赖 " + "、".join(missing)
        return "ok", "已具备"

    def _capability(self, key: str, model_key: str = "") -> dict[str, Any]:
        base = self._base()
        if key == "wd":
            specs = {item["key"]: item for item in specialized_model_specs(self._base(), self._worker_executable)}
            spec = specs.get(model_key) or (next(iter(specs.values())) if specs else None)
            if spec is None:
                return self._check(
                    "wd", "WD 模型与运行环境", [], state="unknown",
                    detail="未找到 WD 模型定义", fix="检查模型配置", blocking=False,
                )
            model_dir = Path(spec["modelDir"])
            return self._model_check(
                "wd", "WD 模型与运行环境", Path(spec["python"]),
                [model_dir / "model.onnx", model_dir / "selected_tags.csv"],
                "运行 wd 模型安装脚本安装固定版本",
                modules=("onnxruntime",),
            )
        if key == "text_ocr":
            det = base / "models/pp-ocrv6-medium/det" / TEXT_SCAN_DETECTION_REVISION
            rec = base / "models/pp-ocrv6-medium/rec" / TEXT_SCAN_RECOGNITION_REVISION
            return self._model_check(
                "text_ocr", "OCR 模型与运行环境", base / "venvs/text-scan/bin/python",
                [det / "inference.onnx", det / "inference.json",
                 rec / "inference.onnx", rec / "inference.json"],
                "运行 text-scan-install 安装固定版本 PP-OCRv6",
                modules=("onnxruntime",),
            )
        if key == "marqo":
            marqo = base / "models/marqo-nsfw-image-detection-384" / MARQO_MODEL_REVISION
            return self._model_check(
                "marqo", "Marqo 模型与运行环境", base / "venvs/photo-safety/bin/python",
                [marqo / "config.json", marqo / "model.safetensors"],
                "运行 photo-safety-install 安装固定版本",
                modules=("torch", "timm", "safetensors"),
            )
        if key == "blue_eye":
            snapshot = base / "models/blue-eye" / blue_eye_scanner.INSTALL_REVISION
            return self._model_check(
                "blue_eye", "Blue-Eye 高清安全复核运行环境",
                base / "venvs/blue-eye/bin/python",
                [snapshot / name for name in ("config.json", "model.safetensors", "modeling.py")],
                "检查 Blue-Eye 运行环境与模型访问权限",
                modules=("torch", "transformers", "safetensors", "huggingface_hub"),
            )
        return self._check(key, key, [], state="unknown", detail="未登记的检查项", blocking=False)

    def _probe_gpu(self, refresh: bool = False) -> dict[str, Any]:
        now = time.monotonic()
        with self.lock:
            if not refresh and self.gpu_cache and now - self.gpu_cache[0] < PREFLIGHT_CACHE_SECONDS:
                return dict(self.gpu_cache[1])
        if not self.which("nvidia-smi"):
            result = {"state": "unknown", "freeMiB": None, "totalMiB": None,
                      "detail": "未找到 nvidia-smi，显存未知"}
        else:
            try:
                completed = self.run(
                    ["nvidia-smi", "--query-gpu=name,memory.total,memory.free,utilization.gpu", "--format=csv,noheader,nounits"],
                    capture_output=True, text=True, timeout=PREFLIGHT_GPU_TIMEOUT,
                )
                if completed.returncode == 0 and str(completed.stdout).strip():
                    first = str(completed.stdout).strip().splitlines()[0]
                    name, total, free, usage = (value.strip() for value in first.rsplit(",", 3))
                    total, free = int(total), int(free)
                    result = {"state": "available", "name": name, "freeMiB": free, "totalMiB": total,
                              "utilization": int(usage) if usage.isdecimal() else None,
                              "detail": f"空闲显存 {free} MiB / 共 {total} MiB"}
                else:
                    result = {"state": "unavailable", "freeMiB": None, "totalMiB": None,
                              "detail": "未检测到可用 GPU，将使用 CPU 或失败"}
            except subprocess.TimeoutExpired:
                result = {"state": "unknown", "freeMiB": None, "totalMiB": None,
                          "detail": "GPU 查询超时，显存未知"}
            except (OSError, ValueError):
                result = {"state": "unknown", "freeMiB": None, "totalMiB": None,
                          "detail": "GPU 信息解析失败，显存未知"}
        with self.lock:
            self.gpu_cache = (now, result)
        return dict(result)

    def _capabilities(self, task: str, model_key: str, refresh: bool = False) -> list[dict[str, Any]]:
        cache_key = (task, model_key)
        now = time.monotonic()
        with self.lock:
            cached = self.cache.get(cache_key)
            if not refresh and cached and now - cached[0] < PREFLIGHT_CACHE_SECONDS:
                return [dict(item) for item in cached[1]]
        if isinstance(spec := TOOLS.get(task), ToolSpec):
            return [self._check(spec.id, spec.label, spec.preflight())]
        keys = TASK_CAPABILITIES.get(task)
        checks = [self._capability(key, model_key) for key in keys] if keys is not None else []
        with self.lock:
            self.cache[cache_key] = (now, checks)
        return [dict(item) for item in checks]

    @staticmethod
    def _inputs(task, parameters):
        if task == "scan":
            return ["原图及视频目录"]
        if task == "ingest":
            return ["原图和视频", "提取色彩和查重时优先使用已有缩略图"]
        if task == "clipstral-index":
            return ["图片依次使用 1280px 缓存、原图、浏览缩略图", "视频原文件与抽取帧缓存"]
        if task == "ocr-semantic-index":
            return ["图片里已识别的文字"]
        if task == "hq-cache-build":
            return ["原图"]
        if task == apple_metadata_importer.REUSE:
            return ["这个文件夹里的文件", "其他图库中相同文件的识别结果"]
        if task == apple_metadata_importer.IMPORT:
            return ["相册导出清单", "图库中的文件标识"]
        if task.startswith("text-scan"):
            return (["原图"] if parameters.get("inputQuality") == "original"
                    else ["读取原图尺寸和方向", "JPEG 优先使用 1280px 缓存，缺少缓存时解码原图"])
        if task == "zero-shot-triage":
            return ["CLIPstral 图像向量"]
        if task == "face-scan":
            return ["1280px 缓存", "浏览缩略图", "原图（缓存缺失时）"]
        if task == "preview":
            return ["原图"]
        if isinstance(TOOLS.get(task), ToolSpec):
            if parameters.get("sourceTier") == "original":
                return ["原图"]
            if parameters.get("sourceTier") == "hq_cache":
                return ["原图优先，其次使用 1280px 缓存"]
            if parameters.get("sourceTier") == "thumbnail":
                return ["依次使用原图、1280px 缓存、浏览缩略图"]
            return (["依次使用浏览缩略图、1280px 缓存、原图"] if task == "color-spectrum"
                    else ["依次使用 1280px 缓存、浏览缩略图、原图"])
        return []

    @staticmethod
    def _outputs(task):
        return {
            "scan": ["图库中的照片和视频列表"],
            "ingest": ["照片和视频列表、缩略图、拍摄信息，以及查重结果"],
            "hq-cache-build": ["1280px 缓存"],
            "ocr-semantic-index": ["可按意思或跨语言搜索的图片文字"],
            "clipstral-index": ["图片和视频的内容搜索数据"],
            "zero-shot-triage": ["预分类记录"],
            "text-scan": ["OCR 识别结果"],
            apple_metadata_importer.REUSE: ["各类型识别缺项"],
            apple_metadata_importer.IMPORT: ["相册元数据缺项"],
        }.get(task, [])

    def job_running(self) -> dict[str, Any]:
        manager = self.tasks
        with manager.lock:
            process = manager.process
            running = process is not None or getattr(manager, "other_running", lambda: False)()
            label = ""
            if manager.job is not None:
                label = str(manager.job.get("label", ""))
        return {"running": running, "label": label}

    def check(
        self, task: str, parameters: dict[str, Any] | None = None, *, include_plan: bool = False, refresh: bool = False,
    ) -> dict[str, Any]:
        parameters = parameters or {}
        model_key = str(parameters.get("modelKey", "") or "")
        supported = (task in TASK_CAPABILITIES or task in TOOLS) and (
            not getattr(self.tasks, "sub_scope", "") or task in SUB_SCOPE_TASKS
        )
        checks = self._capabilities(task, model_key, refresh=refresh) if supported else []
        limit = task_batch_limit(parameters.get("limit"))
        if not limit and (spec := TOOLS.get(task)) and not spec.allow_full:
            checks.append(self._check("limit", "数量", ["此工具需要指定正整数"]))
        target = None
        if supported:
            try:
                target = self.tasks.resolve_target() if hasattr(self.tasks, "resolve_target") else None
            except (OSError, ValueError) as error:
                checks.append(self._check("directory", "工作目录", [str(error)]))
        plan = {}
        if include_plan and supported:
            pending = None
            details = {}
            try:
                if task in {"clipstral-index", "ocr-semantic-index", apple_metadata_importer.REUSE}:
                    pending = self.tasks.task_pending_count(task, parameters, details=details)
                else:
                    pending = self.tasks.task_pending_count(task, parameters)
            except (sqlite3.Error, OSError, ImportError):
                pass
            planned = min(pending, limit) if pending is not None and limit else pending
            timing = self.tasks.task_timing(task)
            rate = timing.get("itemsPerSecond") if timing else None
            average = timing.get("averageSeconds") if timing else None
            per_item = 1 / rate if rate else average
            plan = {
                "pendingCount": pending, "plannedCount": planned, "timing": timing, **details,
                "countUnit": "文件" if task in {"scan", "preview"} else "SHA-256 内容",
                "scanCount": None,
                "workDirectory": target["directory"] if target else None,
                "inputs": self._inputs(task, parameters), "outputs": self._outputs(task),
                "estimatedSeconds": (0 if planned == 0 else
                                     round(planned * per_item, 1) if planned is not None and per_item else None),
            }
        gpu = self._probe_gpu(refresh=refresh)
        job = self.job_running()
        blocking = any(item.get("blocking") for item in checks)
        unknown = any(item.get("state") == "unknown" for item in checks)
        if not supported:
            status = "unknown"
        elif blocking:
            status = "needs_attention"
        elif unknown:
            status = "unknown"
        else:
            status = "runnable"
        return {
            "task": task,
            "supported": supported,
            "status": status,
            "blocking": blocking,
            "canStart": supported and not blocking and not job["running"],
            "checks": checks,
            "gpu": gpu,
            "job": job,
            "checkedAt": utc_now(),
            **plan,
        }
