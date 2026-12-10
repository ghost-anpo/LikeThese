"""后台预处理: prepares what can be prepared ahead of time while the service is idle.

One thread at the lowest CPU priority (nice 19, inherited by the converters it starts) that works
in small steps and rests four times as long as the CPU each step used, so it takes about a fifth of
one core (counting the whole service, decoder threads and video converters included). Steps that
mostly wait for the disk rest as long as they took, so the disk stays free half the time. It steps aside while a task (scan, OCR, model indexing) is running and stops
between two steps, within a second or two, when it is switched off.

What it prepares, in order: missing thumbnails, the small 全景 sheets of the default view, then the
medium and large 全景 tiles of every picture in both shapes. When everything is ready it looks again
every ten minutes for new pictures.
"""

from contextlib import closing
import os
from pathlib import Path
import resource
import threading
import time

import overview_tiles
from video_frames import VIDEO_EXTENSIONS

PREFERENCE = "backgroundPrep"
REST = 4.0           # rest this many times as long as the CPU the step used
STEP_SECONDS = 0.25  # one step does about this much work before resting
RESCAN_SECONDS = 600
DEFAULT_SPACE = "safe"


def _cpu_seconds():
    """CPU used so far by the whole service and the converters it waited for. Decoders run their own
    threads, so this thread alone would undercount; counting everything also makes the work rest
    longer while someone is using the service."""
    own = resource.getrusage(resource.RUSAGE_SELF)
    children = resource.getrusage(resource.RUSAGE_CHILDREN)
    return own.ru_utime + own.ru_stime + children.ru_utime + children.ru_stime


class BackgroundPrep:
    def __init__(self, app):
        self.app = app
        self.lock = threading.Lock()
        self.thread = None
        self.stop_event = threading.Event()
        self.unreadable = set()  # pictures that failed once are not tried again until the service restarts
        self.status = {"enabled": False, "state": "off", "step": "", "done": 0, "total": 0, "failed": 0}
        if self._saved():
            self.start()

    def _saved(self):
        with closing(self.app.store.connect_readonly()) as db:
            row = db.execute("SELECT value FROM project_preferences WHERE key=?", (PREFERENCE,)).fetchone()
        return bool(row) and row[0] == "on"

    def snapshot(self):
        with self.lock:
            return dict(self.status)

    def _set(self, **changes):
        with self.lock:
            self.status.update(changes)

    def set_enabled(self, enabled):
        with closing(self.app.store.connect()) as db, db:
            db.execute("INSERT OR REPLACE INTO project_preferences VALUES (?, ?)",
                       (PREFERENCE, "on" if enabled else "off"))
        if enabled:
            self.start()
        else:
            self.stop()
        return self.snapshot()

    def start(self):
        with self.lock:
            if self.thread is not None and self.thread.is_alive() and not self.stop_event.is_set():
                return
            self.stop_event = threading.Event()
            self.status.update(enabled=True, state="working", step="", done=0, total=0, failed=0)
            self.thread = threading.Thread(target=self._run, args=(self.stop_event,), daemon=True,
                                           name="background-prep")
            self.thread.start()

    def stop(self, wait=2.0):
        with self.lock:
            thread = self.thread
            self.stop_event.set()
            self.status.update(enabled=False, state="stopping" if thread and thread.is_alive() else "off")
        if thread is not None:
            thread.join(wait)
            if not thread.is_alive():
                self._set(state="off", step="", done=0, total=0)

    # ---- pacing

    def _busy(self):
        with self.app.library_lock:
            return any(manager.process is not None for manager in self.app._task_managers())

    def _rest(self, stop, seconds):
        """Rest after a step; wait out running tasks. False once switched off."""
        if stop.wait(max(0.05, seconds)):
            return False
        if self._busy():
            self._set(state="paused")
            while self._busy():
                if stop.wait(5):
                    return False
            self._set(state="working")
        return True

    def _steps(self, stop, label, items, work):
        """Run `work` over items in small steps. False once switched off."""
        self._set(step=label, done=0, total=len(items), failed=0)
        started, started_cpu = time.monotonic(), _cpu_seconds()
        for index, item in enumerate(items):
            try:
                work(item)
            except Exception:  # one unreadable picture must not stop the rest
                with self.lock:
                    self.status["failed"] += 1
                if isinstance(item, str):
                    self.unreadable.add(item)
            self._set(done=index + 1)
            took, used = time.monotonic() - started, _cpu_seconds() - started_cpu
            if max(took, used) >= STEP_SECONDS or stop.is_set():
                if not self._rest(stop, max(used * REST, took)):
                    return False
                started, started_cpu = time.monotonic(), _cpu_seconds()
        return not stop.is_set()

    # ---- what to prepare

    def _libraries(self):
        with closing(self.app.store.connect_readonly()) as db:
            rows = db.execute("""
                SELECT id, linux_root FROM sources
                WHERE id NOT IN (SELECT source_id FROM library_scope_aliases) ORDER BY id
            """).fetchall()
        return [row[0] for row in rows if Path(row[1]).is_dir()]

    def _active(self, source_id):
        """Pictures and videos of a library (sidecar files such as .aae have nothing to show)."""
        videos = ", ".join("?" * len(VIDEO_EXTENSIONS))
        with closing(self.app.store.connect_readonly()) as db:
            return [row[0] for row in db.execute(f"""
                SELECT DISTINCT sha256 FROM assets WHERE source_id=? AND state='active'
                AND (media_kind='image' OR lower(extension) IN ({videos})) ORDER BY sha256
            """, (source_id, *VIDEO_EXTENSIONS)) if row[0] not in self.unreadable]

    def _thumbnails(self):
        root = self.app.thumbnail_root
        with os.scandir(root) as entries:
            return {entry.name[:-4] for entry in entries if entry.name.endswith(".jpg")}

    def _run(self, stop):
        try:
            os.setpriority(os.PRIO_PROCESS, threading.get_native_id(), 19)
        except (AttributeError, OSError):
            pass
        try:
            while not stop.is_set():
                if not self._round(stop):
                    break
                self._set(state="done", step="", done=0, total=0)
                if stop.wait(RESCAN_SECONDS):
                    break
                self._set(state="working")
        finally:
            with self.lock:
                if self.stop_event is stop:
                    self.status.update(state="off", step="", done=0, total=0)

    def _round(self, stop):
        if not self._rest(stop, 0):
            return False
        libraries = self._libraries()
        # 1. thumbnails every other view is built from
        for source_id in libraries:
            have = self._thumbnails()
            missing = [sha for sha in self._active(source_id) if sha not in have]
            if missing:
                view = self.app.for_library(source_id)
                if not self._steps(stop, "缩略图", missing, view.ensure_thumbnail):
                    return False
        # 2. small 全景 sheets of the default view
        for source_id in libraries:
            view = self.app.for_library(source_id)
            with closing(view._pattern_root_connection()) as db:
                db.execute("BEGIN")
                visibility = view.patterns.visibility_for(db, source_id, view._pattern_root_connection)
                numbers = sorted(set(overview_tiles.tile_numbers(db, source_id).values()))
            with view.patterns.visibility_lock:
                allowed = set(visibility.allowed(DEFAULT_SPACE))
            sheets = [(shape, number) for shape in overview_tiles.SHEETS
                      for number in sorted({n // overview_tiles.per_sheet(shape, "s") for n in numbers})]

            def build(item, view=view, source_id=source_id, allowed=allowed):
                shape, number = item
                with closing(view._pattern_root_connection()) as db:
                    overview_tiles.build_sheet(db, source_id, DEFAULT_SPACE, shape, "s", number, allowed,
                                               view.thumbnail_root, view.preview_root / "overview", cancel=stop)

            if not self._steps(stop, "全景小图", sheets, build):
                return False
        # 3. medium and large 全景 tiles, both shapes
        have = self._thumbnails()
        done = self.app.overview_store.complete()
        wanted = sorted({sha for source_id in libraries for sha in self._active(source_id)
                         if sha in have and sha not in done})
        store, thumbnails = self.app.overview_store, self.app.thumbnail_root
        return self._steps(stop, "全景中图和大图", wanted, lambda sha: store.fill(sha, thumbnails))
