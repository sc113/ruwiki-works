"""Настройки и состояние карты доступны только владельцу."""

import time

from flask import Blueprint, abort, current_app, flash, redirect, render_template, request, session, url_for

from .auth import authenticated_admin
from .map_worker import SLUG, enabled
from .schedules import get_schedule, next_task_time, save_schedule

admin = Blueprint("map_admin", __name__, url_prefix="/rules-map", template_folder="templates",
                  static_folder="static")


def owner():
    return authenticated_admin() and not session.get("admin_preview")


@admin.route("/admin", methods=["GET", "POST"], strict_slashes=False)
def settings_page():
    settings = current_app.extensions["settings"]
    store = current_app.extensions["store"]
    if not owner():
        if request.method == "GET" and not session.get("username") and settings.admin_username:
            return redirect(url_for("map_login"))
        abort(403)

    now = time.time()
    actor = session["username"]
    if request.method == "POST":
        action = request.form.get("action")
        if action == "schedule":
            try:
                save_schedule(settings, store, SLUG, {"run_time": request.form.get("run_time", "")}, actor)
            except ValueError as exc:
                flash(str(exc))
            else:
                flash("Время ежедневной сборки сохранено.")
        elif action in {"pause", "resume"}:
            store.change_control(SLUG, action, actor)
            flash("Сборка приостановлена." if action == "pause" else "Сборка возобновлена.")
        elif action == "build":
            if not enabled(store) or store.lease_active("rulesmap-daily"):
                abort(409)
            queued = store.enqueue("manual", "full", now, requested_by=actor, processor=SLUG)
            flash("Ручная сборка в очереди." if queued else "Ручной запуск уже запрошен.")
        else:
            abort(400)
        return redirect(url_for(".settings_page"), 303)

    status = store.get_state("rulesmap:status", {})
    changes = store.get_state("changes:status", {})
    choices = store.get_state("rulesmap:selection", {})
    jobs = store.queue(SLUG)
    daily = next((job for job in jobs if job["kind"] == "daily"), None)
    manual = next((job for job in jobs if job["kind"] == "full"), None)
    heartbeat = store.get_state("rulesmap:heartbeat", 0)
    return render_template(
        "map_settings.html", actor=actor, status=status, changes=changes, manual=manual,
        daily=daily["due_at"] if daily else next_task_time(settings, store, SLUG, now),
        clock=get_schedule(settings, store, SLUG)["run_time"],
        paused=store.control(SLUG)["mode"] != "active", active=enabled(store),
        running=store.lease_active("rulesmap-daily"), online=now - heartbeat < 300,
        pending=sum(seq > status.get("ack", 0) for seq in store.get_state("changes:pending", {}).values()),
        included=list(choices.values()).count("include"), excluded=list(choices.values()).count("exclude"),
    )
