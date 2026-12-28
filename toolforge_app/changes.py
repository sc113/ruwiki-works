"""Общий опрос изменений обсуждений категорий и страниц карты."""
from datetime import datetime

from .processors.obkat.report import title_month
from .runtime import service_enabled
from .schedules import get_schedule, next_change_poll, search_interval
from .wiki import WikiError, timestamp

OVERLAP = 90
MAX_WINDOW = 3600
MAX_PENDING = 20000


def read_changes(wiki, start, end):
    """Запросить все порции фиксированного интервала, включая журналы перемещений."""
    params = dict(action='query', list='recentchanges', rcnamespace='4|104',
                  rctype='edit|new|log', rcprop='title|ids|timestamp|loginfo',
                  rcdir='newer', rcstart=timestamp(start), rcend=timestamp(end), rclimit='max')
    while True:
        result = wiki.request(params)
        events = result.get('query', {}).get('recentchanges')
        if not isinstance(events, list):
            raise WikiError('incomplete-changes')
        yield from events
        if 'continue' not in result:
            break
        params.update(result['continue'])


def check_changes(worker, now, stopped, retry):
    """Один таймер для обеих подписок и внеочередных проверок."""
    status = worker.store.get_state("changes:status", {})
    request_id = worker.store.get_state("changes:request")
    interval = search_interval(worker.settings, worker.store, "obkat")
    last = status.get("through")
    if (last and now < next_change_poll(last, interval) and request_id == status.get("request")
            and stopped == status.get("stopped") and not retry):
        return False
    poll_changes(worker, now, stopped, request_id)
    return True


def poll_changes(worker, now, stopped, request_id):
    store = worker.store
    status = store.get_state('changes:status', {})
    previous = status.get('through', 0)
    catch_up = not previous or now - previous > MAX_WINDOW
    start = now - MAX_WINDOW if catch_up else previous - OVERLAP
    pending = store.get_state('changes:pending', {})
    acknowledged = store.get_state('rulesmap:status', {}).get('ack', 0)
    pending = {key: value for key, value in pending.items() if value > acknowledged}
    latest = status.get('latest', 0)
    months = set()
    seen = set()
    current = datetime.fromtimestamp(now, worker.settings.zone).strftime('%Y-%m')

    def route_month(title):
        month = title_month(title)
        if month and worker.settings.start_month <= month <= current:
            months.add(title)

    for event in read_changes(worker.feed, start, now):
        event_id = event['rcid']
        if event_id in seen:
            continue
        seen.add(event_id)
        latest = max(latest, event_id)
        title = event.get('title', '')
        route_month(title)
        if event.get('logtype') == 'move':
            route_month((event.get('logparams') or {}).get('target_title', ''))
        # Утренний сборщик сам проверяет принадлежность к карте. Тексты и имена участников не нужны.
        page_id = event.get('pageid')
        if page_id and event_id > acknowledged and not title_month(title):
            key = str(page_id)
            pending[key] = max(pending.get(key, 0), event_id)

    if not stopped:
        if catch_up or status.get('stopped') or now - store.get_state('last_reconcile', 0) >= 86400:
            worker.reconcile(now)
        elif months:
            worker.reconcile(now, sorted(months))
        store.set_state('last_poll', now)
    # При длительном простое сборщика объём ограничен. Полная сверка выполняется каждые сутки.
    if len(pending) > MAX_PENDING:
        pending = dict(sorted(pending.items(), key=lambda pair: pair[1])[-MAX_PENDING:])
    store.set_state('changes:pending', pending)
    store.set_state('changes:status', dict(through=now, latest=latest, request=request_id,
        events=len(seen), months=len(months), pending=len(pending), stopped=stopped))


def overview(settings, store):
    status = store.get_state('changes:status', {})
    schedule = get_schedule(settings, store, 'obkat')
    return dict(status=status, schedule=schedule, enabled=service_enabled(store, 'monitor'),
                requested=store.get_state('changes:request') != status.get('request'),
                retry=store.get_state('obkat:observer_retry'), rulesmap=store.get_state('rulesmap:status', {}),
                map_time=get_schedule(settings, store, 'rulesmap')['run_time'],
                map_paused=store.control('rulesmap')['mode'] != 'active')
