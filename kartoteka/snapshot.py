"""Disk-backed snapshots with one background refresh at a time."""

import json
import logging
import time
from tempfile import NamedTemporaryFile
from threading import Lock
from pathlib import Path


LOG = logging.getLogger(__name__)


def update_status(checked_at, interval, *, auto_interval=None, running=False, retry_after=0):
    retry = max(0, retry_after - time.monotonic())
    return dict(checkedAt=checked_at, interval=interval, autoInterval=auto_interval,
                refreshing=running, failed=bool(retry),
                nextAt=max(checked_at + interval if checked_at else 0, int(time.time() + retry) + 1 if retry else 0))


class Snapshot:
    def __init__(self, path, max_age, fetch, worker, *, version=1, min_age=0):
        self.path = path
        self.max_age = max_age
        self.min_age = min_age
        self.fetch = fetch
        self.worker = worker
        self.version = version
        self.lock = Lock()
        self.data = None
        self.checked_at = None
        self.job = None
        self.retry_after = 0
        try:
            with path.open(encoding="utf-8") as source:
                saved = json.load(source)
            if isinstance(saved, dict) and saved.get("version") == version:
                checked_at = int(saved["checkedAt"])
                self.data, self.checked_at = saved["data"], checked_at
        except FileNotFoundError:
            pass
        except (OSError, ValueError, TypeError, KeyError):
            LOG.warning("Unable to read snapshot: %s", path.name, exc_info=True)

    def status(self):
        with self.lock:
            return update_status(self.checked_at, self.min_age, auto_interval=self.max_age,
                                 running=self.job is not None, retry_after=self.retry_after)

    def read(self, *, refresh=False, force=False, immediate=False, wait_for_first=False):
        with self.lock:
            age = self.min_age if force else self.max_age
            expired = self.checked_at is None or self.checked_at + age <= time.time()
            due = expired and self.retry_after <= time.monotonic()
            if (refresh or force) and self.job is None and (due or immediate):
                self.job = self.worker.submit(self._refresh)
            data, checked_at, job = self.data, self.checked_at, self.job
        if data is None and wait_for_first and job is not None:
            job.result()
            with self.lock:
                return self.data, self.checked_at, self.job is not None
        return data, checked_at, job is not None

    def _refresh(self):
        try:
            data = self.fetch()
        except Exception as exc:
            LOG.warning("Unable to refresh snapshot %s: %s", self.path.name, exc)
            with self.lock:
                self.retry_after = time.monotonic() + max(60, getattr(exc, "retry_after", 0))
                self.job = None
            return

        checked_at = int(time.time())
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.path.parent, delete=False) as target:
                target_path = Path(target.name)
                try:
                    json.dump({"data": data, "checkedAt": checked_at, "version": self.version},
                              target, ensure_ascii=False, separators=(",", ":"))
                    target.close()
                    target_path.replace(self.path)
                finally:
                    target.close()
                    target_path.unlink(missing_ok=True)
        except OSError:
            LOG.warning("Unable to save snapshot: %s", self.path.name, exc_info=True)
        with self.lock:
            self.data, self.checked_at = data, checked_at
            self.retry_after = 0
            self.job = None
