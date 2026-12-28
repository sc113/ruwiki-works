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
from .runtime import ObservationPaused, service_enabled
from .execution import ready_jobs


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

    def tick(self, now=None):
        now = time.time() if now is None else now
        with self.store.worker_lease(processor="dispatcher") as renew:
            if not renew:
                return False
            self.store.set_state("executor_heartbeat", now)
            from .log_storage import maintenance_tick
            maintenance_tick(self.settings, self.store, now)
            renew()
            self.store.set_state('executor_heartbeat', time.time())
            if not service_enabled(self.store, 'executor') and not ready_jobs(self.store, now):
                system_status(self.settings, self.store)
                return True
            def heartbeat():
                renew()
                self.store.set_state('executor_heartbeat', time.time())
            # Queue all scheduled actions before beginning the first one.
            scheduled_workers = [*self.maintenance, *self.translations, *self.sections,
                                 *self.categories, *self.projects, *self.userscript_stats]
            for worker in scheduled_workers:
                worker.schedule(now)
            workers = [self.obkat, *scheduled_workers]
            requested = self.store.pending_run_requests()
            manual_order = {job['processor']: index for index, job in reversed(list(enumerate(ready_jobs(self.store))))
                            if job['key'] in requested}
            workers.sort(key=lambda worker: manual_order.get('obkat' if worker is self.obkat else worker.slug, 1000))
            for worker in workers:
                if not service_enabled(self.store, 'executor') and not ready_jobs(self.store):
                    break
                if not service_enabled(self.store, 'executor') and not any(
                        job['processor'] == ('obkat' if worker is self.obkat else worker.slug)
                        for job in ready_jobs(self.store)):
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
        while True:
            try:
                self.tick()
            except Exception:
                import traceback
                traceback.print_exc()
            time.sleep(5)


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
        if service_enabled(self.store, 'monitor'):
            self.obkat.watch(time.time())

    def _scan(self):
        if not self.store.get_state('monitor_started_at'):
            self.store.set_state('monitor_started_at', time.time())
        self.store.set_state('monitor_heartbeat', time.time())
        if not service_enabled(self.store, 'monitor'):
            system_status(self.settings, self.store)
            return
        for monitor, slugs in ((self.inventory, TASK_SLUGS), (self.translations, TRANSLATION_TASKS),
                               (self.sections, SECTION_TASKS), (self.categories, CATEGORY_TASKS), (self.projects, ('projects',))):
            try:
                monitor.outer_renew = self._heartbeat
                monitor.tick()
            except ObservationPaused:
                return
            except Exception:
                for slug in slugs:
                    self.store.set_state(slug + ':monitor_error', dict(code='internal', at=time.time()))
                import traceback
                traceback.print_exc()
        for worker in self.schedulers:
            worker.schedule(time.time())
        self.store.set_state("monitor_heartbeat", time.time())
        system_status(self.settings, self.store)

    @staticmethod
    def _repeat(action, *, align=False):
        while True:
            try:
                action()
            except ObservationPaused:
                pass
            except Exception:
                import traceback
                traceback.print_exc()
            # Просыпаться в том числе в нулевую секунду каждой минуты.
            time.sleep(5 - time.time() % 5 if align else 5)

    def forever(self):
        # Долгая сверка категорий не должна задерживать общий опрос ОБКАТ и карты.
        Thread(target=self._repeat, args=(self._scan,), name="inventory", daemon=True).start()
        self._repeat(self._watch_changes, align=True)
