"""Shared overview of enabled processors and their actual run/queue state."""
import json
import time

from .processors import TASKS, PROCESSOR_GROUPS, Processor, get_processor
from .processors.obkat.service import overview_counts, report as obkat_report
from .processors.article_reports import report_counts
from .processors.daily import TASK_SLUGS as DAILY_TASKS, get_config, report as daily_report
from .schedules import get_schedule, schedule_fields, next_task_time, next_month_end_time, next_change_poll
from .execution import ready_jobs
from .runtime import execution_settings, service_enabled
from .health import component_health
from .task_snapshot import TaskSnapshot

OVERVIEW = Processor("overview", "Обзор", "Обзор", "Состояние всех задач", True)


def next_month_end(settings, now, store=None):
    clock = get_schedule(settings, store, "obkat")["month_end_time"] if store else settings.month_end_time
    return next_month_end_time(clock, now, settings.zone, store.get_state("last_month_end") if store else None)


def _cards(settings, store, snapshot, now, *, only=None, details=False):
    settings = execution_settings(settings, snapshot)
    cards = []
    monitor = component_health(settings, snapshot, 'monitor', now)
    automatic = service_enabled(snapshot, 'executor')
    waiting = ready_jobs(store, now, exclude_running=True, snapshot=snapshot)
    for task in TASKS:
        if only is not None and task.slug != only:
            continue
        processor = get_processor(task.processor)
        if not task.enabled:
            cards.append({"task": task, "processor": processor, "enabled": False,
                          "status": "unconnected", "status_label": "Не подключена",
                          "report": None, "queued": 0, "last_run": None, "next_job": None})
            continue
        maintenance = task.slug in DAILY_TASKS
        config = get_config(snapshot, task.slug) if maintenance else None
        schedule = get_schedule(settings, snapshot, task.slug)
        pending = [job for job in snapshot.jobs if job['processor'] == task.slug]
        if maintenance:
            report = None if details else report_counts(snapshot, task.slug, config, pending)
            if report is None:
                report = daily_report(store, task.slug, config)
        else:
            report = obkat_report(store) if details else overview_counts(store)
        latest = snapshot.latest.get(task.slug)
        imported = snapshot.imports.get(task.slug)
        if latest and imported and (-latest['started_at'], latest['id']) < (-imported['started_at'], imported['id']):
            imported = None
        control = snapshot.control(task.slug)
        mode = control["mode"]
        running = latest and latest["status"] == "running"
        position = next((index + 1 + bool(snapshot.running) for index, job in enumerate(waiting)
                         if job["processor"] == task.slug), None)
        progress = None
        if running:
            events = json.loads(latest["events"])
            terminal = {"edited", "would_edit", "unchanged", "missing", "bot_excluded", "temporary_skip"}
            progress = dict(checked=sum(event["code"] in terminal for event in events),
                            title=next((event["title"] for event in reversed(events) if event.get("title")), ""),
                            message=events[-1]["message"] if events else "Начало обработки")
        if running and mode == "active":
            active_job = next((event.get("job") for event in events
                               if event["code"] == "started"), None)
            # Keep a newer edit of the same page visible as the next job.
            if active_job:
                pending = [job for job in pending
                           if any(job[key] != value for key, value in active_job.items())]
        prefix = task.slug + ":" if maintenance else ""
        heartbeat = max(snapshot.get_state(prefix + "worker_heartbeat", 0), snapshot.get_state("executor_heartbeat", 0))
        online = now - heartbeat < max(300, settings.poll_seconds * 4)
        error = snapshot.get_state(prefix + "worker_error") or report.get("monitor_error")
        failed = latest and latest["status"] == "failed" and not (
            control.get("action") == "restart" and latest["started_at"] < control["at"])
        status = (mode if mode != "active" else "running" if running else "queued" if position
                  else "error" if error or failed else "scheduled" if pending or (
                      maintenance and (online or latest and latest['status'] == 'success')) else
                  "success" if latest and latest["status"] == "success" else "waiting" if online else "offline")
        labels = {"paused": "Пауза запрошена" if running else "На паузе",
                  "stopped": "Остановка запрошена" if running else "Остановлена",
                  "error": "Ошибка", "running": "В работе", "scheduled": "Запланирована",
                  "queued": "Ожидает очереди",
                  "success": "Выполнена",
                  "waiting": "Ожидает запуска", "offline": "Ожидает запуска"}
        if mode == 'active' and not running and not position and not automatic:
            status = 'paused'
            labels['paused'] = 'Обработка выключена'
        last_search = report['latest_check'] if maintenance else snapshot.get_state('last_poll')
        search_enabled = task.search_minutes is not None and monitor['enabled'] and mode != 'stopped'
        next_search = None
        if last_search and search_enabled:
            interval = schedule['search_minutes'] * 60
            next_search = next_change_poll(last_search, interval) if task.slug == 'obkat' else last_search + interval
        search_online = search_enabled and monitor['online'] and not (
            snapshot.get_state(prefix + 'monitor_error') if maintenance else snapshot.get_state('worker_error'))
        search_status = ('Поиск остановлен' if mode == 'stopped' else 'Поиск выключен' if not monitor['enabled']
                         else 'Поиск работает' if search_online else 'Поиск недоступен')
        next_job = min(pending, key=lambda job: job['due_at']) if pending else None
        cards.append({"task": task, "processor": processor, "enabled": True, "report": report,
            "last_run": latest, "snapshot": imported, "config": config,
            "next_job": next_job,
            "queued": len(pending), "online": online, "error": error,
            "pending": pending,
            "control": control, "running": running, "status": status, "status_label": labels[status],
            "queue_position": position, "progress": progress,
            "schedule": schedule, "schedule_fields": schedule_fields(settings, snapshot, task.slug),
            "last_search": last_search,
            "next_search": next_search,
            "search_status": search_status, "search_online": search_online,
            "automatic_enabled": automatic,
            "manual_next": bool(next_job and next_job['key'] in snapshot.requests),
            "next_scheduled": next_task_time(settings, snapshot, task.slug, now) if maintenance else None,
            "run_time": config["run_time"] if maintenance else None,
            "dry_run": bool(latest['dry_run']) if running else (
                not (settings.wiki_write and config["autosave"]) if maintenance else not settings.wiki_write),
            "month_end": next_month_end(settings, now, snapshot) if processor.slug == "obkat" else None})
    for card in cards:
        card['display_title'] = card['processor'].nav_title or card['task'].title
    return cards


def task_card(settings, store, snapshot, slug, *, details=True):
    return _cards(settings, store, snapshot, time.time(), only=slug, details=details)[0]


def build_overview(settings, store, now=None, *, snapshot=None):
    now = time.time() if now is None else now
    cards = _cards(settings, store, snapshot or TaskSnapshot(store), now)
    groups = [dict(spec=group, cards=[card for card in cards if card['processor'].slug in group.processors])
              for group in PROCESSOR_GROUPS]
    return {"cards": cards, "groups": groups, "enabled_count": sum(card["enabled"] for card in cards),
        "total_problems": sum(card["report"]["problems"] for card in cards if card["report"]),
        "total_queued": sum(card["queued"] for card in cards), "now": now}
