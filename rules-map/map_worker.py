"""Исполнитель карты. Тяжёлая сборка работает вне очереди википравок."""

import subprocess
import sys
import time
from pathlib import Path

from .config import Settings
from .runtime import service_enabled, shutdown_event
from .schedules import MAP_TASK, schedule_recurring
from .storage import Store

CHECK_SECONDS = 15
TIMEOUT = 3600
BUILD = Path(__file__).with_name("daily.py")
SLUG = MAP_TASK.slug


def enabled(store):
    return service_enabled(store, "monitor") and store.control(SLUG)["mode"] == "active"


def run_build():
    # Каждый запуск получает новую дату снимка, временный каталог и сеанс API.
    subprocess.run([sys.executable, "-u", str(BUILD)], check=True, timeout=TIMEOUT)


def tick(settings, store, now):
    store.set_state("rulesmap:heartbeat", now)
    jobs = store.queue(SLUG)
    if not any(job["kind"] == "daily" for job in jobs):
        schedule_recurring(settings, store, SLUG, now)
    due = [job for job in jobs if job["due_at"] <= now]
    if not due or not enabled(store):
        return
    try:
        run_build()
    except (subprocess.SubprocessError, OSError):
        # Одна повторная попытка, в том числе при принудительном завершении по тайм-ауту.
        store.patch_state("rulesmap:status", {"stage": "error", "failed_at": time.time()})
        for job in due:
            if job["attempts"]:
                store.acknowledge(job)
            else:
                store.retry(job, time.time())
        raise


def main():
    stopping = shutdown_event()
    settings = Settings.from_env()
    store = Store(settings.database_url, pool_size=1)
    while not stopping.is_set():
        try:
            tick(settings, store, time.time())
        except subprocess.SubprocessError:
            print("Map build failed or timed out", flush=True)
        stopping.wait(CHECK_SECONDS)


if __name__ == "__main__":
    main()
