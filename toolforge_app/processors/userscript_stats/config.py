from ...schedules import parse_clock
from .. import get_task


def fields(slug):
    return (
        ("autosave", "Автопубликация отчётов", "bool", "Публикация"),
        ("run_time", "Запуск первого числа, МСК", "time", "Расписание"),
    )


def get_config(store, slug):
    saved = store.get_state(slug + ":config", {})
    return {
        "autosave": saved.get("autosave", False),
        "run_time": saved.get("run_time", get_task(slug).daily_time),
    }


def parse_form(form, slug):
    return {"autosave": form.get("autosave") == "on", "run_time": parse_clock(form.get("run_time", ""))}
