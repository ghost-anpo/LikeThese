"""Task presentation metadata and local worker command construction."""

from __future__ import annotations

from contextlib import closing
import math
import os
from pathlib import Path
import re
import sqlite3
import sys
from typing import Any

import catalog
import clipstral_index
import multimodel_insights
import ocr_semantic_index
import vlm_safety_arbiter
from ai_tool_registry import CatalogToolSpec, TOOLS
from ai_tool_runner import default_command
from task_timings import valid_timing_seconds

SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


TASK_CAPABILITIES: dict[str, tuple[str, ...]] = {
    "classify": ("general",), "classify-random": ("general",),
    "heic": ("general", "heif"), "retry": ("general",), "classify-one": ("general",),
    "wd-tagger": ("wd",), "wd-tagger-one": ("wd",),
    "joycaption": ("joycaption",), "joycaption-one": ("joycaption",),
    "ram-tagger": ("ram",), "ram-tagger-one": ("ram",),
    "text-scan": ("text_ocr",), "text-scan-random": ("text_ocr",),
    "text-scan-one": ("text_ocr",), "text-pipeline-one": ("text_ocr",),
    "text-semantics": ("text_semantics",), "text-semantics-random": ("text_semantics",),
    "text-semantics-one": ("text_semantics",),
    "photo-safety": ("nudenet", "marqo"),
    "nudenet-scan": ("nudenet",), "nudenet-one": ("nudenet",),
    "marqo-nsfw": ("marqo",), "marqo-one": ("marqo",),
    "blue-eye-nsfw": ("blue_eye",),
    "vlm-safety-arbiter": ("vlm_arbiter",),
    "freepik-nsfw": ("freepik",),
    "scan": (), "preview": (), "doctor": (), "test": (), "semantic-index": (), "zero-shot-triage": (),
    "archive-execute": (), "archive-restore": (), "ingest": (),
    "hq-cache-build": (), "ocr-semantic-index": (), "clipstral-index": (),
    "aesthetic-scan": (), "face-scan": (),
    "joycaption-install": (), "ram-install": (), "text-scan-install": (),
    "photo-safety-install": (), "semantic-models-download": (),
}

# Workers in this set open the same catalog through the scope-aware connector.
RESUME_PENDING_TASKS = frozenset({"clipstral-index", "ingest", "reuse-analysis-by-sha256", "ocr-semantic-index"})

SUB_SCOPE_TASKS = frozenset({
    "scan", "ingest", "semantic-index", "zero-shot-triage", "clipstral-index", "reuse-analysis-by-sha256",
    "ocr-semantic-index", "hq-cache-build", "color-spectrum", "aesthetic-scan",
    "joycaption", "joycaption-one", "ram-tagger", "ram-tagger-one", "wd-tagger", "wd-tagger-one",
    "marqo-nsfw", "marqo-one", "freepik-nsfw", "blue-eye-nsfw", "vlm-safety-arbiter",
    "text-scan", "text-scan-random", "text-scan-one", "library-transfer", "library-transfer-revert",
})

class TaskDefinitions:
    CORE_TASK_GROUPS = (
        ("添加照片与搜索", {
            "ingest": "一键增量入库", "scan": "增量扫描目录",
            "hq-cache-build": "准备高清预览 · 1280px", "clipstral-index": "让图片和视频可以按内容搜索 · CLIPstral",
            "text-scan": "图片文字识别 · PP-OCR", "ocr-semantic-index": "让图片里的文字可以搜索 · Qwen3",
            "blue-eye-nsfw": "安全分级 · Blue-Eye", "wd-tagger": "动漫与画面标签 · WD Tagger",
            "aesthetic-scan": "美学与清晰度评分 · Aesthetic V2.5", "face-scan": "人脸检测与聚类 · InsightFace",
        }),
        ("整理与诊断", {
            "zero-shot-triage": "AI 智能预分类 · 零样本", "doctor": "环境与依赖检查",
        }),
    )
    ALTERNATE_TASK_GROUP = "备用模型与历史任务"
    ALTERNATE_LABELS = {
        "semantic-index": "让图片可以按内容搜索 · SigLIP 2", "classify": "顺序增量分类 · Gemma",
        "classify-random": "随机分类 · Gemma", "heic": "HEIC 专项分类 · Gemma", "retry": "重试分类错误 · Gemma",
        "text-scan-random": "随机文字识别 · PP-OCR", "joycaption": "图片描述与标签 · JoyCaption",
        "ram-tagger": "通用密集标签 · RAM++", "vlm-safety-arbiter": "争议图终审 · Qwen3.6",
        "freepik-nsfw": "照片安全复核 · Freepik", "marqo-nsfw": "全图安全分类 · Marqo",
        "nudenet-scan": "显式部位检测 · NudeNet", "photo-safety": "照片安全复核 · Marqo / NudeNet",
        "text-semantics": "文字安全与隐私分析 · Qwen3", "text-semantics-random": "随机文字隐私分析 · Qwen3",
    }
    NO_LIMIT_TASKS = {
        "doctor", "test", "joycaption-install", "ram-install", "text-scan-install",
        "photo-safety-install", "semantic-models-download",
    }
    ALBUM_TASKS = {
        "classify", "classify-random", "heic", "retry", "text-scan", "text-scan-random",
        "wd-tagger", "joycaption", "ram-tagger", "blue-eye-nsfw", "freepik-nsfw", "marqo-nsfw",
        "photo-safety", "nudenet-scan", "text-semantics", "text-semantics-random",
    }
    SCOPE_TASKS = (ALBUM_TASKS - {"classify", "classify-random", "heic", "retry"}) | {
        "clipstral-index", "hq-cache-build", "aesthetic-scan", "face-scan", "vlm-safety-arbiter",
    }
    GENERAL_MODEL_TASKS = {"classify", "classify-random", "heic", "retry", "classify-one"}
    SPECIALIZED_GPU_TASKS = {
        "wd-tagger", "wd-tagger-one", "text-scan", "text-scan-random", "text-scan-one",
        "text-semantics", "text-semantics-random", "text-semantics-one", "text-pipeline-one",
        "ram-tagger", "ram-tagger-one",
        "joycaption", "joycaption-one",
        "semantic-index", "ocr-semantic-index", "clipstral-index", "zero-shot-triage", "ingest",
        "photo-safety", "nudenet-scan", "nudenet-one", "marqo-nsfw", "marqo-one",
        "freepik-nsfw",
        "blue-eye-nsfw", "florence-tagger",
        "vlm-safety-arbiter",
        "aesthetic-scan", "face-scan",
    }
    TASK_LABELS = {
        "doctor": "环境检查",
        "scan": "增量扫描",
        "library-transfer": "移到其他图库",
        "library-transfer-revert": "撤回移到其他图库",
        "ingest": "一键增量入库",
        "hq-cache-build": "高清解码缓存（1280px 底座）",
        "ocr-semantic-index": "让图片里的文字可以跨语言搜索",
        "clipstral-index": "让图片和视频可以按内容搜索",
        "semantic-index": "让新增图片可以按内容搜索（SigLIP 2）",
        "zero-shot-triage": "AI 智能预分类（秒级刷新大类）",
        "preview": "重建旧版静态预览",
        "classify": "顺序增量分类",
        "classify-random": "随机增量分类",
        "heic": "HEIC/HEIF 增量分类",
        "retry": "重试错误项",
        "classify-one": "分析单张图片",
        "wd-tagger": "WD 动漫与画面标签",
        "wd-tagger-one": "WD 专项分析单张图片",
        "joycaption-install": "安装 JoyCaption Beta One",
        "text-scan-install": "安装 PP-OCR 运行环境",
        "photo-safety-install": "安装照片安全模型",
        "semantic-models-download": "下载文字语义模型",
        "joycaption": "JoyCaption 成人语义描述",
        "joycaption-one": "JoyCaption 分析单张图片",
        "ram-install": "安装 RAM++ 通用密集标签模型",
        "ram-tagger": "RAM++ 通用密集标签",
        "ram-tagger-one": "RAM++ 分析单张图片",
        "text-scan-one": "识别单张图片文字（OCR）",
        "text-scan": "批量图片文字识别（PP-OCR）",
        "text-scan-random": "随机抽样文字识别（PP-OCR）",
        "text-semantics": "文字敏感与隐私语义分析",
        "text-semantics-random": "随机文字敏感语义分析",
        "text-semantics-one": "分析单张图片文字的隐私语义",
        "text-pipeline-one": "单图文本识别全流程",
        "photo-safety": "两套照片安全模型（结果分离）",
        "nudenet-scan": "NudeNet 显式部位检测",
        "nudenet-one": "NudeNet 检测单张图片",
        "marqo-nsfw": "Marqo 全图 NSFW 分类",
        "marqo-one": "Marqo 分类单张图片",
        "blue-eye-nsfw": "Blue-Eye 高清安全复核",
        "vlm-safety-arbiter": "Qwen3.6 争议图终审",
        "freepik-nsfw": "Freepik 通用安全复核",
        "aesthetic-scan": "美学与清晰度评分（Aesthetic V2.5）",
        "face-scan": "人脸检测与人物聚类（InsightFace）",
        "archive-execute": "执行归档批次",
        "archive-restore": "撤销归档",
        "test": "运行回归测试",
    }
    TASK_NOTES = {
        "doctor": "检查 WSL、GPU、Ollama、FFmpeg、HEIC 解码器和本地 API。",
        "scan": "只读更新 SQLite 的路径、大小、修改时间和 SHA-256；先跑它再分类新文件。",
        "hq-cache-build": "把原图预解为共享的 1280 像素高质量缓存，供安全、人脸、美学和后续多模态分析复用。",
        "ocr-semantic-index": "整理已识别的截图文字，支持按编号、换种说法或用另一种语言搜索。",
        "clipstral-index": "整理视频画面和保留原有比例的图片，之后可以用一句话搜索。",
        "semantic-index": "处理新图片，让你能用画面描述找到它们。",
        "preview": "重建旧版静态 HTML 预览；控制台直接读 SQLite，通常不需要。",
        "classify": "通用视觉分类（gemma3:12b）：主分类、标签、敏感性；新内容的主力任务。",
        "classify-random": "同通用分类，但从待分类队列随机抽样，适合检查队列不同位置。",
        "heic": "只处理 HEIC/HEIF，用于手机照片批量补跑。",
        "retry": "只重试分类错误队列，不重复已成功的内容。",
        "classify-one": "只分析当前一张图片（详情页按钮使用）。",
        "wd-tagger": "动漫/绘画最强：Danbooru 标签与评级；照片结果标为域外证据。",
        "joycaption": "生成画面描述与 Rule34 标签，保存到本地专项分析。",
        "ram-tagger": "通用密集标签与确定性重要摘要（开放词表，不做安全判断）。",
        "text-scan": "用 PP-OCRv6 提取图片文字。可按低置信度筛选、逐框纠正方向或对整图四向精扫。",
        "text-semantics": "文本安全 + 隐私语义（Qwen3Guard/Qwen3-4B）：聊天、证件、银行卡信息判定。",
        "photo-safety": "照片视觉 NSFW：Marqo 全图 + NudeNet 部位，两者结果分离保存。",
        "nudenet-scan": "只看显式身体部位，适合确认局部裸露。",
        "marqo-nsfw": "只看整图 SFW/NSFW 概率；照片域成人判定首选，体感最稳。",
        "blue-eye-nsfw": "复核图片和视频中的敏感内容。每段视频默认抽取 6 个画面，以最敏感的画面为准。",
        "vlm-safety-arbiter": "用本地模型复核分级有分歧的图片，优先处理可能漏判的图片。",
        "freepik-nsfw": "按需复核真实照片，补抓 Marqo 可能漏掉的敏感内容。",
        "aesthetic-scan": "基于 SigLIP Aesthetic V2.5 评估构图/颜值（1-10分）并计算 Laplacian 清晰度，支持精选排序与糊片筛选。",
        "face-scan": "离线 InsightFace (buffalo_l) 检测人脸并自动 DBSCAN 聚类成人物相册；原图只读。",
        "test": "运行 PowerShell 与 Python 回归测试。",
        "ingest": "找出新增照片和视频，补齐缩略图、拍摄信息，以及查重、搜索和分类所需的数据。",
        "zero-shot-triage": "使用已有图像向量给待分类图片预填大类与置信度。",
    }

    TASK_LABELS.update({name: spec.label for name, spec in TOOLS.items()})
    TASK_NOTES.update({name: spec.note for name, spec in TOOLS.items()})


    @classmethod
    def specs(cls) -> list[dict[str, Any]]:
        return [
            {"name": name, "label": label, "note": cls.TASK_NOTES.get(name, "")}
            for name, label in cls.TASK_LABELS.items()
            if name not in {
                "classify-one", "wd-tagger-one", "ram-tagger-one", "text-scan-one",
                "joycaption-one", "text-semantics-one", "text-pipeline-one", "nudenet-one", "marqo-one",
                "archive-execute", "archive-restore", "library-transfer", "library-transfer-revert",
                "text-scan-install", "photo-safety-install", "semantic-models-download",
            }
        ]

    def task_catalog(self) -> list[dict[str, Any]]:
        timings = self.timings.snapshot()
        specs = {item["name"]: item for item in self.specs()}
        specs.update({name: {"name": name, "label": self.TASK_LABELS[name], "note": "准备相应任务所需的本地模型与运行环境。"}
                      for name in ("text-scan-install", "photo-safety-install", "semantic-models-download")})
        result = []
        order = [(group, name, label) for group, tasks in self.CORE_TASK_GROUPS for name, label in tasks.items()]
        for name, spec in TOOLS.items():
            end = max((index + 1 for index, item in enumerate(order) if item[0] == spec.group), default=len(order))
            order.insert(end, (spec.group, name, spec.label))
        core = {name for _, name, _ in order}
        order.extend((self.ALTERNATE_TASK_GROUP, name, self.ALTERNATE_LABELS.get(name, item["label"]))
                     for name, item in specs.items() if name not in core)
        for group, name, label in order:
            if self.sub_scope and name not in SUB_SCOPE_TASKS:
                continue
            spec = TOOLS.get(name)
            catalog_tool = isinstance(spec, CatalogToolSpec)
            result.append({
                "name": name, "label": label, "group": group, "advanced": group == self.ALTERNATE_TASK_GROUP,
                "note": specs[name]["note"] or f"运行本地{label}任务。",
                "hasLimit": name not in self.NO_LIMIT_TASKS,
                "allowFull": spec is None or spec.allow_full,
                "defaultClassification": spec.default_classification if spec and not catalog_tool else None,
                "defaultLimit": 0,
                "filters": {
                    "album": name in self.ALBUM_TASKS, "scope": name in self.SCOPE_TASKS,
                    "classification": (spec is not None and not catalog_tool)
                                      or name in self.SCOPE_TASKS or name in self.ALBUM_TASKS,
                    "manifests": catalog_tool and spec.manifest_paths,
                },
                "timing": self.task_timing(name, timings),
            })
        return result

    def task_timing(self, name: str, snapshot: dict[str, Any] | None = None) -> dict[str, Any] | None:
        snapshot = self.timings.snapshot() if snapshot is None else snapshot
        if name == "clipstral-index":
            timing = snapshot["byTask"].get(name)
            if timing and timing.get("unit") == clipstral_index.BATCH_TIMING_UNIT and timing.get("itemsPerSecond"):
                return timing
            return self._clipstral_run_timing()
        alias = {"text-scan-random": "text-scan", "text-semantics-random": "text-semantics",
                 "classify-random": "classify", "retry": "classify", "heic": "classify"}.get(name, name)
        for key in (name, alias):
            timing = snapshot["byTask"].get(key)
            if timing and (timing.get("averageSeconds") or timing.get("itemsPerSecond")):
                return timing
        return None

    def _clipstral_run_timing(self) -> dict[str, Any] | None:
        # Older per-item events measured overlapping decode-to-commit latency.
        # Use the most recent run with a meaningful number of completed items.
        for entry in self.history.snapshot()["entries"]:
            if entry["name"] != "clipstral-index" or entry["status"] not in {"succeeded", "stopped"}:
                continue
            count = sum(entry.get(key) or 0 for key in ("successCount", "failureCount", "skippedCount"))
            elapsed = entry.get("workerTotalSeconds") or entry.get("totalSeconds")
            load = valid_timing_seconds(entry.get("loadSeconds")) or 0
            if count < 32 or elapsed is None or not math.isfinite(elapsed) or elapsed <= load:
                continue
            processing = elapsed - load
            return {"averageSeconds": round(processing / count, 3),
                    "itemsPerSecond": round(count / processing, 2), "sampleCount": count}
        return None

    @staticmethod
    def _scope(parameters: dict[str, Any]) -> str:
        scope = str(parameters.get("scope", "active")).strip() or "active"
        if scope not in {"active", "archived", "all"}:
            raise ValueError("未知任务范围：仅支持 active、archived、all")
        return scope

    @staticmethod
    def _classification(parameters: dict[str, Any]) -> str:
        classification = str(parameters.get("classification", "uncategorized")).strip() or "uncategorized"
        if classification not in catalog.CLASSIFICATION_SCOPES:
            raise ValueError("未知分类范围：仅支持 uncategorized、categorized、all")
        return classification

    PERFORMANCE_PROFILES: dict[str, dict[str, Any]] = {
        "balanced": {
            "label": "均衡 75%（不卡顿）",
            "nice": 10,
            "ionice_priority": 6,
            "omp_threads": 4,
            "workers": 4,
            "marqo_batch": 48,
            "pace_ms": 30,
        },
        "full": {
            "label": "全速 100%",
            "nice": 0,
            "ionice_priority": 4,
            "omp_threads": 8,
            "workers": 8,
            "marqo_batch": 64,
            "pace_ms": 0,
        },
        "quiet": {
            "label": "静默 50%（后台）",
            "nice": 15,
            "ionice_priority": 7,
            "omp_threads": 2,
            "workers": 2,
            "marqo_batch": 32,
            "pace_ms": 80,
        },
    }

    @classmethod
    def _performance_profile(cls, parameters: dict[str, Any]) -> dict[str, Any]:
        mode = str(parameters.get("performanceMode", "balanced")).strip().lower() or "balanced"
        if mode not in cls.PERFORMANCE_PROFILES:
            raise ValueError("未知性能档位：仅支持 balanced、full、quiet")
        return cls.PERFORMANCE_PROFILES[mode]

    @staticmethod
    def _wrap_performance(command: list[str], profile: dict[str, Any]) -> list[str]:
        env_vars = [
            "PYTHONUNBUFFERED=1",
            f"OMP_NUM_THREADS={profile['omp_threads']}",
            f"MKL_NUM_THREADS={profile['omp_threads']}",
            f"OPENBLAS_NUM_THREADS={profile['omp_threads']}",
        ]
        if command and command[0] == "env":
            wrapped = ["env", *env_vars, *command[1:]]
        else:
            wrapped = ["env", *env_vars, *command]
        prefix: list[str] = []
        if int(profile.get("nice", 0)) > 0:
            prefix.extend(["nice", "-n", str(int(profile["nice"]))])
        if int(profile.get("ionice_priority", 4)) > 4:
            prefix.extend(["ionice", "-c", "2", "-n", str(int(profile["ionice_priority"]))])
        return [*prefix, *wrapped]

    def _source_linux_root(self) -> str:
        database_uri = Path(self.database).expanduser().resolve().as_uri()
        with closing(sqlite3.connect(f"{database_uri}?mode=ro", uri=True)) as connection:
            source = connection.execute(
                "SELECT linux_root FROM sources WHERE identity = ?", (self.source_identity,),
            ).fetchone()
        if source is None:
            raise ValueError("图片库尚未建立目录索引")
        return str(source[0])


def normalize_relative_path(value: str) -> str:
    normalized = str(value or "").replace("\\", "/").strip("/")
    if not normalized:
        return ""
    if any(part in {"", ".", ".."} for part in normalized.split("/")):
        raise ValueError("相对路径不安全")
    return normalized


def bounded_integer(value: Any, minimum: int, maximum: int, label: str) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError) as error:
        raise ValueError(f"{label}不是整数") from error
    if number < minimum or number > maximum:
        raise ValueError(f"{label}必须在 {minimum}–{maximum} 之间")
    return number


def task_batch_limit(value: Any) -> int:
    """Blank and zero mean all; reject fractions and booleans without truncation."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return 0
    if type(value) is int and value >= 0:
        return value
    if isinstance(value, str) and re.fullmatch(r"[0-9]+", value.strip()):
        return int(value)
    raise ValueError("处理数量必须为非负整数")


def build_command(
    self, name: str, parameters: dict[str, Any], retry_plan_path: Path | None = None,
) -> list[str]:
    if name not in self.TASK_LABELS:
        raise ValueError("任务不在本地白名单中")
    if self.sub_scope and name not in SUB_SCOPE_TASKS:
        raise ValueError("该任务须在图库总览运行")
    if name in ("library-transfer", "library-transfer-revert"):
        transfer = parameters.get("transferId")
        if not isinstance(transfer, str) or not re.fullmatch(r"[a-f0-9]{32}", transfer):
            raise ValueError("找不到这批移动记录")
        command = [sys.executable, str(Path(__file__).with_name("library_transfers.py")),
                   "--database", self.database, "--trash-root", str(self.transfer_trash_root()),
                   "--transfer", transfer]
        if name == "library-transfer-revert":
            command.append("--revert")
            item = parameters.get("itemId")
            if item is not None:
                if type(item) is not int or item < 1:
                    raise ValueError("找不到要撤回的条目")
                command += ["--item", str(item)]
        return command
    batch_limit = task_batch_limit(parameters.get("limit"))
    if spec := TOOLS.get(name):
        if not batch_limit and not spec.allow_full:
            raise ValueError("此工具需要指定处理数量")
        builder = spec.command or default_command
        return self._wrap_performance(builder(self, spec, parameters, batch_limit),
                                      self._performance_profile(parameters))
    if name == "scan" and self.scoped_library:
        return [sys.executable, str(Path(__file__).with_name("catalog.py")),
                "--database", self.database, "scan", "--source", self._source_linux_root(),
                "--source-identity", self.source_identity, "--limit", str(batch_limit),
                *(["--sub-scope", self.sub_scope] if self.sub_scope else [])]
    if name == "clipstral-index":
        media_mode = parameters.get("mediaMode", "videos")
        if media_mode not in clipstral_index.MEDIA_MODES:
            raise ValueError("未知文件范围")
        mode = str(parameters.get("performanceMode", parameters.get("performance", "balanced"))).strip().lower() or "balanced"
        profile = self._performance_profile({"performanceMode": mode})
        command = [
            clipstral_index.python_executable(), str(Path(clipstral_index.__file__).resolve()),
            "--database", self.database, "--source-identity", self.source_identity,
            "--preview-root", self.preview_root, "--media-mode", media_mode,
            "--limit", str(batch_limit),
            "--performance-tier", mode, "--scope", self._scope(parameters),
            "--classification", self._classification({"classification": "all", **parameters}),
        ]
        if multimodel_insights.require_boolean(parameters.get("force", False), "重新建立已有索引"):
            command.append("--force")
        return self._wrap_performance(command, profile)
    if name == "ocr-semantic-index":
        mode = str(parameters.get("performanceMode", parameters.get("performance", "balanced"))).strip().lower()
        profile = self._performance_profile({"performanceMode": mode})
        command = [
            "/usr/bin/python3", str(Path(ocr_semantic_index.__file__).resolve()),
            "--database", self.database, "--source-identity", self.source_identity,
            "--limit", str(batch_limit),
            "--performance-tier", mode or "balanced",
        ]
        if self.ocr_index_path:
            command.extend(["--index-db", str(self.ocr_index_path)])
        if multimodel_insights.require_boolean(parameters.get("force", False), "重新建立已有索引"):
            command.append("--force")
        return self._wrap_performance(command, profile)
    profile = self._performance_profile(parameters)
    if name == "vlm-safety-arbiter":
        dispute_mode = str(parameters.get("disputeMode", "disputed"))
        if dispute_mode not in vlm_safety_arbiter.DISPUTE_MODES:
            raise ValueError("未知的争议图筛选")
        command = [
            sys.executable, str(Path(vlm_safety_arbiter.__file__).resolve()),
            "--database", self.database, "--source-identity", self.source_identity,
            "--preview-root", self.preview_root, "--ollama-uri", self.ollama_uri,
            "--dispute-mode", dispute_mode, "--scope", self._scope(parameters),
            "--classification", self._classification({"classification": "all", **parameters}),
            "--limit", str(batch_limit),
        ]
        if multimodel_insights.require_boolean(parameters.get("force", False), "重新终审"):
            command.append("--force")
        if retry_plan_path is not None:
            command.extend(["--only-failed-file", str(retry_plan_path)])
        return self._wrap_performance(command, profile)
    if name == "hq-cache-build":
        candidates = (
            Path.home() / ".local/share/image-library/venvs/blue-eye/bin/python",
            Path.home() / ".local/share/image-library/venvs/face-cluster/bin/python",
        )
        def has_pillow_heif(path: Path) -> bool:
            return any(
                (site_packages / "pillow_heif").is_dir()
                for site_packages in (path.parent.parent / "lib").glob("python*/site-packages")
            )
        python = next(
            (
                path for path in candidates
                if path.is_file() and os.access(path, os.X_OK) and has_pillow_heif(path)
            ),
            Path(sys.executable),
        )
        command = [
            str(python), str(Path(__file__).with_name("hq_cache.py")),
            "--database", self.database, "--source-identity", self.source_identity,
            "--preview-root", self.preview_root,
            "--limit", str(batch_limit),
            "--performance-tier", str(parameters.get("performanceMode", "balanced")),
            "--scope", self._scope(parameters),
            "--classification", self._classification(parameters),
        ]
        extension = str(parameters.get("extension", "")).strip().lower()
        if extension:
            values = [item.strip().lstrip(".") for item in extension.split(",") if item.strip()]
            if not values or any(not re.fullmatch(r"[a-z0-9]{1,8}", item) for item in values):
                raise ValueError("扩展名筛选不安全")
            for value in values:
                command.extend(["--extension", value])
        if bool(parameters.get("force", False)):
            command.append("--force")
        return self._wrap_performance(command, profile)
    if name == "zero-shot-triage":
        python = Path.home() / ".local/share/image-library/venvs/joycaption/bin/python3"
        return self._wrap_performance([
            str(python) if python.is_file() and os.access(python, os.X_OK) else sys.executable,
            str(Path(__file__).with_name("semantic_index.py")), "zero-shot-triage",
            "--database", self.database, "--source-identity", self.source_identity,
            "--limit", str(batch_limit),
        ], profile)
    if name in {"semantic-index", "ingest"}:
        linux_root = self._source_linux_root()
        if name == "ingest":
            return self._wrap_performance([
                sys.executable, str(Path(__file__).with_name("ingest.py")),
                "--database", self.database, "--source-identity", self.source_identity,
                "--source-root", linux_root, "--preview-root", self.preview_root,
                "--limit", str(batch_limit), *(["--sub-scope", self.sub_scope] if self.sub_scope else []),
            ], profile)
        limit = batch_limit
        python = Path.home() / ".local/share/image-library/venvs/joycaption/bin/python3"
        command = [
            str(python) if python.is_file() and os.access(python, os.X_OK) else sys.executable,
            str(Path(__file__).with_name("semantic_index.py")), "index",
            "--database", self.database, "--source-identity", self.source_identity,
            "--source-root", linux_root, "--batch-size", "32",
            "--workers", str(profile["workers"]),
            "--pace-ms", str(profile["pace_ms"]),
            "--preview-root", str(Path(self.runtime_root) / "preview"),
        ]
        if limit:
            command.extend(["--limit", str(limit)])
        return self._wrap_performance(command, profile)
    self._refresh_albums()
    if name in {"joycaption", "joycaption-one"}:
        model = self._joycaption_model_spec()
        if not model["installed"]:
            raise ValueError("JoyCaption 尚未完整安装；请先运行 make joycaption-install")
        command = [
            "env", "CUBLAS_WORKSPACE_CONFIG=:4096:8", "HF_HUB_OFFLINE=1",
            "TRANSFORMERS_OFFLINE=1", "TOKENIZERS_PARALLELISM=false",
            model["python"], str(Path(__file__).with_name("joycaption.py")),
            "--database", self.database, "--model-dir", model["modelDir"],
            "analyze", "--source-identity", self.source_identity,
        ]
        if name == "joycaption-one":
            sha256 = str(parameters.get("sha256", ""))
            if not SHA256_RE.fullmatch(sha256):
                raise ValueError("单图 JoyCaption 分析缺少有效 SHA-256")
            command.extend(["--sha256", sha256, "--limit", "1"])
            if bool(parameters.get("force", False)):
                command.append("--force")
        else:
            command.extend([
                "--limit", str(batch_limit),
            ])
            album_name = str(parameters.get("album", "")).strip()
            if album_name:
                if album_name not in self.albums:
                    raise ValueError("相册名称未注册")
                command.extend(["--album", normalize_relative_path(self.albums[album_name])])
            extension = str(parameters.get("extension", "")).strip().lower()
            if extension:
                values = [item.strip().lstrip(".") for item in extension.split(",") if item.strip()]
                if not values or any(not re.fullmatch(r"[a-z0-9]{2,8}", item) for item in values):
                    raise ValueError("扩展名筛选不安全")
                command.extend(["--extension", ",".join(values)])
            if bool(parameters.get("random", True)):
                command.append("--random")
            if bool(parameters.get("force", False)):
                command.append("--force")
            command.extend([
                "--scope", self._scope(parameters),
                "--classification", self._classification(parameters),
            ])
        if retry_plan_path is not None and name != "joycaption-one":
            command.extend(["--only-failed-file", str(retry_plan_path)])
        return command
    if name in {"ram-tagger", "ram-tagger-one"}:
        model = self._ram_model_spec()
        if not model["installed"]:
            raise ValueError("RAM++ 尚未完整安装；请先运行 make ram-install")
        command = [
            "env", "HF_HUB_OFFLINE=1", "TRANSFORMERS_OFFLINE=1",
            model["python"], str(Path(__file__).with_name("ram_tagger.py")),
            "--database", self.database, "--model-dir", model["modelDir"],
            "analyze", "--source-identity", self.source_identity,
        ]
        if name == "ram-tagger-one":
            sha256 = str(parameters.get("sha256", ""))
            if not SHA256_RE.fullmatch(sha256):
                raise ValueError("单图 RAM++ 分析缺少有效 SHA-256")
            command.extend(["--sha256", sha256])
            if bool(parameters.get("force", False)):
                command.append("--force")
        else:
            command.extend([
                "--limit", str(batch_limit),
                "--all-content",
                "--preview-root", self.preview_root,
                "--workers", "8",
            ])
            album_name = str(parameters.get("album", "")).strip()
            if album_name:
                if album_name not in self.albums:
                    raise ValueError("相册名称未注册")
                command.extend(["--album", normalize_relative_path(self.albums[album_name])])
            extension = str(parameters.get("extension", "")).strip().lower()
            if extension:
                values = [item.strip().lstrip(".") for item in extension.split(",") if item.strip()]
                if not values or any(not re.fullmatch(r"[a-z0-9]{2,8}", item) for item in values):
                    raise ValueError("扩展名筛选不安全")
                command.extend(["--extension", ",".join(values)])
            if bool(parameters.get("random", True)):
                command.append("--random")
            if bool(parameters.get("force", False)):
                command.append("--force")
            command.extend([
                "--scope", self._scope(parameters),
                "--classification", self._classification(parameters),
            ])
        if retry_plan_path is not None and name != "ram-tagger-one":
            command.extend(["--only-failed-file", str(retry_plan_path)])
        return command
    if name in {"wd-tagger", "wd-tagger-one"}:
        model_key = str(parameters.get("modelKey", self._wd_model_key))
        model = self.specialized_models.get(model_key)
        if model is None or not model["installed"]:
            raise ValueError("所选 WD 模型尚未完整安装")
        command = [
            model["python"], str(Path(__file__).with_name("wd_tagger.py")),
            "--database", self.database, "--model-dir", model["modelDir"],
            "analyze", "--source-identity", self.source_identity,
        ]
        if name == "wd-tagger-one":
            sha256 = str(parameters.get("sha256", ""))
            if not SHA256_RE.fullmatch(sha256):
                raise ValueError("单图 WD 分析缺少有效 SHA-256")
            command.extend(["--sha256", sha256])
            if bool(parameters.get("force", False)):
                command.append("--force")
        else:
            command.extend([
                "--limit", str(batch_limit),
                "--all-content",
                "--preview-root", self.preview_root,
                "--workers", str(profile["workers"]),
                "--pace-ms", str(profile["pace_ms"]),
            ])
            album_name = str(parameters.get("album", "")).strip()
            if album_name:
                if album_name not in self.albums:
                    raise ValueError("相册名称未注册")
                command.extend(["--album", normalize_relative_path(self.albums[album_name])])
            extension = str(parameters.get("extension", "")).strip().lower()
            if extension:
                values = [item.strip().lstrip(".") for item in extension.split(",") if item.strip()]
                if not values or any(not re.fullmatch(r"[a-z0-9]{2,8}", item) for item in values):
                    raise ValueError("扩展名筛选不安全")
                command.extend(["--extension", ",".join(values)])
            if bool(parameters.get("random", True)):
                command.append("--random")
            if bool(parameters.get("force", False)):
                command.append("--force")
            command.extend([
                "--scope", self._scope(parameters),
                "--classification", self._classification(parameters),
            ])
        if retry_plan_path is not None and name != "wd-tagger-one":
            command.extend(["--only-failed-file", str(retry_plan_path)])
        return self._wrap_performance(command, profile)
    if name in {"marqo-nsfw", "marqo-one"}:
        marqo_dir = Path.home() / ".local/share/image-library/models/marqo-nsfw-image-detection-384" / self._marqo_model_revision
        marqo_python = Path.home() / ".local/share/image-library/venvs/photo-safety/bin/python"
        gpu_limit = bounded_integer(parameters.get("gpuLimit", 4096), 512, 14336, "GPU 内存预算")
        command = [
            "env", "HF_HUB_OFFLINE=1", "TRANSFORMERS_OFFLINE=1",
            str(marqo_python), str(Path(__file__).with_name("photo_safety_scanner.py")),
            "--database", self.database, "--model", "marqo",
            "--model-dir", str(marqo_dir),
            "--gpu-memory-limit-mib", str(gpu_limit),
            "analyze", "--source-identity", self.source_identity,
            "--preview-root", self.preview_root,
            "--batch-size", str(profile["marqo_batch"]),
            "--workers", str(profile["workers"]),
            "--pace-ms", str(profile["pace_ms"]),
        ]
        if name == "marqo-one":
            sha256 = str(parameters.get("sha256", ""))
            if not SHA256_RE.fullmatch(sha256):
                raise ValueError("单图 Marqo 分析缺少有效 SHA-256")
            command.extend(["--sha256", sha256, "--limit", "1"])
            if bool(parameters.get("force", False)):
                command.append("--force")
        else:
            command.extend([
                "--limit", str(batch_limit),
                "--all-content",
            ])
            album_name = str(parameters.get("album", "")).strip()
            if album_name:
                if album_name not in self.albums:
                    raise ValueError("相册名称未注册")
                command.extend(["--album", normalize_relative_path(self.albums[album_name])])
            extension = str(parameters.get("extension", "")).strip().lower()
            if extension:
                values = [item.strip().lstrip(".") for item in extension.split(",") if item.strip()]
                if not values or any(not re.fullmatch(r"[a-z0-9]{2,8}", item) for item in values):
                    raise ValueError("扩展名筛选不安全")
                for ext_val in values:
                    command.extend(["--extension", ext_val])
            if bool(parameters.get("force", False)):
                command.append("--force")
            command.extend([
                "--scope", self._scope(parameters),
                "--classification", self._classification(parameters),
            ])
        return self._wrap_performance(command, profile)
    if name == "freepik-nsfw":
        python_path = Path.home() / ".local/share/image-library/venvs/photo-safety/bin/python"
        if not python_path.is_file():
            raise ValueError("照片安全复核运行环境未安装")
        performance_mode = str(parameters.get("performanceMode", "balanced")).strip().lower() or "balanced"
        gpu_limit = bounded_integer(parameters.get("gpuLimit", 4096), 512, 14336, "GPU 内存预算")
        command = [
            str(python_path), str(Path(__file__).with_name("freepik_nsfw_scanner.py")),
            "--database", self.database,
            "--gpu-memory-limit-mib", str(gpu_limit),
            "--performance-tier", performance_mode,
            "--source-identity", self.source_identity,
            "--preview-root", self.preview_root,
            "--limit", str(batch_limit),
            "--all-content",
        ]
        album_name = str(parameters.get("album", "")).strip()
        if album_name:
            if album_name not in self.albums:
                raise ValueError("相册名称未注册")
            command.extend(["--album", normalize_relative_path(self.albums[album_name])])
        extension = str(parameters.get("extension", "")).strip().lower()
        if extension:
            values = [item.strip().lstrip(".") for item in extension.split(",") if item.strip()]
            if not values or any(not re.fullmatch(r"[a-z0-9]{2,8}", item) for item in values):
                raise ValueError("扩展名筛选不安全")
            for extension_value in values:
                command.extend(["--extension", extension_value])
        if bool(parameters.get("force", False)):
            command.append("--force")
        command.extend([
            "--scope", self._scope(parameters),
            "--classification", self._classification(parameters),
        ])
        return self._wrap_performance(command, profile)
    if name == "blue-eye-nsfw":
        python_path = Path.home() / ".local/share/image-library/venvs/blue-eye/bin/python"
        if not python_path.is_file():
            raise ValueError("Blue-Eye 安全复核运行环境未安装")
        performance_mode = str(parameters.get("performanceMode", "balanced")).strip().lower() or "balanced"
        if performance_mode not in {"balanced", "full", "quiet"}:
            raise ValueError("性能模式无效")
        gpu_limit = bounded_integer(parameters.get("gpuLimit", 12288), 4096, 14336, "GPU 内存预算")
        command = [
            str(python_path), str(Path(__file__).with_name("blue_eye_scanner.py")),
            "--database", self.database,
            "--gpu-memory-limit-mib", str(gpu_limit),
            "--performance-tier", performance_mode,
            "--source-identity", self.source_identity,
            "--preview-root", self.preview_root,
            "--limit", str(batch_limit),
            "--all-content",
        ]
        for option, flag, label in (
            ("videosOnly", "--videos-only", "仅复核视频"),
            ("includeVideos", "--include-videos", "同时复核图片和视频"),
        ):
            if multimodel_insights.require_boolean(parameters.get(option, False), label):
                command.append(flag)
        album_name = str(parameters.get("album", "")).strip()
        if album_name:
            if album_name not in self.albums:
                raise ValueError("相册名称未注册")
            command.extend(["--album", normalize_relative_path(self.albums[album_name])])
        extension = str(parameters.get("extension", "")).strip().lower()
        if extension:
            values = [item.strip().lstrip(".") for item in extension.split(",") if item.strip()]
            if not values or any(not re.fullmatch(r"[a-z0-9]{2,8}", item) for item in values):
                raise ValueError("扩展名筛选不安全")
            for extension_value in values:
                command.extend(["--extension", extension_value])
        if bool(parameters.get("force", False)):
            command.append("--force")
        command.extend([
            "--scope", self._scope(parameters),
            "--classification", self._classification(parameters),
        ])
        return self._wrap_performance(command, profile)
    if name == "aesthetic-scan":
        aes_python = Path.home() / ".local/share/image-library/venvs/aesthetic/bin/python"
        if not aes_python.is_file():
            raise ValueError("Aesthetic V2.5 运行环境未安装")
        batch_size = min(48, int(profile["marqo_batch"]))
        command = [
            str(aes_python), str(Path(__file__).with_name("aesthetic_scanner.py")),
            "--database", self.database,
            "analyze", "--source-identity", self.source_identity,
            "--preview-root", self.preview_root,
            "--limit", str(batch_limit),
            "--batch-size", str(batch_size),
            "--workers", str(profile["workers"]),
            "--pace-ms", str(profile["pace_ms"]),
            "--scope", self._scope(parameters),
            "--classification", self._classification(parameters),
        ]
        if bool(parameters.get("force", False)):
            command.append("--force")
        return self._wrap_performance(command, profile)
    if name == "face-scan":
        face_python = Path.home() / ".local/share/image-library/venvs/face-cluster/bin/python"
        if not face_python.is_file():
            raise ValueError("InsightFace 人物聚类运行环境未安装")
        command = [
            str(face_python), str(Path(__file__).with_name("face_scanner.py")),
            "--database", self.database,
            "analyze", "--source-identity", self.source_identity,
            "--preview-root", self.preview_root,
            "--limit", str(batch_limit),
            "--workers", str(profile["workers"]),
            "--pace-ms", str(profile["pace_ms"]),
            "--scope", self._scope(parameters),
            "--classification", self._classification(parameters),
        ]
        if bool(parameters.get("force", False)):
            command.append("--force")
        return self._wrap_performance(command, profile)
    if name in {"text-scan", "text-scan-random", "text-scan-one"}:
        linux_root = self._source_linux_root()
        ocr_python = Path.home() / ".local/share/image-library/venvs/text-scan/bin/python"
        det_dir = Path.home() / ".local/share/image-library/models/pp-ocrv6-medium/det/61323801669c338b7891481ec7bac61ce31b576a"
        rec_dir = Path.home() / ".local/share/image-library/models/pp-ocrv6-medium/rec/50c7eacafc52fa7bcf4194e8cd08e46f8558504b"
        rules_path = Path(__file__).resolve().parent.parent / "config/text_scan_rules.json"
        output_root = Path(self.runtime_root) / "analysis/text-scan"
        sidecar_root = Path(f"{linux_root}.ocr")
        output_root.mkdir(parents=True, exist_ok=True)
        sidecar_root.mkdir(parents=True, exist_ok=True)
        single_image = name == "text-scan-one"
        orientation = parameters.get("orientationMode", "auto")
        quality = parameters.get("inputQuality", "original" if single_image else "auto")
        selection = parameters.get("ocrSelection", "all")
        if orientation not in ("auto", "four_way") or quality not in ("auto", "original", "hq_cache"):
            raise ValueError("未知的 OCR 方向模式或输入画质")
        if selection not in ("all", "suspect"):
            raise ValueError("未知的 OCR 筛选范围")
        max_side = bounded_integer(parameters.get("ocrMaxSide", 2560), 1024, 4000, "OCR 最大边")
        gpu_limit = bounded_integer(parameters.get("gpuLimit", 8192), 2048, 14336, "OCR GPU 预算")
        command = [
            str(ocr_python), str(Path(__file__).with_name("text_scanner.py")),
            "--database", self.database,
            "--detection-model-dir", str(det_dir),
            "--recognition-model-dir", str(rec_dir),
            "--rules", str(rules_path),
            "--output-root", str(output_root),
            "--sidecar-root", str(sidecar_root),
            "--max-side", str(max_side),
            "--gpu-memory-limit-mib", str(gpu_limit),
            "--orientation-mode", orientation,
            "--input-quality", quality,
            "analyze", "--source-identity", self.source_identity,
            "--ocr-selection", selection,
            "--workers", str(profile["workers"]),
            "--pace-ms", str(profile["pace_ms"]),
        ]
        if single_image:
            sha256 = str(parameters.get("sha256", "")).strip()
            relative_path = normalize_relative_path(str(parameters.get("path", "")))
            if SHA256_RE.fullmatch(sha256):
                command.extend(["--sha256", sha256, "--limit", "1", "--force"])
            elif relative_path:
                command.extend(["--input-path", relative_path, "--limit", "1", "--force"])
            else:
                raise ValueError("单图 OCR 任务缺少相对路径或 SHA-256")
        else:
            command.extend([
                "--limit", str(batch_limit),
            ])
            album_name = str(parameters.get("album", "")).strip()
            if album_name:
                if album_name not in self.albums:
                    raise ValueError("相册名称未注册")
                command.extend(["--album", normalize_relative_path(self.albums[album_name])])
            extension = str(parameters.get("extension", "")).strip().lower()
            if extension:
                values = [item.strip().lstrip(".") for item in extension.split(",") if item.strip()]
                if not values or any(not re.fullmatch(r"[a-z0-9]{2,8}", item) for item in values):
                    raise ValueError("扩展名筛选不安全")
                for ext_val in values:
                    command.extend(["--extension", ext_val])
            if name == "text-scan-random":
                command.append("--random")
            if bool(parameters.get("force", False)):
                command.append("--force")
            command.extend([
                "--scope", self._scope(parameters),
                "--classification", self._classification(parameters),
            ])
        return self._wrap_performance(command, profile)
    command_name = {
        "doctor": "wsl-doctor", "scan": "catalog-scan", "preview": "catalog-preview",
        "classify": "wsl-classify", "classify-random": "wsl-classify",
        "heic": "wsl-classify", "retry": "wsl-classify",
        "classify-one": "wsl-classify",
        "ram-install": "ram-install",
        "joycaption-install": "joycaption-install",
        "text-scan-install": "text-scan-install",
        "photo-safety-install": "photo-safety-install",
        "semantic-models-download": "semantic-models-download",
        "text-scan": "text-scan", "text-scan-random": "text-scan", "text-scan-one": "text-scan",
        "text-semantics": "text-semantics", "text-semantics-random": "text-semantics",
        "text-semantics-one": "text-semantics", "text-pipeline-one": "text-pipeline",
        "photo-safety": "photo-safety", "nudenet-scan": "nudenet-scan",
        "nudenet-one": "nudenet-scan", "marqo-nsfw": "marqo-nsfw", "marqo-one": "marqo-nsfw",
        "archive-execute": "archive-execute", "archive-restore": "archive-restore",
        "test": "test",
    }[name]
    command = [
        self.windows_powershell, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
        "-File", self.windows_entry, command_name,
        "-RuntimeRootOverride", self.windows_runtime_root,
        "-WslDistribution", self.distribution,
    ]
    if self.scoped_library and name not in self.NO_LIMIT_TASKS:
        command.extend(["-ReviewSourceRoot", self._source_linux_root(),
                        "-ReviewSourceIdentity", self.source_identity,
                        "-CatalogPath", str(Path(self.database).expanduser().resolve())])
        if self.album_registry_path is not None:
            command.extend(["-ReviewAlbumRegistryPath", str(self.album_registry_path)])
    elif self.windows_library != "default" and name not in self.NO_LIMIT_TASKS:
        command.extend(["-Library", self.windows_library, "-CatalogPath", self.database])
    windows_limit = batch_limit if batch_limit <= sys.maxsize else 0
    if name == "scan":
        command.extend(["-Limit", str(windows_limit)])
    elif name == "preview":
        total_limit = parameters.get("previewTotal") is True
        maximum = (task_batch_limit(parameters["previewLimit"])
                   if "previewLimit" in parameters and not total_limit else windows_limit)
        command.extend(["-Limit", str(maximum if maximum <= sys.maxsize else 0), "-Force"])
        if total_limit:
            command.append("-PreviewTotalLimit")
    elif name in {
        "text-scan", "text-scan-random", "text-scan-one", "text-semantics",
        "text-semantics-random", "text-semantics-one", "text-pipeline-one",
    }:
        single_image = name in {"text-scan-one", "text-semantics-one", "text-pipeline-one"}
        limit = 1 if single_image else windows_limit
        max_side = bounded_integer(parameters.get("ocrMaxSide", 2560), 1024, 4000, "OCR 最大边")
        gpu_limit = bounded_integer(parameters.get("gpuLimit", 8192), 2048, 14336, "OCR GPU 预算")
        command.extend(["-Limit", str(limit)])
        if name in {"text-scan", "text-scan-random", "text-scan-one", "text-pipeline-one"}:
            command.extend([
                "-OcrMaxSide", str(max_side),
                "-OcrGpuMemoryLimitMiB", str(gpu_limit),
            ])
        if single_image:
            relative_path = normalize_relative_path(str(parameters.get("path", "")))
            if not relative_path:
                raise ValueError("单图文本任务缺少相对路径")
            command.extend(["-InputPath", relative_path, "-Force"])
        album = str(parameters.get("album", "")).strip() if not single_image else ""
        if album:
            if album not in self.albums:
                raise ValueError("相册名称未注册")
            command.extend(["-AlbumName", album])
        extension = str(parameters.get("extension", "")).strip().lower()
        if extension:
            values = [item.strip().lstrip(".") for item in extension.split(",") if item.strip()]
            if not values or any(not re.fullmatch(r"[a-z0-9]{2,8}", item) for item in values):
                raise ValueError("扩展名筛选不安全")
            command.extend(["-FileExtension", ",".join(values)])
        if name in {"text-scan-random", "text-semantics-random"}:
            command.append("-Random")
        if not single_image:
            command.extend([
                "-Scope", self._scope(parameters),
                "-Classification", self._classification(parameters),
            ])
    elif name in {"photo-safety", "nudenet-scan", "nudenet-one", "marqo-nsfw", "marqo-one"}:
        single_image = name in {"nudenet-one", "marqo-one"}
        limit = 1 if single_image else windows_limit
        gpu_limit = bounded_integer(parameters.get("gpuLimit", 4096), 512, 14336, "照片安全 GPU 预算")
        command.extend(["-Limit", str(limit), "-SafetyGpuMemoryLimitMiB", str(gpu_limit)])
        if single_image:
            relative_path = normalize_relative_path(str(parameters.get("path", "")))
            if not relative_path:
                raise ValueError("单图照片安全扫描缺少相对路径")
            command.extend(["-InputPath", relative_path, "-Force", "-IncludeArtwork"])
        album = str(parameters.get("album", "")).strip() if not single_image else ""
        if album:
            if album not in self.albums:
                raise ValueError("相册名称未注册")
            command.extend(["-AlbumName", album])
        extension = str(parameters.get("extension", "")).strip().lower()
        if extension:
            values = [item.strip().lstrip(".") for item in extension.split(",") if item.strip()]
            if not values or any(not re.fullmatch(r"[a-z0-9]{2,8}", item) for item in values):
                raise ValueError("扩展名筛选不安全")
            command.extend(["-FileExtension", ",".join(values)])
        if not single_image and bool(parameters.get("random", True)):
            command.append("-Random")
        if not single_image:
            command.extend([
                "-Scope", self._scope(parameters),
                "-Classification", self._classification(parameters),
            ])
    elif name in {"classify", "classify-random", "heic", "retry", "classify-one"}:
        limit = 1 if name == "classify-one" else windows_limit
        depth = bounded_integer(parameters.get("depth", 2), 1, 4, "流水线深度")
        command.extend(["-Limit", str(limit), "-PipelineDepth", str(depth)])
        if name == "classify-one":
            relative_path = normalize_relative_path(str(parameters.get("path", "")))
            if not relative_path:
                raise ValueError("单图分析缺少相对路径")
            command.extend(["-InputPath", relative_path, "-SkipPreview"])
            if bool(parameters.get("retry", False)):
                command.append("-RetryErrors")
            if bool(parameters.get("force", False)):
                command.append("-Force")
        else:
            album = str(parameters.get("album", "")).strip()
            if album:
                if album not in self.albums:
                    raise ValueError("相册名称未注册")
                command.extend(["-AlbumName", album])
            extension = "" if name == "heic" else str(parameters.get("extension", "")).strip().lower()
            if extension:
                values = [item.strip().lstrip(".") for item in extension.split(",") if item.strip()]
                if not values or any(not re.fullmatch(r"[a-z0-9]{2,8}", item) for item in values):
                    raise ValueError("扩展名筛选不安全")
                command.extend(["-FileExtension", ",".join(values)])
        if name in {"classify-random", "heic", "retry"}:
            command.append("-Random")
        if name == "heic":
            command.extend(["-FileExtension", "heic,heif"])
        if name == "retry":
            command.append("-RetryErrors")
        if name != "classify-one":
            command.extend(["-Classification", self._classification(parameters)])
    elif name in {"archive-execute", "archive-restore"}:
        batch_id = bounded_integer(parameters.get("batchId", 0), 1, 1_000_000_000, "批次编号")
        command.extend(["-BatchId", str(batch_id)])
        if name == "archive-restore":
            items = parameters.get("itemIds") or []
            if not isinstance(items, list) or len(items) > 2000:
                raise ValueError("恢复项目编号无效")
            for item in items:
                command.extend(["-ItemId", str(bounded_integer(item, 1, 1_000_000_000, "归档项编号"))])
    return command
