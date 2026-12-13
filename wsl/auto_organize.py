"""Run selected local analysis tasks after adding a folder, behind manual jobs."""

from contextlib import closing
from dataclasses import dataclass
import logging
import sqlite3
import threading
import time

import plugins
from platform_compat import cpu_busy
from task_commands import SUB_SCOPE_TASKS
from task_history import task_target_key


# Only analysis commands are eligible, never an installer or a file operation.
TASKS = {
    "rating": ("wd-tagger", "blue-eye-nsfw", "marqo-nsfw"),
    "image_embedding": ("clipstral-index",),
    "ocr": ("text-scan",),
    "text_embedding": ("ocr-semantic-index",),
    "color": ("color-spectrum",),
    "aesthetic": ("aesthetic-scan",),
    "faces": ("face-scan",),
}
DEFAULTS = {"enabled": True, **{key: key != "faces" for key in TASKS}}
PREFIX = "autoOrganize."


@dataclass
class Plan:
    target: tuple
    work: list


class AutoOrganizer:
    def __init__(self, app):
        self.app = app
        self.lock = app.library_lock
        self.settings = DEFAULTS.copy()
        with closing(app.store.connect_readonly()) as db:
            for key, value in db.execute("SELECT key, value FROM project_preferences WHERE key LIKE ?",
                                         (PREFIX + "%",)):
                self.settings[key.removeprefix(PREFIX)] = value == "on"
        self.plans = {}
        self.running = None
        self.scheduled = False
        self.selection_version = 0

    def snapshot(self, source_id=None):
        with self.lock:
            return {"settings": self.settings.copy(), "pending": len(self.plans),
                    "watch": any(plan.target[0] == source_id for plan in self.plans.values()),
                    "running": self.running[1] if self.running else None}

    def configure(self, key, enabled):
        if key not in DEFAULTS or type(enabled) is not bool:
            raise ValueError("请选择自动整理项目和开关")
        with self.lock:
            with closing(self.app.store.connect()) as db, db:
                db.execute("INSERT OR REPLACE INTO project_preferences VALUES (?, ?)",
                           (PREFIX + key, "on" if enabled else "off"))
            self.settings[key] = enabled
            if not enabled and self.running and key in ("enabled", self.running[1]):
                self.yield_to_manual()
            self._schedule()
            return self.snapshot()

    def selection_changed(self, key):
        self.selection_version += 1
        if self.running and self.running[1] == key:
            self.yield_to_manual()

    def yield_to_manual(self):
        # Keep the current step. The worker publishes completed records on stop,
        # so the next invocation can select just the remaining items.
        if self.running:
            manager, _ = self.running
            self.running = None
            manager.cancel()

    def finished(self, manager):
        # Called under library_lock before the next manual job takes over.
        job = manager.job
        if manager._shutting_down:
            self.plans.pop(manager, None)
        elif job.get("organize") and job.get("target") and job["status"] == "succeeded" and self.settings["enabled"]:
            work = [(key, task) for key, tasks in TASKS.items() if self.settings[key]
                    for task in tasks if not manager.sub_scope or task in SUB_SCOPE_TASKS]
            if work:
                self.plans[manager] = Plan(task_target_key(job["target"]), work)
        elif self.running and self.running[0] is manager:
            if job["status"] == "stopped":
                self.plans.pop(manager, None)
            else:
                self._advance(manager)
        self.running = None
        self._schedule()

    def _advance(self, manager):
        plan = self.plans[manager]
        plan.work.pop(0)
        if not plan.work:
            del self.plans[manager]

    def _busy(self):
        return any(m.process is not None or m.queue.next_at() for m in self.app._task_managers())

    def _schedule(self):
        if self.scheduled or not self.settings["enabled"] or not self.plans or self._busy():
            return
        self.scheduled = True
        timer = threading.Timer(3, self._step)
        timer.daemon = True
        timer.start()

    def _step(self):
        with self.lock:
            if not self.plans:
                self.scheduled = False
                return
            # Defer new automatic batches while the gallery is loading, without
            # pausing a user-started job or interrupting an in-flight write.
            if time.monotonic() < self.app.background.idle_after:
                self.scheduled = False
                self._schedule()
                return
            manager = next(iter(self.plans))
            plan = self.plans[manager]
        try:
            self._try_start(manager, plan)
        except (OSError, ValueError, sqlite3.Error, ImportError, RuntimeError):
            logging.exception("自动整理未能启动")
            with self.lock:
                if self.plans.get(manager) is plan:
                    self._advance(manager)
        finally:
            with self.lock:
                self.scheduled = False
                self._schedule()

    def _try_start(self, manager, plan):
        target, work = plan.target, plan.work
        with self.lock:
            if self.plans.get(manager) is not plan or not self.settings["enabled"] or self._busy():
                return
            if manager._shutting_down or manager not in self.app._task_managers():
                del self.plans[manager]
                return
            while work and not self.settings[work[0][0]]:
                self._advance(manager)
            if not work:
                return
            key, task = work[0]
            version = self.selection_version
        # Probing the worker and counting candidates can take seconds. Never hold
        # the shared task lock during those calls.
        manifests = plugins.all_plugins()
        selected = any(task == manifests[pid]["tasks"]["ids"][0] and plugins.installed(pid)
                       for pid in plugins.active(key))
        # Each invocation snapshots the entire catalog and loads the model.
        # Let the worker handle batching and publish its own incremental results.
        params = {"limit": 0, "performanceMode": "quiet", "classification": "all"}
        if selected:
            if cpu_busy():
                return
            view = self.app.for_library(target[0], manager.sub_scope)
            gpu = view.preflight._probe_gpu()
            if key != "color" and (gpu.get("utilization") or 0) >= 50:
                return
            check = view.preflight.check(task, params, include_plan=True)
            selected = check["supported"] and not check["blocking"] and check.get("pendingCount")
        with self.lock:
            if (self.plans.get(manager) is not plan or self._busy() or not self.settings["enabled"]
                    or version != self.selection_version):
                return
            if manager._shutting_down or manager not in self.app._task_managers() or (
                    task_target_key(manager.resolve_target()) != target):
                del self.plans[manager]
                return
            if not selected or not self.settings[key]:
                self._advance(manager)
                return
            manager.start(task, params)
            self.running = manager, key
