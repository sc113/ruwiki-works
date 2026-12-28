"""Short-lived view of task state shared by the cards and the status bar."""
from functools import cached_property

from .processors import TASKS


def _state_keys():
    keys = {
        'executor_heartbeat', 'monitor_heartbeat', 'service:monitor', 'service:executor',
        'service:writes', 'last_poll', 'last_month_end', 'wiki:api_backoff', 'obkat:observer_retry',
        'storage:maintenance_error', 'storage:maintenance', 'rulesmap:status', 'control:rulesmap',
        'process:restart',
    }
    for task in TASKS:
        slug = task.slug
        prefix = '' if slug == 'obkat' else slug + ':'
        keys.add('control:' + slug)
        keys.update(prefix + field for field in ('worker_heartbeat', 'worker_error', 'monitor_error'))
        keys.update(slug + ':' + field for field in (
            'config', 'sections', 'schedule_started_at', 'schedule_updated', 'observation_started_at',
            'inventory_checked', 'report_version', 'report_counts'))
    return keys


STATE_KEYS = _state_keys()


class TaskSnapshot:
    def __init__(self, store):
        self.store = store
        self.state = store.get_states(STATE_KEYS)
        self.latest = {}
        self.imports = {}
        for row in store.latest_runs():
            target = self.imports if row['kind'] == 'import' else self.latest
            target[row['processor']] = row
        self.running = [row for row in self.latest.values() if row['status'] == 'running']

    def get_state(self, key, default=None):
        if key not in STATE_KEYS:
            return self.store.get_state(key, default)
        return self.state.get(key, default)

    def control(self, slug):
        return self.get_state('control:' + slug, {'mode': 'active', 'generation': 0, 'at': None, 'by': ''})

    @cached_property
    def check_times(self):
        times = {task.slug: self.get_state(task.slug + ':inventory_checked')
                 for task in TASKS if task.slug != 'obkat' and task.search_minutes is not None}
        missing = [slug for slug, at in times.items() if at is None]
        if missing:
            times.update(self.store.inventory_times(missing))
        return times

    @cached_property
    def jobs(self):
        return self.store.queue(None)

    @cached_property
    def requests(self):
        return self.store.pending_run_requests()
