"""Единая сессия владельца Ruwiki Works."""

import hmac
import secrets
import time
from datetime import timedelta

import mwoauth
from flask import abort, current_app, flash, redirect, request, session, url_for

from .connections import ERRORS, effective_settings, record_check
from .wiki import WikiError


def csrf_token():
    if "csrf" not in session:
        session["csrf"] = secrets.token_urlsafe(32)
    return session["csrf"]


def authenticated_admin():
    username = current_app.extensions["settings"].admin_username
    return bool(username) and session.get("username") == username


def owner():
    return authenticated_admin() and not session.get("admin_preview")


def valid_csrf(supplied):
    return bool(session.get("csrf")) and hmac.compare_digest(session["csrf"].encode(), supplied.encode())


def register_auth(app, settings, store, bot_prefix):
    app.secret_key = settings.secret_key or secrets.token_urlsafe(48)
    app.config.update(
        SESSION_COOKIE_PATH="/",
        SESSION_REFRESH_EACH_REQUEST=False,
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=settings.public_url.startswith("https://"),
        PERMANENT_SESSION_LIFETIME=timedelta(hours=8),
        MAX_CONTENT_LENGTH=131072,
    )
    app.jinja_env.globals["csrf_token"] = csrf_token

    @app.before_request
    def check_csrf():
        if request.method == "POST":
            if not valid_csrf(request.form.get("csrf", "")):
                abort(400, "Некорректный токен формы. Обновите страницу.")

    @app.after_request
    def security_headers(response):
        response.headers.setdefault("Content-Security-Policy", "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; object-src 'none'; base-uri 'self'; frame-ancestors 'none'; form-action 'self'")
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault("Cache-Control", "no-store" if session else "no-cache")
        return response

    admin = bot_prefix + "/admin"
    bot = bot_prefix or "/"
    targets = {"/login": "/"}
    if bot_prefix:
        targets.update({bot + "/login": bot, "/rules-map/login": "/rules-map"})

    @app.get("/login")
    def login():
        target = targets[request.path.rstrip("/")]
        if session.pop("login_next", None) == admin and target == bot:
            target = admin
        if authenticated_admin():
            return redirect(target)
        if not settings.admin_username:
            flash("Вход владельца на этом сервере не настроен.")
            return redirect("/")
        try:
            current = effective_settings(settings, store, names=("oauth",))
        except WikiError:
            flash(ERRORS["credentials-unreadable"])
            return redirect("/")
        if not current.oauth_key or not current.oauth_secret:
            flash("Сервер не загрузил настройки OAuth. Проверьте конфигурацию Toolforge.")
            return redirect("/")
        store.prune_oauth_requests(time.time())
        consumer = mwoauth.ConsumerToken(current.oauth_key, current.oauth_secret)
        try:
            auth_url, token = mwoauth.initiate(
                current.oauth_url, consumer, callback=settings.public_url.rstrip("/") + url_for("oauth_callback"),
                user_agent=settings.user_agent,
            )
        except Exception:
            flash("Не удалось связаться с сервисом входа Википедии. Попробуйте позднее.")
            return redirect("/")
        pending_id = secrets.token_urlsafe(32)
        # Секрет и фиксированный адрес возврата остаются на сервере.
        store.set_state("oauth:" + pending_id, {
            "key": token.key, "secret": token.secret, "expires": time.time() + 600, "target": target,
        })
        session["oauth_pending"] = pending_id
        return redirect(auth_url)

    if bot_prefix:
        app.add_url_rule(bot + "/login", "bot_login", login, strict_slashes=False)
        app.add_url_rule("/rules-map/login", "map_login", login, strict_slashes=False)

    @app.get("/oauth/callback")
    def oauth_callback():
        pending_id = session.pop("oauth_pending", "")
        pending = store.pop_state("oauth:" + pending_id) if pending_id else None
        token = request.args.get("oauth_token", "")
        if not pending or pending["expires"] < time.time() or not hmac.compare_digest(pending["key"].encode(), token.encode()):
            abort(400, "Сеанс входа истёк. Начните вход заново.")
        try:
            current = effective_settings(settings, store, names=("oauth",))
            consumer = mwoauth.ConsumerToken(current.oauth_key, current.oauth_secret)
            access = mwoauth.complete(current.oauth_url, consumer,
                mwoauth.RequestToken(pending["key"], pending["secret"]), request.query_string.decode("ascii"),
                user_agent=settings.user_agent)
            identity = mwoauth.identify(current.oauth_url, consumer, access, user_agent=settings.user_agent)
        except Exception:
            flash("Википедия не подтвердила вход. Попробуйте снова.")
            return redirect("/")
        session.clear()
        if not settings.admin_username or identity.get("username") != settings.admin_username:
            flash("Вход доступен только администратору. Отчёты можно читать без входа.")
            return redirect("/")
        session["username"] = identity["username"]
        session.permanent = True
        csrf_token()
        record_check(current, store, "oauth", dict(verified=True, code="", login_verified=True))
        target = pending.get("target", "/")
        return redirect(target if target == admin or target in targets.values() else "/")

    @app.post("/logout")
    def logout():
        session.clear()
        return redirect("/")
