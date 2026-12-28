"""Ежедневная сборка в отдельном задании Toolforge с доступом к БД Ruwiki Works."""

import gzip
import json
import os
import sys
import time
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory

MIN_PAGES = 1000
MIN_FRACTION = 0.8
STATE = "rulesmap:status"


def refresh(collect, previous, pending, overrides=None):
    collect.all_pages()
    source = collect.candidates(overrides)
    old = collect.read_pages(previous)
    changed = {i for i in source if str(i) in pending or source[i] != old.get(i, {}).get("title")}
    print(f"Candidates {len(source)}, new or changed {len(changed)}", flush=True)
    target = collect.CACHE / "pages.jsonl"
    with target.open("w", encoding="utf-8") as file:
        # У остальных страниц сверяются категории и номера ревизий на случай пропуска событий.
        for ids, cache in ((sorted(changed), None), (sorted(source.keys() - changed), old)):
            for offset in range(0, len(ids), collect.BATCH_SIZE):
                pages = collect.fetch_pages(ids[offset:offset + collect.BATCH_SIZE], cache)
                print(json.dumps(pages, ensure_ascii=False), file=file)
    collect.aliases(source)
    return target


def publish(live, html):
    if b"window.RULESMAP=" not in html or b"</html>" not in html:
        raise ValueError("Incomplete bundle")
    live.mkdir(exist_ok=True)
    current = live / "index.html.gz"
    temp = live / "index.tmp"
    temp.write_bytes(gzip.compress(html, mtime=0))
    if gzip.decompress(temp.read_bytes()) != html:
        raise ValueError("Invalid gzip")
    if current.exists():
        backup = live / "previous.tmp"
        backup.write_bytes(current.read_bytes())
        backup.replace(live / "previous.html.gz")
    temp.replace(current)


def update(store, home, day, renew, enabled, *, jobs=()):
    import build
    import bundle
    import collect
    import wiki_api

    last = store.get_state(STATE, {})
    if not enabled():
        return False
    if not jobs and last.get("day") == day:
        return False
    if jobs and last.get("stage") == "ok" and all(job["due_at"] <= last.get("started", 0) for job in jobs):
        return True
    # Подтверждать только события, известные до начала сборки.
    cursor = store.get_state("changes:status", {}).get("latest", 0)
    pending = store.get_state("changes:pending", {})
    start = time.time()
    next_check = 0

    def heartbeat():
        nonlocal next_check
        if time.monotonic() >= next_check:
            renew()
            store.set_state("rulesmap:heartbeat", time.time())
            if not enabled():
                raise InterruptedError("Monitor paused")
            next_check = time.monotonic() + 60

    wiki_api.before_request = heartbeat
    store.set_state(STATE, dict(last, stage="building", started=start))
    try:
        previous = home / "pages.jsonl"
        # Один набор решений на весь запуск, включая предварительный отбор по названиям.
        overrides = store.get_state("rulesmap:selection", {})
        target = refresh(collect, previous, pending, overrides)
        renew()
        data = build.build(overrides)
        count = len(data["pages"])
        if count < max(MIN_PAGES, last.get("count", 0) * MIN_FRACTION) or not data["projects"]:
            raise ValueError("Incomplete snapshot")
        html = bundle.render(data).encode("utf-8")
        renew()
        if not enabled():
            raise InterruptedError("Monitor paused")
        target.replace(previous)
        publish(home / "live", html)
        store.set_state(STATE, dict(stage="ok", started=start, last_ok=time.time(), count=count,
                                   day=day, ack=max(last.get("ack", 0), cursor)))
        print(f"Published {count} pages in {time.time() - start:.1f}s", flush=True)
        return True
    except InterruptedError:
        store.set_state(STATE, dict(last, stage="paused"))
        return False
    except Exception:
        store.set_state(STATE, dict(last, stage="error", started=start))
        raise


def main():
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from toolforge_app.config import Settings
    from toolforge_app.map_worker import SLUG, enabled
    from toolforge_app.storage import Store

    settings = Settings.from_env()
    store = Store(settings.database_url)
    home = Path(os.environ["TOOL_DATA_DIR"]) / "rulesmap"
    home.mkdir(mode=0o700, exist_ok=True)
    day = datetime.now(settings.zone).date().isoformat()
    with store.worker_lease(processor="rulesmap-daily") as renew:
        if not renew:
            return
        control = store.control(SLUG)
        jobs = [job for job in store.queue(SLUG) if job["due_at"] <= time.time()]
        if not jobs:
            return

        def active():
            return enabled(store) and store.control(SLUG)["generation"] == control["generation"]

        with TemporaryDirectory(dir=home) as cache:
            os.environ["RULESMAP_CACHE"] = cache
            os.environ.pop("PYWIKIBOT_DIR", None)
            if update(store, home, day, renew, active, jobs=jobs):
                for job in jobs:
                    store.acknowledge(job)


if __name__ == "__main__":
    main()
