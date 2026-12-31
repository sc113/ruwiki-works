"""Каталог и общие маршруты Ruwiki Works."""

from flask import Blueprint, jsonify, redirect, render_template, request, session
from werkzeug.middleware.dispatcher import DispatcherMiddleware

from .auth import authenticated_admin, owner, valid_csrf
from .rules_map import register_map
from .web import create_app as create_bot_app

BOT = "/bot-works"
KARTOTEKA = "/kartoteka"
catalog = Blueprint("catalog", __name__, static_folder="static", static_url_path="/catalog")


@catalog.get("/")
def home():
    return render_template("catalog.html", owner=session["username"] if authenticated_admin() else None,
                           kartoteka=KARTOTEKA)


def old_address(**kwargs):
    path = request.full_path.removesuffix("?")
    if request.path.split("/", 2)[1] == "rulesmap":
        path = "/rules-map" + path.removeprefix("/rulesmap")
    else:
        path = BOT + path
    return redirect(path, 308)


def create_app(settings=None, store=None, *, admin_preview=False):
    app = create_bot_app(settings, store, admin_preview=admin_preview, bot_prefix=BOT)
    if "settings" not in app.extensions:
        return app
    app.register_blueprint(catalog)
    register_map(app)
    from kartoteka.activity import RequestHistory
    from kartoteka.app import app as cards

    history = RequestHistory(app.extensions["store"].engine)

    def kartoteka(environ, start_response):
        # Подписанная сессия проверяется порталом. Ключ и данные OAuth остаются в нём.
        if environ.get("HTTP_COOKIE") and not environ["PATH_INFO"].startswith("/static/"):
            with app.request_context(environ.copy()):
                if owner() and session.get("csrf"):
                    if request.method == "POST" and not valid_csrf(request.headers.get("X-CSRF-Token", "")):
                        response = jsonify(error="Сеанс изменился. Обновите страницу.")
                        response.status_code = 403
                        return response(environ, start_response)
                    environ["kartoteka.csrf"] = session["csrf"]
        environ["kartoteka.history"] = history
        return cards(environ, start_response)

    app.wsgi_app = DispatcherMiddleware(app.wsgi_app, {KARTOTEKA: kartoteka})

    # Сохранить старые ссылки и методы форм, включая фильтры, отчёты и открытые вкладки.
    for rule in list(app.url_map.iter_rules()):
        path = rule.rule
        if path.startswith(BOT + "/") and rule.endpoint != "bot_login":
            legacy = path.removeprefix(BOT)
        elif path == "/rules-map" or path.startswith("/rules-map/"):
            legacy = path.replace("/rules-map", "/rulesmap", 1)
        else:
            continue
        app.add_url_rule(legacy, "old_address", old_address, methods=rule.methods, strict_slashes=rule.strict_slashes)
    return app
