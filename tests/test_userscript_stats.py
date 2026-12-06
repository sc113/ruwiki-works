import time
from datetime import datetime

import pytest

from toolforge_app.processors.userscript_stats import DETAILS_PAGE, REPORT_PAGES, SUMMARY_PAGE, TASK_SLUG
from toolforge_app.processors.userscript_stats.service import UserscriptStatsWorker
from toolforge_app.schedules import get_schedule, next_task_time, previous_task_time, save_schedule
from toolforge_app.web import create_app
from toolforge_app.wiki import Revision, WikiClient, WikiError

REPORT = '{|class="standard sortable"\n|-\n|Результат\n|}'


class ReportWiki:
    def __init__(self):
        self.bases = {title: Revision(title, 10, time.time(), "Старый отчёт") for title in REPORT_PAGES}
        self.edits = []
        self.failure = None

    def revisions(self, titles, content=False):
        assert content and tuple(titles) == REPORT_PAGES
        return [self.bases[title] for title in titles]

    def edit_userscript_report(self, base, text, summary):
        assert base == self.bases[base.title]
        if base.title == self.failure:
            raise WikiError("editconflict")
        self.edits.append((base.title, text))
        return 11


def test_monthly_deadline_and_editable_schedule(settings, store):
    moscow = settings.zone
    day = datetime(2026, 12, 31, 23, 59, tzinfo=moscow).timestamp()
    december = datetime(2026, 12, 1, 6, tzinfo=moscow).timestamp()
    january = datetime(2027, 1, 1, 6, tzinfo=moscow).timestamp()
    worker = UserscriptStatsWorker(settings, store)
    worker.schedule(day)
    worker.schedule(day)
    job, = store.queue(TASK_SLUG)
    assert job['kind'] == 'monthly'
    assert job['due_at'] == next_task_time(settings, store, TASK_SLUG, day) == january
    assert previous_task_time(settings, store, TASK_SLUG, day) == december
    assert previous_task_time(settings, store, TASK_SLUG, january) == january
    assert get_schedule(settings, store, TASK_SLUG) == {'run_time': '06:00'}
    save_schedule(settings, store, TASK_SLUG, {'run_time': '08:30'}, 'admin')
    assert not store.queue(TASK_SLUG)
    worker.schedule(day)
    assert store.queue(TASK_SLUG)[0]['due_at'] == datetime(2027, 1, 1, 8, 30, tzinfo=moscow).timestamp()


@pytest.mark.parametrize(
    'scenario, status, edited, proposed',
    [
        ('preview', 'success', [], 2),
        ('publish', 'success', [DETAILS_PAGE, SUMMARY_PAGE], 0),
        ('changed', 'failed', [], 0),
        ('empty', 'failed', [], 0),
        ('partial', 'failed', [DETAILS_PAGE], 0),
    ],
)
def test_both_reports_are_validated_before_the_first_write(settings, store, scenario, status, edited, proposed):
    settings.wiki_write = True
    store.set_state(TASK_SLUG + ':config', {'autosave': scenario != 'preview'})
    store.request_run(TASK_SLUG, 'admin', kind='full')
    wiki = ReportWiki()
    worker = UserscriptStatsWorker(settings, store, wiki)

    def collect():
        texts = dict.fromkeys(REPORT_PAGES, REPORT)
        if scenario == 'changed':
            wiki.bases[SUMMARY_PAGE] = Revision(SUMMARY_PAGE, 11, time.time(), 'Новая версия')
        elif scenario == 'empty':
            texts[DETAILS_PAGE] = 'Неполный отчёт'
        elif scenario == 'partial':
            wiki.failure = SUMMARY_PAGE
        return texts

    worker.collect = collect
    worker.tick()
    run, = store.list_runs(5, processor=TASK_SLUG)
    import json
    summary = json.loads(run['summary'])
    assert run['status'] == status
    assert wiki.edits == [(page, REPORT) for page in edited]
    assert (summary['changed'], summary['proposed']) == (len(edited), proposed)
    assert not any(job['kind'] == 'full' for job in store.queue(TASK_SLUG))


def test_edit_is_limited_to_existing_report_pages(settings, store):
    wiki = WikiClient(settings, store)
    with pytest.raises(WikiError, match='outside-scope'):
        wiki.edit_userscript_report(Revision('Википедия:Другая страница', 10), REPORT, 'comment')
    with pytest.raises(WikiError, match='missingtitle'):
        wiki.edit_userscript_report(Revision(SUMMARY_PAGE, missing=True), REPORT, 'comment')


def test_report_page_reuses_dashboard_controls_without_inventory(settings, store):
    client = create_app(settings, store).test_client()
    path = '/processors/userscript-stats'
    public = client.get(path).get_data(as_text=True)
    assert 'Статистика скриптов' in public
    assert 'Сводка использования' in public and '/details' in public
    assert 'Первого числа' in public and '06:00 МСК' in public
    assert 'Проверка категорий' not in public
    assert 'Автопубликация отчётов' not in public
    assert client.get(path + '?view=logs').status_code == 200
    with client.session_transaction() as session:
        session.update(username=settings.admin_username, csrf='test')
    admin = client.get(path).get_data(as_text=True)
    assert 'Автопубликация отчётов' in admin and 'Проверить сейчас' in admin
    assert 'Обновить счётчики' not in admin
    assert client.post('/admin/tasks/userscript-stats/refresh', data={'csrf': 'test'}).status_code == 404
