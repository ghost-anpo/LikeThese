from __future__ import annotations

import json
import multimodel_insights
from contextlib import closing
from pathlib import Path
from project_trash import selected_hashes


class ReviewTransfers:
    def transfer_targets(self):
        with closing(self.store.connect_readonly()) as db:
            source_id = self.store.source_id(db)
        libraries = self.libraries.switcher(source_id, self.sub_scope, tree=False)["libraries"]
        return {"libraries": [{"id": item["id"], "name": item["name"], "offline": item["state"] == "offline"}
                              for item in libraries if item["id"] != source_id]}

    def transfer_preview(self, body, space):
        with closing(self.store.connect_readonly()) as db:
            source_id = self.store.source_id(db)
        target = body.get("targetLibrary")
        if type(target) is not int or target < 1:
            raise ValueError("请选择目标图库")
        template_id = body.get("templateId")
        selection = body.get("selection")
        if selection not in ("selected", "template"):
            raise ValueError("请选择要移动的范围")
        scores, threshold = None, None
        if template_id is not None:
            if type(template_id) is not int or template_id < 1:
                raise ValueError("当前图库里没有这个相册")
            threshold = body.get("threshold")
            scores = dict(self.pattern_matches(template_id, threshold, space)[0])
        if selection == "template":
            if scores is None:
                raise ValueError("请先打开一个相册")
            shas = list(scores)
        else:
            shas = selected_hashes(body, limit=10_000)
            if scores is not None and any(sha not in scores for sha in shas):
                raise ValueError("有选中的图片不在当前匹配结果里，请刷新后重新选择")
        new_folder = multimodel_insights.require_boolean(body.get("newFolder", False), "新建子文件夹")
        plan = self.transfers.plan(source_id, target, shas, from_scope=self.sub_scope,
                                   to_scope=body.get("folder", ""), new_folder=new_folder,
                                   placement=body.get("placement"), conflict_mode=body.get("conflictMode"),
                                   template_id=template_id, threshold=threshold, scores=scores)
        if scores is not None:
            lowest = sorted(((sha, scores[sha]) for sha in shas), key=lambda result: (result[1], result[0]))[:12]
            plan["lowest"] = self.pattern_cards(lowest, space)
        return self._transfer_display(plan)

    def _transfer_display(self, batch):
        with closing(self.transfers.store.connect_readonly()) as db:
            target = db.execute("""SELECT s.linux_root,n.name FROM sources s
                LEFT JOIN library_aliases n ON n.source_id=s.id WHERE s.id=?""", (batch["to_source_id"],)).fetchone()
        batch["targetName"] = (target["name"] or Path(target["linux_root"]).name) if target else "已移除的图库"
        batch["targetDisplay"] = " / ".join(filter(None, (batch["targetName"], batch["to_scope"])))
        return batch

    @staticmethod
    def _transfer_job(manager, transfer):
        with manager.lock:
            current = manager.snapshot()
            if current.get("transferId") == transfer and current["status"] == "running":
                return {key: current[key] for key in ("id", "status", "name", "stopRequested")}
            queued = manager.queue.find(("library-transfer", "library-transfer-revert"), {"transferId": transfer})
            return queued or (current if current.get("transferId") == transfer else None)

    def transfer_status(self, source_id, transfer):
        batch = self.transfers.detail(transfer, source_id)
        application = self.transfer_application
        manager = application.for_library(source_id, batch["from_scope"], records_only=True).tasks
        job = self._transfer_job(manager, transfer)
        batch["job"] = {key: job[key] for key in ("id", "status", "name") if key in job} if job else None
        return self._transfer_display(batch)

    def transfer_pending(self, source_id, template_id):
        with closing(self.store.connect_readonly()) as db:
            rows = db.execute("""
                SELECT id FROM library_transfers
                WHERE from_source_id=? AND from_scope=? AND template_id IS ?
                  AND (status IN ('running','stopped') OR (status='planned' AND EXISTS (
                    SELECT 1 FROM library_transfer_items i WHERE i.transfer_id=library_transfers.id)))
                ORDER BY status='planned', created_at DESC LIMIT 2
            """, (source_id, self.sub_scope, template_id)).fetchall()
        for row in rows:
            batch = self.transfer_status(source_id, row["id"])
            if batch["status"] != "planned" or (batch["job"] and batch["job"]["status"] in ("running", "queued", "stopped")):
                return batch
        return None

    def transfer_control(self, source_id, transfer, action, body):
        batch = self.transfers.detail(transfer, source_id)
        application = self.transfer_application
        with application.library_lock:
            manager = application.for_library(source_id, batch["from_scope"], records_only=action == "stop").tasks
            job = self._transfer_job(manager, transfer)
            busy = job and job["status"] in ("running", "queued")
            if action == "stop":
                if busy and job["name"] == "library-transfer":
                    if job["status"] == "queued":
                        manager.remove_queued(job["id"])
                    else:
                        manager.cancel()
            elif busy:
                if action == "revert" or job["name"] != "library-transfer":
                    raise ValueError("请等当前操作完成，或先停止这批移动")
            elif action == "run":
                retry = multimodel_insights.require_boolean(body.get("retryFailed", False), "重试失败项")
                if retry and not any(item["status"] == "failed" and item["target_action"] != "conflict"
                                     and item["trash_batch_id"] is None for item in batch["items"]):
                    raise ValueError("没有可重试的移动项")
                if batch["status"] == "reverted" or (batch["status"] == "done" and not retry):
                    raise ValueError("这批移动已经结束，请重新预览")
                remember = multimodel_insights.require_boolean(body.get("remember", False), "记住相册去向")
                if remember and batch["template_id"] is not None:
                    destination = self._transfer_display(batch)
                    value = json.dumps({"libraryId": batch["to_source_id"], "scope": batch["to_scope"],
                                        "label": destination["targetDisplay"], "placement": batch["placement"]},
                                       ensure_ascii=False)
                    with closing(self.transfers.store.connect()) as db, db:
                        db.execute("UPDATE pattern_templates SET transfer_destination_json=? WHERE id=? AND source_id=?",
                                   (value, batch["template_id"], source_id))
                manager.start("library-transfer", {"transferId": transfer, "retryFailed": retry}, enqueue=True)
            else:
                item_id = body.get("itemId")
                if item_id is not None and (type(item_id) is not int or not any(
                    item["id"] == item_id for item in batch["items"]
                )):
                    raise ValueError("这批移动里找不到要撤回的条目")
                if batch["status"] not in ("done", "stopped", "reverted"):
                    raise ValueError("请先继续上次移动，或停止当前批次")
                manager.start("library-transfer-revert", {"transferId": transfer, "itemId": item_id}, enqueue=True)
        return self.transfer_status(source_id, transfer)
