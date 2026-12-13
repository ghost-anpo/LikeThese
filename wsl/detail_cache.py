"""Size policy for disposable full-size HEIF display copies only."""

from contextlib import closing
import logging
import os
from pathlib import Path
import re
import stat
import threading
import time


_PREFERENCE = "detailCacheMiB"
_LIMITS = (512, 1024, 4096, 0)
_HOT = 3600
_WEEK = 7 * 86400
_NAME = re.compile(r"[a-f0-9]{64}\.jpg")


class DetailCache:
    def __init__(self, store, directory):
        self.store = store
        self.directory = directory
        self.lock = threading.Lock()
        self.sweep_lock = threading.Lock()
        self.next_check = 0
        with closing(store.connect_readonly()) as db:
            row = db.execute("SELECT value FROM project_preferences WHERE key=?", (_PREFERENCE,)).fetchone()
        self.limit = int(row[0]) if row and row[0] in map(str, _LIMITS) else 1024

    def hit(self, path, valid):
        # Refresh recency at most every ten minutes, without a DB write per view.
        with self.lock:
            if not valid(path):
                return False
            try:
                if time.time() - path.stat().st_mtime > 600:
                    os.utime(path, follow_symlinks=False)
            except (OSError, NotImplementedError):
                pass
            return True

    def published(self):
        # Called under the decoder lock. Never walk the cache on the request thread.
        now = time.monotonic()
        if self.limit and now >= self.next_check:
            self.next_check = now + 300
            threading.Thread(target=self._background, daemon=True).start()

    def _background(self):
        try:
            self.sweep()
        except Exception:
            logging.exception("未完成全尺寸预览缓存整理")

    def _files(self):
        if self.directory.resolve() != self.directory:
            raise ValueError("全尺寸缓存目录指向其他位置，已停止整理")
        with os.scandir(self.directory) as entries:
            for entry in entries:
                if not _NAME.fullmatch(entry.name):
                    continue
                try:
                    # Windows DirEntry.stat() may omit the hard-link count.
                    info = os.lstat(entry.path)
                except FileNotFoundError:
                    continue
                if stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and not (
                    getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
                ):
                    yield info.st_mtime_ns, Path(entry.path), info.st_size

    def summary(self):
        total = cold = count = 0
        cutoff = time.time_ns() - _WEEK * 10**9
        for modified, _, size in self._files():
            total += size
            count += 1
            if modified < cutoff:
                cold += size
        return dict(limitMiB=self.limit, bytes=total, count=count, coldBytes=cold)

    def sweep(self, *, limit=None, cold=False):
        with self.sweep_lock:
            if limit is not None:
                if type(limit) is not int or limit not in _LIMITS:
                    raise ValueError("请选择全尺寸缓存容量")
                with closing(self.store.connect()) as db, db:
                    db.execute("INSERT OR REPLACE INTO project_preferences VALUES (?, ?)",
                               (_PREFERENCE, str(limit)))
                self.limit = limit
            if not cold and not self.limit:
                return 0
            files = sorted(self._files())
            remaining = sum(size for _, _, size in files)
            target = 0 if cold else self.limit * 1024**2
            if remaining <= target:
                return 0
            with closing(self.store.connect_readonly()) as db:
                for (root,) in db.execute("SELECT linux_root FROM sources"):
                    source = Path(root).resolve()
                    if self.directory.is_relative_to(source) or source.is_relative_to(self.directory):
                        raise ValueError("缓存与图库目录重叠，已停止整理")
            cutoff = time.time_ns() - (_WEEK if cold else _HOT) * 10**9
            freed = 0
            for modified, path, size in files:
                if remaining <= target or modified >= cutoff:
                    break
                with self.lock:
                    try:
                        info = path.lstat()
                        if (info.st_mtime_ns != modified or info.st_size != size
                                or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                                or path.resolve() != path):
                            continue
                        path.unlink()
                    except OSError:
                        continue
                freed += size
                remaining -= size
            return freed
