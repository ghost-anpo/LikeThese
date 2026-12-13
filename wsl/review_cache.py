from __future__ import annotations

from functools import lru_cache
import json
import os
import queue
import sqlite3
import subprocess
import threading
from pathlib import Path
from typing import Any
from platform_compat import to_wsl_path


class PersistentQueryEncoder:
    def __init__(self, python: str | Path, script: str, *, fixed_model: bool = False, prefix=(), worker_root=None) -> None:
        command = [str(python), str(Path(script).resolve()), "--query-worker" if fixed_model else "_text-worker"]
        self.environment = {"HF_HUB_OFFLINE": "1"}
        if worker_root is not None:
            self.environment["IMAGE_LIBRARY_WORKER_ROOT"] = str(worker_root)
        if prefix:
            variables = [f"{key}={to_wsl_path(value)}" for key, value in self.environment.items()]
            command = [*prefix, "env", *variables, *map(to_wsl_path, command)]
        self.encode = lru_cache(maxsize=128)(self.encode)
        self.command = command
        self.fixed_model = fixed_model
        self.lock = threading.Lock()
        self.process: subprocess.Popen[str] | None = None
        self.model_id = ""

    @staticmethod
    def _read_output(stream, replies):
        for line in stream:
            replies.put(line)
        replies.put("")

    def _close_locked(self) -> None:
        process, self.process = self.process, None
        if process is not None:
            process.kill()
            process.wait()
            process.stdin.close()
            process.stdout.close()

    def close(self) -> None:
        with self.lock:
            self._close_locked()

    def encode(self, query: str, model_id: str) -> list[float]:
        return self._request(query, model_id)["vector"]

    def _request(self, query: str | None, model_id: str) -> dict[str, Any]:
        with self.lock:
            process = self.process
            if process is None or process.poll() is not None or self.model_id != model_id:
                self._close_locked()
                process = subprocess.Popen(
                    self.command if self.fixed_model else [*self.command, model_id],
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, encoding="utf-8",
                    env={**os.environ, **self.environment},
                )
                self.process = process
                self.model_id = model_id
                self.replies = queue.Queue()
                threading.Thread(target=self._read_output, args=(process.stdout, self.replies), daemon=True).start()
            try:
                process.stdin.write(json.dumps(query) + "\n")
                process.stdin.flush()
                result = json.loads(self.replies.get(timeout=120))
            except queue.Empty as error:
                self._close_locked()
                raise TimeoutError("搜索模型响应超时") from error
            except (OSError, ValueError):
                self._close_locked()
                raise
            if "error" in result:
                raise RuntimeError(result["error"])
            return result


class AlbumCache:
    """Compare data_version on one idle reader shared by library contexts."""

    def __init__(self, path):
        self.path = path
        self.lock = threading.Lock()
        self.reader = None
        self.version = None
        self.entries = {}
        self.pending = {}

    def _revision(self):
        if self.reader is None:
            self.reader = sqlite3.connect(f"{self.path.as_uri()}?mode=ro", uri=True, check_same_thread=False)
        version = self.reader.execute("PRAGMA data_version").fetchone()[0]
        if version != self.version:
            self.entries.clear()
            self.version = version
        return version

    def get(self, key, load):
        # A click can arrive during hover prefetch. Always recheck the database
        # after waiting, including when the first request failed.
        while True:
            with self.lock:
                revision = self._revision()
                if key in self.entries:
                    return self.entries[key]
                waiting = self.pending.get(key)
                if waiting is None:
                    self.pending[key] = threading.Event()
                    break
            waiting.wait()
        try:
            result = load()
            with self.lock:
                if result.get("count") != 0 and revision == self._revision():
                    if len(self.entries) >= 48:
                        self.entries.pop(next(iter(self.entries)))
                    self.entries[key] = result
            return result
        finally:
            with self.lock:
                self.pending.pop(key).set()

    def close(self):
        with self.lock:
            if self.reader is not None:
                self.reader.close()
                self.reader = None
            self.entries.clear()
