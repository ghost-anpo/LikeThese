from __future__ import annotations

import hashlib
import json
import re
import catalog
import copier
import multimodel_insights
from pathlib import Path
from typing import Any
from task_commands import normalize_relative_path
from review_common import RETRY_TASK_KINDS, RETRY_EXACT_TASKS, load_album_registry


class ReviewOutput:
    def plan_output(
        self, target: str, category: str = "", sha256s: Any = None, scope: str = "all",
        classification: str = "categorized", nsfw_level: str = "", *, pattern_id=None, pattern_threshold=None, rating="all",
    ) -> dict[str, Any]:
        classification = catalog.normalize_classification_scope(classification, default="categorized")
        if pattern_id is not None:
            if type(pattern_id) is not int or pattern_id < 1 or sha256s is not None:
                raise ValueError("请选择一个相册作为输出来源")
            matches, _ = self.pattern_matches(pattern_id, pattern_threshold, multimodel_insights.rating_space(rating))
            sha256s = [sha for sha, _ in matches]
            scope = "active"
            if not sha256s:
                raise ValueError("该相册暂时没有匹配结果")
        if sha256s is not None:
            nsfw_level = multimodel_insights.rating_space(rating)
        plan = self.store.plan_output(
            target, category, sha256s, scope, classification, nsfw_level,
            match_selection=pattern_id is not None,
        )
        plan_path = self.output_plan_root / f"{plan['planId']}.json"
        catalog.write_json_atomic(plan_path, plan)
        summary = {key: value for key, value in plan.items() if key != "items"}
        summary["sample"] = plan["items"][:20]
        return summary

    def execute_output(self, plan_id: str) -> dict[str, Any]:
        if not re.fullmatch(r"[0-9a-f]{64}", str(plan_id or "")):
            raise ValueError("输出计划编号无效")
        plan_path = self.output_plan_root / f"{plan_id}.json"
        if not plan_path.is_file():
            raise FileNotFoundError("输出计划不存在或已过期")
        plan = json.loads(plan_path.read_text(encoding="utf-8"))
        if (plan.get("sourceIdentity") != self.store.source_identity
                or plan.get("subScope") != self.sub_scope or plan.get("planId") != plan_id):
            raise ValueError("图库或目录已变化，请重新预览后再导出")
        execution = self.store.execute_output(plan)
        manifest = copier.write_manifest(plan, execution, Path(str(plan["target"])))
        return {
            **execution["summary"],
            "manifestPath": str(manifest),
            "manifestDisplay": copier.display_path(str(manifest)),
            "results": execution["results"][:50],
        }

    @staticmethod
    def _retry_safe_parameters(parameters: dict[str, Any]) -> dict[str, Any]:
        """Keep only whitelisted scope fields; never SHAs, paths or batch ids."""
        allowed = (
            "album", "classification", "scope", "extension", "limit",
            "modelKey", "depth", "gpuLimit", "ocrMaxSide", "disputeMode",
        )
        safe: dict[str, Any] = {}
        for key in allowed:
            value = parameters.get(key)
            if value not in (None, ""):
                safe[key] = value
        return safe

    def retry_preview(self, task: str, parameters: Any) -> dict[str, Any]:
        """Validate a retry scope and return counts plus an expiry fingerprint.

        The fingerprint is derived from the *actual* current failure SHA set
        (plus profile versions, scope and parameters), not just the counts, so
        two scopes with equal totals but different content cannot share a
        preview token.
        """
        if not isinstance(parameters, dict):
            raise ValueError("任务参数必须是对象")
        if task not in RETRY_TASK_KINDS:
            raise ValueError("该任务不支持失败续跑预览")
        safe = self._retry_safe_parameters(parameters)
        # Reuse the same scope validators (not a copied whitelist) so an unknown
        # scope or unregistered album is rejected before any preview is shown.
        self.tasks._scope(safe)
        album_name = str(safe.get("album", "")).strip()
        count_parameters = dict(safe)
        if album_name:
            self.tasks._refresh_albums()
            if album_name not in self.tasks.albums:
                raise ValueError("相册名称未注册")
            count_parameters["albumPath"] = normalize_relative_path(self.tasks.albums[album_name])
        preview = self.store.retry_counts(task, count_parameters)
        preview["safeParameters"] = safe
        preview["executable"] = task in RETRY_EXACT_TASKS and not preview.get("truncated")
        if preview.get("truncated"):
            preview["executionNote"] = "失败范围超过预览上限，请缩小相册/分类/扩展名范围后再续跑。"
        elif task not in RETRY_EXACT_TASKS:
            preview["executionNote"] = "该任务的精确续跑尚未接入，避免误扫未识别或已成功内容。"
        canonical = json.dumps(preview, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        preview["fingerprint"] = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:32]
        preview["notes"] = [
            "只统计当前启用 profile 的当前失败；已被成功结果覆盖的旧错误不计入。",
            "已成功与未识别内容不会重复识别；文件缺失或明显解码失败列为不建议直接重试。",
        ]
        return preview

    def start_retry(
        self, task: str, parameters: Any, fingerprint: str, include_risky: bool = False,
    ) -> dict[str, Any]:
        """Re-verify the preview, then launch only the previewed failure SHAs."""
        preview = self.retry_preview(task, parameters)
        if str(fingerprint or "") != preview["fingerprint"]:
            raise ValueError("续跑预览已过期，请重新预览后再启动")
        if task not in RETRY_EXACT_TASKS:
            raise ValueError("该任务的精确续跑尚未接入，避免误扫未识别或已成功内容")
        if preview.get("truncated"):
            raise ValueError("失败范围超过预览上限，请缩小范围后重新预览")
        selected = [str(sha) for sha in preview.get("retryableShas", [])]
        if include_risky:
            selected.extend(str(sha) for sha in preview.get("riskyShas", []))
        selected = sorted(set(selected))
        if not selected:
            raise ValueError("当前范围没有可重试的失败项")
        launch = dict(preview["safeParameters"])
        # The server computes the exact bounded set and hands it to the trusted
        # worker entry point; no client-supplied SHA or path is ever used.
        launch["limit"] = len(selected)
        return self.tasks.start_retry_plan(task, launch, selected)

    def current_albums(self) -> list[dict[str, str]]:
        if self.album_registry_path is not None:
            self.albums = load_album_registry(self.album_registry_path, self.source_identity)
        if self.sub_scope:
            return [entry for entry in self.albums
                    if entry["path"] == self.sub_scope or entry["path"].startswith(self.sub_scope + "/")]
        return self.albums
