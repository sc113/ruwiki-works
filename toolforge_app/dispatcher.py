"""Serial executor and independent read-only observation of deadlines."""
import time
from threading import Thread

from .worker import Worker
from .processors.maintenance import TASK_SLUGS
from .processors.maintenance.service import InventoryMonitor, MaintenanceWorker
from .processors.translations import TASK_SLUGS as TRANSLATION_TASKS
from .processors.translations.service import TranslationWorker, TranslationMonitor
from .processors.sections import TASK_SLUGS as SECTION_TASKS
from .processors.sections.service import SectionWorker, SectionMonitor
from .processors.categories import TASK_SLUGS as CATEGORY_TASKS
from .processors.categories.service import CategoryWorker, CategoryMonitor
from .processors.projects.service import ProjectWorker, ProjectMonitor
from .processors.userscript_stats.service import UserscriptStatsWorker
from .health import system_status
from .runtime import ObservationPaused, service_enabled, shutdown_event
from .execution import ready_jobs
from .processors import get_task
from .probe import MAX_AGE


def schedule_missing(workers, queue, now):
    """Заполнить пропуски расписания, не перечитывая настройки уже поставленных задач."""
    scheduled = {(job["processor"], job["kind"]) for job in queue}
    for worker in workers:
        if any((worker.slug, kind) not in scheduled for kind in get_task(worker.slug).schedules):
            worker.schedule(now)


class Dispatcher:
    def __init__(self, settings, store, *, obkat=None, maintenance=None, translations=None, sections=None, categories=None, projects=None, userscript_stats=None):
        self.settings, self.store = settings, store
        self.obkat = obkat or Worker(settings, store, shared_monitor=True)
        self.maintenance = maintenance if maintenance is not None else [MaintenanceWorker(settings, store, slug) for slug in TASK_SLUGS]
        self.translations = translations if translations is not None else [TranslationWorker(settings, store, slug) for slug in TRANSLATION_TASKS]
        self.sections = sections if sections is not None else [SectionWorker(settings, store, slug) for slug in SECTION_TASKS]
        self.categories = categories if categories is not None else [CategoryWorker(settings, store, slug) for slug in CATEGORY_TASKS]
        self.projects = projects if projects is not None else [ProjectWorker(settings, store)]
        self.userscript_stats = userscript_stats if userscript_stats is not None else [UserscriptStatsWorker(settings, store)]
        self.last_check = None

    def tick(self, now=None):
        now = time.time() if now is None else now
        with self.store.worker_lease(processor="dispatcher") as renew:
            if not renew:
                return False
            self.store.set_state('executor_heartbeat', time.time())
            periodic = self.last_check != int(now // 60)
            if periodic:
                from .log_storage import maintenance_tick
                maintenance_tick(self.settings, self.store, now)
                self.last_check = int(now // 60)
            queue = self.store.queue(None)
            due = ready_jobs(self.store, now) if any(job['due_at'] <= now for job in queue) else []
            automatic = service_enabled(self.store, 'executor')
            if not automatic and not due:
                if periodic:
                    system_status(self.settings, self.store)
                return True

            def heartbeat():
                renew()
                self.store.set_state('executor_heartbeat', time.time())

            # Queue all scheduled actions before beginning the first one.
            scheduled_workers = [*self.maintenance, *self.translations, *self.sections,
                                 *self.categories, *self.projects, *self.userscript_stats]
            schedule_missing(scheduled_workers, queue, now)
            # Прерванный проход требует восстановления даже при пустой очереди.
            active = self.store.running_processors()
            wanted = active | {job['processor'] for job in due}
            workers = [worker for worker in scheduled_workers if worker.slug in wanted]
            state = self.store.get_states(('live_sync_initialized', 'monitor_heartbeat'))
            if ('obkat' in wanted or periodic or not state.get('live_sync_initialized')
                    or now - state.get('monitor_heartbeat', 0) >= MAX_AGE):
                workers.insert(0, self.obkat)
            if not workers:
                return True
            if due:
                requested = self.store.pending_run_requests()
                manual_order = {job['processor']: index for index, job in reversed(list(enumerate(due)))
                                if job['key'] in requested}
                workers.sort(key=lambda worker: manual_order.get('obkat' if worker is self.obkat else worker.slug, 1000))
            for worker in workers:
                if not service_enabled(self.store, 'executor'):
                    pending = ready_jobs(self.store)
                    if not pending:
                        break
                    slug = 'obkat' if worker is self.obkat else worker.slug
                    if not any(job['processor'] == slug for job in pending):
                        continue
                renew()
                previous_renew = worker.outer_renew
                worker.outer_renew = heartbeat
                try:
                    worker.tick()
                except Exception:
                    key = "worker_error" if worker is self.obkat else worker.slug + ":worker_error"
                    self.store.set_state(key, {"code": "internal", "at": time.time()})
                    import traceback
                    traceback.print_exc()
                finally:
                    worker.outer_renew = previous_renew
            self.store.set_state("executor_heartbeat", time.time())
            system_status(self.settings, self.store)
            return True

    def forever(self):
        stopping = shutdown_event()
        while not stopping.is_set():
            try:
                self.tick()
            except Exception:
                import traceback
                traceback.print_exc()
            stopping.wait(5)


class Monitor:
    def __init__(self, settings, store):
        self.settings, self.store = settings, store
        self.obkat = Worker(settings, store, shared_monitor=True)
        self.obkat.outer_renew = self._heartbeat
        self.inventory = InventoryMonitor(settings, store)
        self.translations = TranslationMonitor(settings, store)
        self.sections = SectionMonitor(settings, store)
        self.categories = CategoryMonitor(settings, store)
        self.projects = ProjectMonitor(settings, store)
        self.last_scan = None
        self.last_watch = None
        self.last_config = {}
        self.schedulers = ([MaintenanceWorker(settings, store, slug) for slug in TASK_SLUGS]
                           + [TranslationWorker(settings, store, slug) for slug in TRANSLATION_TASKS]
                           + [SectionWorker(settings, store, slug) for slug in SECTION_TASKS]
                           + [CategoryWorker(settings, store, slug) for slug in CATEGORY_TASKS]
                           + [ProjectWorker(settings, store), UserscriptStatsWorker(settings, store)])

    def tick(self):
        self._watch_changes()
        self._scan()

    def _heartbeat(self):
        self.store.set_state('monitor_heartbeat', time.time())
        if not service_enabled(self.store, 'monitor'):
            raise ObservationPaused()

    def _watch_changes(self):
        now = time.time()
        state = self.store.get_states(('service:monitor', 'changes:request', 'changes:status', 'obkat:config',
                                       'obkat:observer_retry', 'obkat:retime_requested', 'control:obkat'))
        if not (state.get('service:monitor') or {}).get('enabled', True):
            self.last_watch = None
            return
        # Все регулярные сроки приходятся на начало минуты. Ручной запрос и повтор
        # после ошибки проверяются с прежним шагом в пять секунд.
        status = state.get('changes:status', {})
        stopped = state.get('control:obkat', {}).get('mode') == 'stopped'
        check = (int(now // 60), state.get('obkat:config'))
        if (check != self.last_watch or status.get('request') != state.get('changes:request')
                or status.get('stopped') != stopped or state.get('obkat:retime_requested')
                or state.get('obkat:observer_retry')):
            if self.obkat.watch(now):
                self.last_watch = check

    def _scan_due(self, slug, state, now):
        config = state.get(slug + ':config', {})
        control = state.get('control:' + slug)
        if self.last_config.get(slug) != (config, control):
            return True
        if slug in CATEGORY_TASKS and control and control['mode'] == 'stopped':
            return False
        attempt = state.get(slug + ':monitor_attempt') or {}
        last = attempt.get('at', 0) if isinstance(attempt, dict) else 0
        if slug in (*TASK_SLUGS, *TRANSLATION_TASKS, 'projects'):
            last = max(last, state.get(slug + ':inventory_checked', 0))
        return now - last >= config.get('search_minutes', get_task(slug).search_minutes) * 60

    def _scan(self):
        now = time.time()
        self.store.set_state('monitor_heartbeat', now)
        periodic = self.last_scan != int(now // 60)
        if self.last_scan is None and not self.store.get_state('monitor_started_at'):
            self.store.set_state('monitor_started_at', now)
        if not service_enabled(self.store, 'monitor'):
            self.last_config.clear()
            if periodic:
                system_status(self.settings, self.store)
                self.last_scan = int(now // 60)
            return
        queue = self.store.queue(None)
        schedule_missing(self.schedulers, queue, now)
        groups = ((self.inventory, TASK_SLUGS), (self.translations, TRANSLATION_TASKS),
                  (self.sections, SECTION_TASKS), (self.categories, CATEGORY_TASKS), (self.projects, ('projects',)))
        # Большие списки страниц нужны только при наступлении срока или изменении настроек.
        state = self.store.get_states([key for _, group in groups for slug in group
                                       for key in (slug + ':config', 'control:' + slug,
                                                   slug + ':monitor_attempt', slug + ':inventory_checked')])
        requested = {job['processor'] for job in queue}
        scanned = False
        for monitor, slugs in groups:
            if (get_task(slugs[0]).processor + '-monitor' not in requested
                    and not any(self._scan_due(slug, state, now) for slug in slugs)):
                continue
            scanned = True
            try:
                monitor.outer_renew = self._heartbeat
                monitor.tick()
                for slug in slugs:
                    self.last_config[slug] = (state.get(slug + ':config', {}), state.get('control:' + slug))
            except ObservationPaused:
                return
            except Exception:
                for slug in slugs:
                    self.store.set_state(slug + ':monitor_error', dict(code='internal', at=time.time()))
                import traceback
                traceback.print_exc()
        if scanned:
            self.store.set_state("monitor_heartbeat", time.time())
        if periodic or scanned:
            system_status(self.settings, self.store)
            self.last_scan = int(now // 60)

    @staticmethod
    def _repeat(action, stopping, *, align=False):
        while not stopping.is_set():
            try:
                action()
            except ObservationPaused:
                pass
            except Exception:
                import traceback
                traceback.print_exc()
            # Просыпаться в том числе в нулевую секунду каждой минуты.
            stopping.wait(5 - time.time() % 5 if align else 5)

    def forever(self):
        # Долгая сверка категорий не должна задерживать общий опрос ОБКАТ и карты.
        stopping = shutdown_event()
        thread = Thread(target=self._repeat, args=(self._scan, stopping), name="inventory", daemon=True)
        thread.start()
        self._repeat(self._watch_changes, stopping, align=True)
        thread.join()
