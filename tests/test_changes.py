import time
from unittest.mock import Mock

from toolforge_app.wiki import Revision, WikiError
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
    now = time.time()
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
