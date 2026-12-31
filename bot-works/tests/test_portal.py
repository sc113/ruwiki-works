import gzip
import json
import subprocess
import time
from unittest.mock import Mock, patch

import mwoauth
import pytest

from toolforge_app.execution import ready_jobs
from toolforge_app.map_worker import tick
from toolforge_app.portal import create_app
from toolforge_app.schedules import get_schedule, next_daily_time
from toolforge_app.rules_map import SELECTION


def publish(path, title="Проверка"):
    data = {"pages": [{"ns": 4, "title": title, "id": 1}, {"ns": 104, "title": "Проект:Б", "id": 2}],
            "exclusionIndex": {"Архивы": [{"root": "Википедия:А", "tails": ["/Архив"], "ids": [3]}]}}
    path.write_bytes(gzip.compress(("window.RULESMAP=" + json.dumps(data)).encode()))


@pytest.fixture
def live(tmp_path, monkeypatch):
    monkeypatch.setenv("TOOL_DATA_DIR", str(tmp_path))
    folder = tmp_path / "rulesmap/live"
    folder.mkdir(parents=True)
    path = folder / "index.html.gz"
    publish(path)
    return path


@pytest.fixture
def client(settings, store, live, monkeypatch):
    from kartoteka import app as cards
    monkeypatch.setattr(cards.app, "testing", True)
    return create_app(settings, store).test_client()


def test_catalog_and_bot_navigation(client):
    html = client.get("/").text
    for url in ("/bot-works", "/rules-map", "/kartoteka", "/login"):
        assert f'href="{url}"' in html
    for url in ("/bot-works", "/bot-works/", "/bot-works/processors/maintenance",
                "/bot-works/tasks/overview-fragment", "/bot-works/static/app.js", "/healthz"):
        assert client.get(url).status_code == 200
    bot = client.get("/bot-works").text
    for page in (html, bot):
        footer = page.partition('<footer class="footer">')[2].partition("</footer>")[0]
        assert footer.count("<a ") == 2
        assert "GitHub" in footer and "Solidest" in footer and "Toolforge" not in footer
    assert 'href="/login"' not in bot and 'href="/bot-works/login"' not in bot
    assert 'href="/bot-works/processors/' in bot and 'href="/bot-works/static/' in bot
    assert 'href="/rules-map/login"' not in client.get("/rules-map").text
    assert html.count('class="tile ') == 3


def test_kartoteka_routes_are_isolated(client):
    from kartoteka import app as cards
    assets = "/kartoteka" + cards.app.static_url_path
    for path in ("/kartoteka", "/kartoteka/?template=Блюдо&tab=repair"):
        page = client.get(path)
        assert page.status_code == 200
        assert f'src="{assets}/app.js"' in page.text
        assert 'data-root="/kartoteka"' in page.text
        assert 'href="/kartoteka"' in page.text and 'href="/"' in page.text
        assert "Set-Cookie" not in page.headers
    assert client.get(assets + "/draft.mjs").mimetype == "text/javascript"
    response = client.get("/kartoteka/api/template")
    assert response.status_code == 422 and response.json["error"]
    assert response.headers["Cache-Control"] == "no-store"
    assert client.get("/kartoteka/admin").status_code == 404


def test_kartoteka_statistics_survive_web_replacement(client, settings, tmp_path, monkeypatch):
    from kartoteka import app as cards
    from toolforge_app.storage import Store

    info = dict(pageid=1, revision=1, title="Шаблон:Книга", redirects=[])
    monkeypatch.setattr(cards, "card_info", lambda title: info)
    monkeypatch.setitem(cards.app.config, "RATING_DB", tmp_path / "old" / "ratings.db")
    cards.save_rating(cards.scan_key(info), "result", {"properties": []})
    api = "/kartoteka/api/"
    token = client.get(api + "template?title=Книга").json["requestId"]
    client.get(api + "rating?title=Книга&revision=1", headers={"X-Card-Request": token})

    monkeypatch.setitem(cards.app.config, "RATING_DB", tmp_path / "new" / "ratings.db")
    reopened = Store(settings.database_url)
    try:
        replacement = create_app(settings, reopened).test_client()
        assert replacement.get(api + "statistics").status_code == 403
        with replacement.session_transaction() as state:
            state.update(username="admin", admin_preview=False, csrf="token")
        assert "Запросы за 31 день" in replacement.get("/kartoteka").text
        stats = replacement.get(api + "statistics").json
        assert stats["total"] == stats["hits"] == 1
        row, = stats["rows"]
        assert row["title"] == "Книга"
        assert row["expiresAt"] is None
        assert "rating_key" not in row
    finally:
        reopened.engine.dispose()


def test_kartoteka_only_owner_can_refresh_fresh_data(client, tmp_path, monkeypatch):
    from kartoteka import app as cards
    from kartoteka.snapshot import Snapshot

    monkeypatch.setitem(cards.app.config, "POPULAR_DB", tmp_path / "popular.db")
    monkeypatch.setitem(cards.app.config, "RATING_DB", tmp_path / "ratings.db")
    monkeypatch.setattr(cards, "popular_job", None)
    monkeypatch.setattr(cards, "classification_job", None)
    counts = Mock(return_value={"all": 12, "direct": 10})
    submit = Mock()
    submit.return_value.is_alive.return_value = True
    monkeypatch.setattr(cards, "article_transclusions", counts)
    monkeypatch.setattr(cards, "start_refresh", submit)
    monkeypatch.setattr(cards, "card_info", lambda title: dict(pageid=1, revision=1, title=title, redirects=[]))
    cards.store_card_checks([("Книга", 1, "supported")])
    cards.refresh_inclusions("Книга", 0)
    worker = Mock()
    for name in ("catalog_cache", "external_links_cache", "property_cache"):
        cache = Snapshot(tmp_path / name, cards.AUTO_INTERVAL, Mock(), worker, min_age=cards.LIGHT_INTERVAL)
        cache.data = {"popular": ["Книга"], "titles": ["Книга"]} if name == "catalog_cache" else {"revision": 1}
        cache.checked_at = int(time.time())
        monkeypatch.setattr(cards, name, cache)

    api = "/kartoteka/api/"
    headers = {"X-CSRF-Token": "token"}
    button = api + "template/inclusions?title=Книга"
    status = api + "updates?title=Книга"
    for username, preview in [(None, False), ("other", False), ("admin", True)]:
        with client.session_transaction() as state:
            state.update(username=username, admin_preview=preview, csrf="token")
        assert "data-csrf" not in client.get("/kartoteka").text
        assert 'id="statistics-tab"' not in client.get("/kartoteka").text
        assert client.get(api + "statistics", headers=headers).status_code == 403
        assert client.get(status).json["inclusions"]["nextAt"] > time.time()
        for path in ("popular", "external-links", "updates/properties", "updates/counts", "updates/checks"):
            assert client.post(api + path, headers=headers).status_code == 200
        assert client.post(button, headers=headers).json["articles"] == 10
    worker.submit.assert_not_called()
    submit.assert_not_called()
    with client.session_transaction() as state:
        state.update(username="admin", admin_preview=False, csrf="token")
    page = client.get("/kartoteka")
    assert 'data-csrf="token"' in page.text and page.cache_control.no_store
    assert 'id="statistics-tab"' in page.text
    stats = client.get(api + "statistics")
    assert stats.status_code == 200 and stats.json["total"] == 0
    assert stats.cache_control.no_store and "Cookie" in stats.vary
    assert client.post(button).status_code == 403
    assert client.post(button, headers={"X-CSRF-Token": "wrong"}).status_code == 403
    assert client.post(button, headers=headers | {"Sec-Fetch-Site": "cross-site"}).status_code == 403
    assert client.get(button).json["articles"] == 10
    counts.assert_called_once_with("Книга")
    assert all(v["nextAt"] == 0 for v in client.get(status).json.values())
    assert client.post(button, headers=headers).status_code == 200
    assert counts.call_count == 2
    for path in ("popular", "external-links"):
        assert client.get(api + path).json["nextAt"] == 0
        assert client.post(api + path, headers=headers).json["nextAt"] == 0
    for key in ("properties", "checks", "counts", "properties"):
        assert client.post(api + "updates/" + key, headers=headers).json[key]["refreshing"]
    assert worker.submit.call_count == 3
    assert submit.call_count == 2
    submit.assert_called_with(cards.load_popular_counts, ["Книга"], 0)
    cards.load_popular_counts(["Книга"], 0)
    assert counts.call_count == 3
    assert client.post("/logout", data={"csrf": "token"}).status_code == 302
    assert client.get(api + "statistics", headers=headers).status_code == 403
    assert client.get(status).json["catalog"]["nextAt"] > time.time()
    assert client.post(button, headers=headers).status_code == 200
    assert counts.call_count == 3


@pytest.mark.parametrize("old,new", [
    ("/rulesmap", "/rules-map"), ("/rulesmap/", "/rules-map/"),
    ("/rulesmap/admin", "/rules-map/admin"), ("/rulesmap/api/selection", "/rules-map/api/selection"),
    ("/reports/obkat.csv?run=one", "/bot-works/reports/obkat.csv?run=one"),
    ("/processors/maintenance?task=a&view=b", "/bot-works/processors/maintenance?task=a&view=b"),
    ("/admin", "/bot-works/admin"), ("/runs/a/log.txt", "/bot-works/runs/a/log.txt"),
])
def test_old_urls(client, old, new):
    response = client.get(old)
    assert response.status_code == 308 and response.location == new


def test_notification_links_use_bot_prefix_once(client, store):
    with client.session_transaction() as state:
        state.update(username="admin", csrf="token")
    store.sync_notifications({"old": dict(title="Запуск", message="Архив", target="/runs?task=obkat")}, time.time())
    page = client.get("/bot-works/notifications")
    assert page.status_code == 200
    assert 'href="/bot-works/runs?task=obkat"' in page.text
    assert 'action="/bot-works/admin/notifications/' in page.text
    assert 'href="/runs' not in page.text
    assert "/bot-works/bot-works/" not in page.text


@pytest.mark.parametrize("path,target", [
    ("/login?next=//example.org", "/"), ("/bot-works/login", "/bot-works"),
    ("/rules-map/login", "/rules-map"), ("/rulesmap/admin", "/rules-map"),
    ("/bot-works/admin", "/bot-works/admin"),
])
def test_owner_session(client, settings, path, target):
    token = mwoauth.RequestToken("request", "secret")
    with patch("mwoauth.initiate", return_value=("https://meta.wikimedia.org/auth", token)) as initiate:
        response = client.get(path)
        while response.location.startswith("/"):
            response = client.get(response.location)
        assert response.location == "https://meta.wikimedia.org/auth"
        assert initiate.call_args.kwargs["callback"] == settings.public_url + "/oauth/callback"
    with patch("mwoauth.complete"), patch("mwoauth.identify", return_value={"username": "admin"}):
        assert client.get("/oauth/callback?oauth_token=request&oauth_verifier=ok").location == target
    assert client.get("/bot-works/admin").status_code == 200
    assert client.get("/rules-map/login").location == "/rules-map"
    assert "Настройки и задания" in client.get("/rules-map/admin").text
    assert "Выйти" in client.get("/").text
    info = client.get("/rules-map/api/selection").json
    assert info["admin"]
    assert f'data-csrf="{info["csrf"]}"' in client.get("/kartoteka").text
    assert client.post("/logout").status_code == 400
    assert client.post("/logout", data={"csrf": info["csrf"]}).location == "/"
    assert client.get("/rules-map/api/selection").json == {"admin": False}
    assert client.get("/bot-works/admin").location == "/bot-works/login"


def test_map_cache_and_safe_snapshot(client, live):
    first = client.get("/rules-map")
    assert client.get("/rules-map/", headers={"If-None-Match": first.headers["ETag"]}).status_code == 304
    publish(live, "</script><script>alert(1)</script>")
    second = client.get("/rules-map", headers={"If-None-Match": first.headers["ETag"]})
    assert second.status_code == 200 and "<script>alert(1)" not in second.text
    live.write_bytes(b"partial")
    packed = client.get("/rules-map", headers={"Accept-Encoding": "gzip"})
    assert gzip.decompress(packed.data) == second.data and packed.headers["ETag"] != second.headers["ETag"]
    assert client.head("/rules-map").data == b""
    assert client.post("/rules-map").status_code in (400, 405)


def test_selection_requires_owner_csrf_and_current_title(client, store):
    api = "/rules-map/api/selection"
    for username, preview in [(None, False), ("other", False), ("admin", True)]:
        with client.session_transaction() as state:
            state.update(username=username, admin_preview=preview, csrf="token")
        assert client.get(api).json == {"admin": False}
        assert client.post(api, data={"csrf": "token"}).status_code == 403
    with client.session_transaction() as state:
        state.clear()
        state["username"] = "admin"
    token = client.get(api).json["csrf"]
    assert client.post(api).status_code == 400
    assert client.post(api, data={"csrf": "★"}).status_code == 400

    def post(page, title, mode):
        return client.post(api, data=dict(page=page, title=title, mode=mode, csrf=token))

    assert post(0, "title", "auto").status_code == 400
    assert post(1, "Википедия:Проверка", "delete").status_code == 400
    assert post(1, "Википедия:Другая", "exclude").status_code == 409
    assert post(4, "Википедия:Другая", "auto").status_code == 409
    assert store.get_state(SELECTION) is None
    for page, title, mode in [(1, "Википедия:Проверка", "exclude"), (2, "Проект:Б", "auto"),
                              (3, "Википедия:А/Архив", "include")]:
        assert post(page, title, mode).json == dict(page=page, mode=mode)
    assert store.get_state(SELECTION) == {"1": "exclude", "2": "auto", "3": "include"}


def test_bot_schedule_redirect_has_one_prefix(client):
    with client.session_transaction() as state:
        state.update(username="admin", csrf="token")
    result = client.post("/bot-works/admin/tasks/obkat/schedule", data={
        "csrf": "token", "quiet_minutes": "15", "month_end_time": "23:30",
    })
    assert result.location == "/bot-works/processors/discussions?task=obkat"

ADMIN = "/rules-map/admin"


@pytest.mark.parametrize("username,preview", [(None, False), ("another", False), ("admin", True)])
def test_map_settings_are_private(client, store, username, preview):
    with client.session_transaction() as state:
        state.update(username=username, admin_preview=preview, csrf="token")
    result = client.get(ADMIN)
    assert result.status_code in {302, 403} and "Собрать сейчас" not in result.text
    for action in ("build", "pause", "resume", "schedule"):
        assert client.post(ADMIN, data={"csrf": "token", "action": action}).status_code == 403
    assert not store.queue("rulesmap") and store.control("rulesmap")["mode"] == "active"


def test_map_controls_are_independent(client, settings, store):
    with client.session_transaction() as state:
        state.update(username="admin", csrf="token")
    info = client.get("/rules-map/api/selection").json
    assert info["settings"] == ADMIN and "09:00" in info["when"]
    assert client.post(ADMIN, data={"action": "pause"}).status_code == 400
    now = time.time()
    previous = get_schedule(settings, store, "obkat")

    def send(action, **data):
        return client.post(ADMIN, data=dict(action=action, csrf="token", **data))

    tick(settings, store, now)
    assert store.queue("rulesmap")[0]["due_at"] == next_daily_time("09:00", now)
    assert send("schedule", run_time="25:10").status_code == 303
    assert get_schedule(settings, store, "rulesmap")["run_time"] == "09:00"
    assert send("schedule", run_time="17:05").status_code == 303
    tick(settings, store, now)
    assert store.queue("rulesmap")[0]["due_at"] == next_daily_time("17:05", now)
    assert "17:05" in client.get("/rules-map/api/selection").json["when"]
    assert send("pause").status_code == 303
    assert send("build").status_code == 409
    assert store.control("obkat")["mode"] == "active"
    assert get_schedule(settings, store, "obkat") == previous
    assert not store.get_state("service:monitor")
    assert send("resume").status_code == 303
    assert send("build").status_code == send("build").status_code == 303
    assert len(store.queue("rulesmap")) == 2 and not ready_jobs(store, now + 86400)
    with patch("toolforge_app.map_worker.run_build") as run:
        tick(settings, store, time.time())
        run.assert_called_once()
        store.set_state("service:monitor", {"enabled": False})
        tick(settings, store, time.time())
        run.assert_called_once()
    assert send("build").status_code == 409


def test_map_retry_limit_and_next_deadline(settings, store):
    now = time.time()
    store.enqueue("manual", "full", now, processor="rulesmap")
    with patch("toolforge_app.map_worker.run_build", side_effect=subprocess.TimeoutExpired("daily", 3600)):
        with pytest.raises(subprocess.TimeoutExpired):
            tick(settings, store, now)
        retry = next(job for job in store.queue("rulesmap") if job["kind"] == "full")
        assert retry["attempts"] == 1 and retry["due_at"] > now
        with pytest.raises(subprocess.TimeoutExpired):
            tick(settings, store, retry["due_at"])
    assert not any(job["kind"] == "full" for job in store.queue("rulesmap"))
    assert store.get_state("rulesmap:status")["stage"] == "error"
