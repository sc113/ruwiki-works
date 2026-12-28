"""Regression checks for the data read on navigation and live updates."""
from unittest.mock import patch

import pytest
from sqlalchemy import event, insert

from toolforge_app.health import system_status
from toolforge_app.overview import task_card
from toolforge_app.processors.daily import report
from toolforge_app.storage import Store, dump, state
from toolforge_app.task_snapshot import TaskSnapshot
from toolforge_app.web import create_app
from test_article_retry import enqueue, prepare


def test_single_task_does_not_read_other_reports_or_hidden_history(settings, store):
    client = create_app(settings, store).test_client()
    with patch.object(store, 'checked_articles', side_effect=AssertionError), \
            patch.object(store, 'all_pages', side_effect=AssertionError), \
            patch.object(store, 'list_runs', wraps=store.list_runs) as history:
        for path in ('/processors/maintenance', '/tasks/maintenance-dates/status-fragment'):
            assert client.get(path).status_code == 200
        history.assert_not_called()
        assert client.get('/processors/maintenance?view=logs').status_code == 200
        history.assert_called_once_with(26, offset=0, processor='maintenance-dates', details=False)


def test_status_and_cards_share_batched_reads(settings, store):
    client = create_app(settings, store).test_client()
    with patch.object(store, 'all_pages', side_effect=AssertionError):
        assert client.get('/').status_code == 200
    queries = []

    @event.listens_for(store.engine, 'before_cursor_execute')
    def count_reads(conn, cursor, statement, params, context, many):
        if statement.startswith('SELECT'):
            queries.append(statement)

    for path, budget in (('/system/status-fragment', 6), ('/processors/maintenance', 16),
                         ('/', 40), ('/runs/recent-fragment', 2)):
        queries.clear()
        assert client.get(path).status_code == 200
        assert len(queries) <= budget, (path, len(queries))
        assert not any('FROM article_checks' in query for query in queries)


def test_legacy_inventory_time_is_projected_until_monitor_refresh(settings, store):
    slug = 'sections-empty-to-fill'
    with store.engine.begin() as conn:
        conn.execute(insert(state).values(key=slug + ':inventory', value=dump(dict(checked_at=1))))
    assert slug in system_status(settings, store, 100000)['stale']
    store.set_state(slug + ':inventory', dict(checked_at=100000))
    assert slug not in system_status(settings, store, 100001)['stale']


@pytest.mark.parametrize('slug', ['translations-categories', 'sections-empty-to-fill'])
def test_saved_counts_follow_worker_changes_and_retries(settings, store, slug):
    prepare(store, slug)

    def counts():
        return task_card(settings, store, TaskSnapshot(store), slug, details=False)['report']

    worker = Store(settings.database_url)
    try:
        with patch.object(store, 'checked_articles', side_effect=AssertionError):
            assert counts()['to_process'] == 1
            worker.set_state(slug + ':monitor_error', {'code': 'network'})
            assert counts()['monitor_error']['code'] == 'network'
        job = enqueue(worker, slug)
        assert counts()['to_process'] == 2
        worker.acknowledge(job)
        assert counts()['to_process'] == 1
        worker.record_article_checks(slug, [dict(title='Новая', outcome='edited', checked_at=100)])
        assert counts()['to_process'] == 0
        worker.reset_article_checks(slug, job)
        assert counts()['to_process'] == 3
        changed = ({'target_categories': ['Категория:Другая']} if slug.startswith('translations')
                   else {'source_template': 'Другой'})
        worker.patch_state(slug + ':config', changed)
        assert counts()['to_process'] is None
    finally:
        worker.engine.dispose()


def test_concurrent_update_during_calculation_cannot_publish_stale_counts(settings, store):
    slug = 'translations-talk'
    prepare(store, slug)
    read = store.checked_articles

    def update_during_read(processor):
        rows = read(processor)
        store.record_article_checks(processor, [dict(title='Новая', outcome='edited', checked_at=100)])
        return rows

    with patch.object(store, 'checked_articles', side_effect=update_during_read):
        assert report(store, slug)['to_process'] == 1
    card = task_card(settings, store, TaskSnapshot(store), slug, details=False)
    assert card['report']['to_process'] == 0
