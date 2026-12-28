import time
from datetime import datetime
from unittest.mock import Mock

import pytest

from toolforge_app.dispatcher import Monitor
from toolforge_app.health import system_status
from toolforge_app.schedules import get_schedule, next_change_poll
from toolforge_app.web import create_app
from toolforge_app.wiki import Revision, WikiError, timestamp
from toolforge_app.worker import Worker


def response(*events, more=False):
    data = {'query': {'recentchanges': list(events)}}
    if more:
        data['continue'] = {'continue': '-||', 'rccontinue': 'next'}
    return data


def observer(settings, store, wiki, now):
    worker = Worker(settings, store, wiki, shared_monitor=True)
    worker.feed.request = Mock()
    store.set_state('last_reconcile', now - 1000)
    store.set_state('changes:status', dict(through=now - 301, stopped=False))
    return worker


def test_feed_routes_changes_across_batches(settings, store, wiki):
    now = datetime.now(settings.zone).replace(day=1, hour=4, minute=15, second=0, microsecond=0).timestamp()
    worker = observer(settings, store, wiki, now)
    wiki.data[wiki.title] = Revision(wiki.title, 15, now - 60)
    wiki.revisions = Mock(wraps=wiki.revisions)
    edit = dict(title=wiki.title, pageid=8, rcid=101)
    worker.feed.request.side_effect = [
        response(edit, dict(title='Википедия:Правило', pageid=9, rcid=102), more=True),
        response(edit, dict(title='Википедия:Правило', pageid=9, rcid=103),
                 dict(title='Проект:Кино/Пример', pageid=10, rcid=104))]
    assert worker.watch(now)
    assert worker.feed.request.call_count == 2
    assert worker.feed.request.call_args.args[0]['rccontinue'] == 'next'
    assert worker.feed.request.call_args.args[0]['rcnamespace'] == '4|104'
    wiki.revisions.assert_called_once_with([wiki.title])
    assert store.get_state('changes:pending') == {'9': 103, '10': 104}
    assert store.get_state('changes:status')['events'] == 4
    assert len(store.queue()) == 1
    assert store.queue()[0]['due_at'] == now - 60 + 900
    assert store.get_state('last_reconcile') == now - 1000
    assert worker.watch(now + 1)
    assert worker.feed.request.call_count == 2
    store.set_state('rulesmap:status', {'ack': 103})
    wiki.data[wiki.title] = Revision(wiki.title, 16, now + 90)
    worker.feed.request.side_effect = [response(dict(edit, rcid=105))]
    assert worker.watch(now + 301)
    assert len(store.queue()) == 1 and store.queue()[0]['due_at'] == now + 90 + 900
    assert store.get_state('changes:pending') == {'10': 104}
    assert not wiki.edits


def test_shared_poll_keeps_clock_boundaries_after_manual_check_and_restart(settings, store, wiki):
    due = datetime(2026, 12, 28, 4, 15, tzinfo=settings.zone).timestamp()
    worker = observer(settings, store, wiki, due)
    worker.feed.request.return_value = response()
    store.set_state('changes:status', dict(through=due - 162, stopped=False))
    assert worker.watch(due - 1)
    worker.feed.request.assert_not_called()
    assert worker.watch(due)
    assert worker.feed.request.call_args.args[0]['rcend'] == timestamp(due)
    assert worker.watch(due + 5)
    worker.feed.request.assert_called_once()

    store.set_state('changes:request', 'manual')
    assert worker.watch(due + 137)
    assert store.get_state('last_poll') == due + 137
    restarted = Worker(settings, store, wiki, shared_monitor=True)
    restarted.feed.request = Mock(return_value=response())
    assert restarted.watch(due + 299.9)
    restarted.feed.request.assert_not_called()
    assert restarted.watch(due + 300)
    restarted.feed.request.assert_called_once()
    assert restarted.feed.request.call_args.args[0]['rcstart'] == timestamp(due + 137 - 90)
    assert store.get_state('last_poll') == due + 300


def test_delayed_poll_catches_up_once_and_uses_changed_interval(settings, store, wiki):
    due = datetime(2026, 12, 28, 4, 15, tzinfo=settings.zone).timestamp()
    worker = observer(settings, store, wiki, due)
    worker.feed.request.return_value = response()
    assert worker.watch(due + 310)
    assert worker.watch(due + 315)
    worker.feed.request.assert_called_once()
    assert store.get_state('changes:status')['through'] == due + 310
    store.patch_state('obkat:config', {'search_minutes': 15})
    assert worker.watch(due + 899)
    worker.feed.request.assert_called_once()
    assert worker.watch(due + 900)
    assert worker.feed.request.call_count == 2
    assert store.get_state('last_poll') == due + 900


def test_poll_boundaries_follow_moscow_clock(settings):
    midnight = datetime(2026, 12, 28, tzinfo=settings.zone).timestamp()
    for interval in (60, 300, 6 * 3600, 7 * 86400):
        assert next_change_poll(midnight - .1, interval) == midnight
        assert next_change_poll(midnight, interval) == midnight + interval


def test_change_monitor_wakes_at_second_zero(monkeypatch):
    clock = Mock()
    clock.time.return_value = 59.75
    clock.sleep.side_effect = StopIteration
    monkeypatch.setattr('toolforge_app.dispatcher.time', clock)
    with pytest.raises(StopIteration):
        Monitor._repeat(Mock(), align=True)
    clock.sleep.assert_called_once_with(.25)


def test_failure_does_not_skip_a_batch(settings, store, wiki):
    now = time.time()
    worker = observer(settings, store, wiki, now)
    worker.feed.request.side_effect = [response(dict(pageid=3, rcid=44, title='Проект:Тест'), more=True),
                                       WikiError('network')]
    assert not worker.watch(now)
    assert store.get_state('changes:status')['through'] == now - 301
    assert not store.get_state('changes:pending')
    assert not worker.watch(now + 1)
    worker.feed.request.side_effect = [response(dict(pageid=3, rcid=44, title='Проект:Тест'))]
    assert worker.watch(now + 60)
    assert store.get_state('changes:pending') == {'3': 44}


def test_restart_and_move_use_latest_revision(settings, store, wiki):
    now = time.time()
    worker = observer(settings, store, wiki, now)
    store.set_state('changes:status', {'through': now - 86400, 'stopped': False})
    worker.feed.request.return_value = response()
    assert worker.watch(now)
    assert store.get_state('last_reconcile') == now
    job, = store.queue()
    store.acknowledge(job)
    store.save_page(wiki.title, month=settings.start_month, revision=10, origin='wiki')
    worker.feed.request.return_value = response(dict(rcid=55, pageid=8, title=wiki.title))
    assert worker.watch(now + 301) and not store.queue()
    wiki.data[wiki.title] = Revision(wiki.title, 20, now + 500)
    worker.feed.request.return_value = response(dict(rcid=56, pageid=9, title='Википедия:Тест',
        logtype='move', logparams={'target_title': wiki.title}))
    assert worker.watch(now + 602)
    assert store.queue()[0]['revision'] == 20
    assert store.queue()[0]['due_at'] == now + 500 + 900


def test_executor_leaves_active_monitor_in_charge(settings, store, wiki):
    now = time.time()
    worker = observer(settings, store, wiki, now)
    store.set_state('monitor_heartbeat', now - 1)
    store.set_state('live_sync_initialized', True)
    assert worker.tick(now)
    worker.feed.request.assert_not_called()
    worker.feed.request.return_value = response()
    assert worker.tick(now + 301)
    worker.feed.request.assert_called_once()


def test_pausing_obkat_keeps_map_and_resuming_reconciles(settings, store, wiki):
    now = time.time()
    worker = observer(settings, store, wiki, now)
    store.set_state('control:obkat', dict(mode='stopped'))
    worker.feed.request.side_effect = [response(dict(rcid=1, title=wiki.title, pageid=1),
                                              dict(rcid=2, title='Википедия:А', pageid=2)), response()]
    assert worker.watch(now)
    assert store.get_state('changes:pending') == {'2': 2}
    assert not store.queue()
    store.set_state('control:obkat', dict(mode='active'))
    assert worker.watch(now + 5)
    assert store.get_state('last_reconcile') == now + 5
    assert store.queue()[0]['title'] == wiki.title


def test_monitor_admin_and_manual_check(settings, store, wiki):
    client = create_app(settings, store).test_client()
    url = '/admin/changes'
    assert client.post(url, data={'action': 'check'}).status_code in (400, 403)
    with client.session_transaction() as session:
        session.update(username='admin', csrf='valid')
    assert client.post(url, data={'action': 'check'}).status_code in (400, 403)
    form = {'csrf': 'valid', 'action': 'save'}
    assert client.post(url, data=dict(form, search_minutes='9')).status_code == 302
    assert client.post(url, data=dict(form, search_minutes='0')).status_code == 302
    schedule = get_schedule(settings, store, 'obkat')
    assert schedule['search_minutes'] == 9 and schedule['quiet_minutes'] == 15
    assert client.post(url, data=dict(form, action='check')).status_code == 302
    assert store.get_state('changes:request')
    now = time.time()
    worker = observer(settings, store, wiki, now)
    worker.feed.request.return_value = response()
    assert worker.watch(now)
    worker.feed.request.assert_called_once()
    assert store.get_state('changes:status')['request'] == store.get_state('changes:request')
    for path in ('/admin', '/admin/status-fragment'):
        html = client.get(path).get_data(as_text=True)
        assert 'Общий монитор изменений' in html and '09:00 МСК' in html
        assert datetime.fromtimestamp(now, settings.zone).strftime('%d.%m.%Y, %H:%M:%S') in html
    assert not store.get_state('rulesmap:status')


def test_map_alert_and_monitor_switch(settings, store):
    now = time.time()
    def active_alert():
        system_status(settings, store, now=now)
        return any(row['active_key'] == 'rulesmap:update' for row in store.list_notifications())
    store.set_state('rulesmap:status', dict(stage='error'))
    assert active_alert()
    store.set_state('rulesmap:status', dict(stage='ok', last_ok=now))
    assert not active_alert()
    store.set_state('rulesmap:status', dict(stage='ok', last_ok=now - 27 * 3600))
    assert active_alert()
    store.set_state('service:monitor', dict(enabled=False))
    assert not active_alert()
    client = create_app(settings, store).test_client()
    with client.session_transaction() as session:
        session.update(username='admin', csrf='valid')
    assert client.post('/admin/changes', data=dict(csrf='valid', action='check')).status_code == 409
    assert not store.get_state('changes:request')
