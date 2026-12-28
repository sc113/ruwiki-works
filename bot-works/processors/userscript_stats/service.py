"""Collect and verify both monthly reports before replacing the wiki pages."""
import time
import traceback
from contextlib import closing
from datetime import datetime, timezone
from os import environ

from ...runtime import writes_enabled
from ...wiki import WikiError, require_bot_permission
from ..daily_worker import Controlled, DailyWorker
from . import DETAILS_PAGE, REPORT_PAGES, SUMMARY_PAGE, TASK_SLUG
from .config import get_config

EDIT_SUMMARY = "Обновление статистики использования скриптов"
PAGE_ERRORS = {
    "bot-excluded": "На странице установлен запрет для бота",
    "page-in-use": "Страница сейчас редактируется",
    "editconflict": "Страница изменилась во время сбора",
    "missingtitle": "Одна из страниц отчёта отсутствует",
    "redirect": "Одна из страниц отчёта перенаправляет на другой заголовок",
    "empty-report": "Сбор вернул пустой или неполный отчёт",
    "collect-failed": "Не удалось получить данные для обоих отчётов",
    "writes-disabled": "Публикация отключена во время сбора",
}


def report(store, slug):
    result = store.get_state(slug + ":result", {})
    manual = result.get("manual", [])
    return {
        "latest_check": None,
        "problems": len(manual),
        "manual": manual,
        "pending_articles": [],
        "to_process": None,
        "pages": REPORT_PAGES,
        "last_collection": result.get("collection", {}),
    }


class UserscriptStatsWorker(DailyWorker):
    def __init__(self, settings, store, wiki=None):
        super().__init__(settings, store, TASK_SLUG, wiki)

    def report_bases(self):
        bases = {base.title: base for base in self.wiki.revisions(REPORT_PAGES, content=True)}
        if set(bases) != set(REPORT_PAGES) or any(
            base.missing or not base.revision for base in bases.values()
        ):
            raise WikiError("missingtitle")
        for base in bases.values():
            require_bot_permission(base.text, self.settings.bot_username)
        return bases

    def collect(self):
        from .collector import WikiApi, WikiApiError, collect_reports

        # Long API waits must renew the executor lease and notice pause/stop.
        last_check = 0.0

        def checkpoint():
            nonlocal last_check
            now = time.monotonic()
            if now - last_check >= 2:
                self.checkpoint()
                last_check = now

        replica_configured = environ.get("TOOL_REPLICA_USER") and environ.get("TOOL_REPLICA_PASSWORD")
        backend = "replica" if replica_configured else "api"
        with closing(WikiApi(
            user_agent=self.settings.user_agent,
            checkpoint=checkpoint,
            progress=lambda message: self.event("scan", message),
        )) as api:
            try:
                texts = collect_reports(api, datetime.now(timezone.utc), backend=backend)
            except WikiApiError as exc:
                self.event("collection_diagnostic", str(exc)[:500])
                raise WikiError("collect-failed") from None
            self.event("collected", f"Сбор завершён. Запросов к API: {api.requests}", backend=backend)
        return dict(zip(REPORT_PAGES, texts, strict=True))

    def publish(self, bases, texts, dry_run, summary):
        # Both unchanged revisions are verified before either save. Each save
        # also carries its own baserevid, since two wiki edits are not atomic.
        current = self.report_bases()
        if any(current[title].revision != bases[title].revision for title in REPORT_PAGES):
            raise WikiError("editconflict")
        for title in (DETAILS_PAGE, SUMMARY_PAGE):
            self.checkpoint()
            base, text = bases[title], texts[title]
            summary["checked"] += 1
            self.event("page", "Проверка страницы отчёта", title=title, revision=base.revision)
            if base.text.rstrip() == text.rstrip():
                summary["skipped"] += 1
                self.event("unchanged", "Отчёт уже соответствует собранным данным", title=title)
            elif dry_run:
                summary["proposed"] += 1
                self.event("would_edit", "Подготовлена полная замена отчёта", title=title)
            else:
                try:
                    if not writes_enabled(self.settings, self.store):
                        raise WikiError("writes-disabled")
                    revision = self.wiki.edit_userscript_report(base, text, EDIT_SUMMARY)
                except WikiError as exc:
                    self.event("error", "Страница отчёта не сохранена", title=title, error=exc.code)
                    raise
                summary["changed"] += 1
                self.event("edited", "Страница отчёта обновлена", title=title, revision=revision)

    def _execute(self, job):
        control = self.store.control(self.slug)
        if control["mode"] != "active" or job not in self.store.queue(self.slug):
            return
        config = get_config(self.store, self.slug)
        dry_run = not (config["autosave"] and self.settings.wiki_write)
        self.generation, self.events = control["generation"], []
        self.run_id = self.store.start_run(
            job["kind"], job["requested_by"], dry_run=dry_run, processor=self.slug, job=job
        )
        summary = dict(checked=0, changed=0, proposed=0, skipped=0, errors=0)
        result = self.store.get_state(self.slug + ":result", {})
        result["manual"] = []
        status = "success"
        try:
            self.event("started", "Сбор статистики скриптов",
                       job={key: job[key] for key in ("key", "revision", "due_at", "spacing")})
            bases = self.report_bases()
            texts = self.collect()
            counts = {title: text.count("\n|-\n") for title, text in texts.items()}
            if set(counts) != set(REPORT_PAGES) or not all(counts.values()):
                raise WikiError("empty-report")
            result["collection"] = dict(at=time.time(), scripts=counts[SUMMARY_PAGE],
                                        rows=counts[DETAILS_PAGE], run_id=self.run_id)
            self.publish(bases, texts, dry_run, summary)
        except Controlled as exc:
            status = exc.mode if exc.mode in {"paused", "stopped"} else "interrupted"
            self.event("control", "Сбор прерван командой администратора", mode=status)
        except WikiError as exc:
            status = "failed"
            reason = PAGE_ERRORS.get(exc.code, "Не удалось обновить отчёты")
            result["manual"] = [{"title": SUMMARY_PAGE, "reason": reason}]
            self.event("error", reason, error=exc.code)
        except Exception:
            status = "failed"
            result["manual"] = [{"title": SUMMARY_PAGE, "reason": "Внутренняя ошибка сборщика"}]
            self.event("error", "Внутренняя ошибка сборщика", error="internal")
            traceback.print_exc()
        if status == "failed":
            summary["errors"] = 1
        if status in {"success", "failed"}:
            self.store.set_state(self.slug + ":result", result)
            self.store.set_state(self.slug + ":worker_error", None)
        self.event("finished", {
            "success": "Сбор завершён", "failed": "Сбор завершён с ошибкой",
        }.get(status, "Сбор остановлен"))
        self.store.finish_run(self.run_id, self.events, summary, {"problems": len(result["manual"])}, status=status)
        self.run_id, self.generation = None, None
        if status in {"success", "failed"}:
            self.store.acknowledge(job)
