import os
import signal
import time
from unittest.mock import Mock, patch

import pytest
from sqlalchemy import event

from toolforge_app import map_worker, probe
from toolforge_app.dispatcher import Dispatcher, Monitor
from toolforge_app.processors import TASKS
from toolforge_app.storage import Store


def idle(settings, store):
    now = time.time()
    store.set_state('live_sync_initialized', True)
    store.set_state('monitor_heartbeat', now)
    dispatcher = Dispatcher(settings, store)
    dispatcher.tick(now)
    return dispatcher, now


def test_idle_dispatcher_still_repairs_queue_and_orphan_runs(settings, store):
    dispatcher, now = idle(settings, store)
    task = dispatcher.maintenance[0]
    with patch.object(task, 'tick') as tick, patch.object(task, 'schedule', wraps=task.schedule) as schedule:
        dispatcher.tick(now)
        tick.assert_not_called()
        schedule.assert_not_called()
        store.acknowledge(store.queue(task.slug)[0])
        dispatcher.tick(now)
        schedule.assert_called_once()
        assert len(store.queue(task.slug)) == 1
    run = store.start_run('full', processor=task.slug)
    dispatcher.tick(now)
    assert store.run(run)['status'] == 'interrupted'
    assert not store.running_processors()


def test_manual_launch_does_not_wait_for_maintenance(settings, store):
    dispatcher, _ = idle(settings, store)
    task = dispatcher.maintenance[0]
    store.set_state('service:executor', dict(enabled=False, at=time.time() - 1))
    store.request_run(task.slug, 'admin')
    with patch.object(task, 'execute') as execute:
        dispatcher.tick()
        execute.assert_called_once()


def test_inventory_does_not_read_full_lists_until_needed(settings, store, monkeypatch):
    now = int(time.time() // 60) * 60
    clock = Mock()
    clock.time.return_value = now
    monkeypatch.setattr('toolforge_app.dispatcher.time', clock)
    monitor = Monitor(settings, store)
    for task in TASKS:
        store.set_state(task.slug + ':monitor_attempt', dict(at=now))
    for group in (monitor.inventory, monitor.translations, monitor.sections, monitor.categories, monitor.projects):
        group.tick = Mock()
    monitor._scan()
    monitor._scan()
    monitor.inventory.tick.assert_called_once()
    slug = 'maintenance-dates'
    store.set_state(slug + ':config', dict(search_minutes=1))
    monitor._scan()
    assert monitor.inventory.tick.call_count == 2
    store.set_state(slug + ':monitor_attempt', dict(at=now - 50))
    clock.time.return_value = now + 9
    monitor._scan()
    assert monitor.inventory.tick.call_count == 2
    clock.time.return_value = now + 10
    monitor._scan()
    assert monitor.inventory.tick.call_count == 3
    store.enqueue('refresh', 'refresh', now, title='projects', processor='projects-monitor')
    monitor._scan()
    assert monitor.projects.tick.call_count == 2
    monitor.sections.tick.assert_called_once()


def test_manual_change_poll_and_minute_boundary(settings, store, monkeypatch):
    clock = Mock()
    monkeypatch.setattr('toolforge_app.dispatcher.time', clock)
    monitor = Monitor(settings, store)
    monitor.obkat.watch = Mock(return_value=True)
    store.set_state('changes:status', dict(stopped=False))
    clock.time.return_value = 55
    monitor._watch_changes()
    monitor._watch_changes()
    monitor.obkat.watch.assert_called_once()
    store.set_state('changes:request', 'manual')
    monitor._watch_changes()
    assert monitor.obkat.watch.call_count == 2
    store.set_state('changes:status', dict(stopped=False, request='manual'))
    clock.time.return_value = 60
    monitor._watch_changes()
    assert monitor.obkat.watch.call_count == 3


def test_local_probe_only_after_committed_heartbeat(settings, monkeypatch, tmp_path):
    monkeypatch.setattr(probe, 'gettempdir', lambda: str(tmp_path))
    store = Store(settings.database_url, probe_component='monitor')
    try:
        store.set_state('executor_heartbeat', time.time())
        assert not probe.alive('executor') and not probe.alive('monitor')
        store.set_state('monitor_heartbeat', time.time())
        assert probe.alive('monitor')
        old = time.time() - probe.MAX_AGE
        os.utime(probe.heartbeat_path('monitor'), (old, old))
        assert not probe.alive('monitor')

        @event.listens_for(store.engine, 'commit')
        def fail(conn):
            raise RuntimeError('No commit')

        with pytest.raises(RuntimeError, match='No commit'):
            store.set_state('monitor_heartbeat', time.time())
        assert not probe.alive('monitor')
    finally:
        store.engine.dispose()


def test_map_worker_exits_on_termination_without_another_tick(settings):
    with (patch('toolforge_app.runtime.signal.signal') as register,
          patch.object(map_worker.Settings, 'from_env', return_value=settings),
          patch.object(map_worker, 'Store'), patch.object(map_worker, 'tick') as tick):
        tick.side_effect = lambda *_: register.call_args.args[1](signal.SIGTERM, None)
        map_worker.main()
    assert register.call_args.args[0] == signal.SIGTERM
    tick.assert_called_once()
