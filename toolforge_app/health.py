"""Shared service state and durable incident notifications from trusted evidence."""
import time

from .processors import TASKS
from .schedules import get_schedule, previous_task_time
from .runtime import service_enabled
from .task_snapshot import TaskSnapshot
from .probe import MAX_AGE


def component_health(settings, store, component, now=None):
    now = time.time() if now is None else now
    at = store.get_state(component + '_heartbeat', 0)
    return dict(name='Исполнитель' if component == 'executor' else 'Монитор', at=at,
                online=bool(at and now - at < MAX_AGE), enabled=service_enabled(store, component))


def system_status(settings, store, now=None, *, snapshot=None):
    now = time.time() if now is None else now
    snapshot = snapshot or TaskSnapshot(store)
    components = {key: component_health(settings, snapshot, key, now) for key in ('executor', 'monitor')}
    conditions, stale = {}, set()
    tasks = [task for task in TASKS if task.enabled]
    controls = {task.slug: snapshot.control(task.slug) for task in tasks}
    stopped = all(value['mode'] == 'stopped' for value in controls.values())
    paused = all(value['mode'] != 'active' for value in controls.values())
    running = []

    def alert(key, title, message, target='/runs'):
        conditions[key] = dict(title=title, message=message, target=target)

    if not stopped and any(c['enabled'] for c in components.values()):
        if not any(c['at'] for c in components.values()):
            alert('service:not-started', 'Фоновая обработка не запущена',
                  'Сайт доступен, но исполнитель и монитор ещё не сообщили о запуске.')
        else:
            for key, component in components.items():
                if component['enabled'] and not component['online']:
                    alert('service:' + key, component['name'] + ' недоступен',
                          'Нет свежего сигнала от процесса. Проверьте фоновое задание Toolforge.')
    for task in tasks:
        latest = snapshot.latest.get(task.slug)
        control = controls[task.slug]
        target = '/processors/' + task.processor + '?task=' + task.slug + '&view=problems#reports'
        if latest and latest['status'] == 'running':
            running.append(task.title)
        if latest and latest['status'] in {'failed', 'interrupted'} and not (
                control.get('action') == 'restart' and latest['started_at'] < control['at']):
            alert('run:' + task.slug, task.title + ': ' + ('ошибка' if latest['status'] == 'failed' else 'проход прерван'),
                  'Проверьте результат последнего запуска и журнал.', '/runs/' + latest['id'])
        prefix = '' if task.slug == 'obkat' else task.slug + ':'
        for suffix, label in [('worker_error', 'Ошибка обработчика'), ('monitor_error', 'Ошибка обновления данных')]:
            if snapshot.get_state(prefix + suffix) and not (suffix == 'worker_error' and latest and latest['status'] in {'failed', 'interrupted'}):
                alert(suffix + ':' + task.slug, label + ': ' + task.title,
                      'Подробности доступны в отчёте задачи и полном журнале.', target)
        if control['mode'] == 'stopped' or task.search_minutes is None:
            continue
        if task.slug == 'obkat':
            checked = snapshot.get_state('last_poll', 0)
            max_age = get_schedule(settings, snapshot, task.slug)['search_minutes'] * 60 + 300
        else:
            checked = snapshot.check_times[task.slug]
            max_age = get_schedule(settings, snapshot, task.slug)['search_minutes'] * 60 + 3600
        started = 0
        if not checked:
            # Newly enabled tasks may appear while the common monitor has been
            # running for days. Their first inventory has its own waiting period.
            key = task.slug + ':observation_started_at'
            started = snapshot.get_state(key, 0)
            if not started:
                started = snapshot.get_state(task.slug + ':schedule_started_at', 0) or now
                store.set_state(key, started)
        if components['monitor']['enabled'] and ((checked and now - checked > max_age) or (not checked and started and now - started > max_age)):
            stale.add(task.slug)
            alert('stale:' + task.slug, 'Данные устарели: ' + task.title,
                  'Счётчики или страницы не были обновлены в ожидаемый срок.', target)

    # A ready task waiting behind a running action has not missed its turn.
    if snapshot.get_state('storage:maintenance_error'):
        alert('storage:maintenance', 'Ошибка обслуживания журналов',
              'Автоматическая очистка журналов не завершилась. Проверьте настройки профиля.', '/admin#storage')
    publication = snapshot.get_state('rulesmap:status', {})
    if components['monitor']['enabled'] and snapshot.control('rulesmap')['mode'] == 'active' and (publication.get('stage') == 'error' or
            (publication.get('last_ok') and now - publication['last_ok'] > 26 * 3600)):
        alert('rulesmap:update', 'Карта правил не обновилась',
              'Проверьте состояние сборки и время последней публикации.', '/admin#changes')
    usage = snapshot.get_state('storage:maintenance', {})
    if usage.get('database_bytes', 0) >= 5 * 1024 ** 3:
        alert('storage:size', 'База данных выросла до 5 ГиБ',
              'Проверьте объём журналов и отчётов в настройках профиля.', '/admin#storage')

    if not running and components['executor']['enabled']:
        for task in tasks:
            if not {'daily', 'weekly', 'monthly'} & set(task.schedules) or controls[task.slug]['mode'] != 'active':
                continue
            baseline = max(snapshot.get_state(task.slug + ':schedule_started_at', 0),
                           controls[task.slug].get('at') or 0,
                           snapshot.get_state(task.slug + ':schedule_updated', {}).get('at', 0))
            if not baseline:
                continue
            deadline = previous_task_time(settings, snapshot, task.slug, now)
            latest = snapshot.latest.get(task.slug)
            recent = latest and latest['started_at'] >= deadline
            if deadline >= baseline and now - deadline > 900 and not recent:
                alert('missed:' + task.slug, 'Пропущен запуск: ' + task.title,
                      'После запланированного времени прошло больше 15 минут; обработка не началась.', '/runs?task=' + task.slug)

    executor, monitor = components['executor'], components['monitor']
    if stopped:
        status, label = 'stopped', 'Бот остановлен'
    elif running:
        status, label = 'running', 'В работе'
    elif not executor['enabled']:
        status, label = 'paused', 'Обработка выключена'
    elif paused:
        status, label = 'paused', 'Обработка приостановлена'
    elif not executor['online']:
        status, label = 'offline', 'Нет связи с обработчиком' if executor['at'] else 'Обработка не запущена'
    elif not monitor['enabled']:
        status, label = 'warning', 'Работает · поиск выключен'
    elif not monitor['online']:
        status, label = 'warning', 'Работает · наблюдение недоступно'
    elif conditions:
        status, label = 'warning', 'Работает · требуется внимание'
    else:
        status, label = 'success', 'Бот работает'
    store.sync_notifications(conditions, now)
    return dict(status=status, label=label, running=running, components=components,
                active_alerts=len(conditions), unread=store.unread_notifications(), stale=stale, now=now)
