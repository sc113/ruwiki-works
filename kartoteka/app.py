"""Kartoteka web service and scan job lifecycle."""

import json
import mimetypes
import os
import sqlite3
import tempfile
import time
import zlib
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from hashlib import sha256
from itertools import batched
from pathlib import Path
from threading import BoundedSemaphore, Lock, Thread
from uuid import uuid4

from flask import Flask, jsonify, render_template, request

from .activity import local_history
from .analysis import SERVICE, analyze, rewrite_aliases, template_name
from .snapshot import Snapshot, update_status
from .suggestions import PropertySearch
from .wiki import (
    POPULAR_LIMIT, WikiBusy, WikiError, article_transclusions, card_classifications, card_info, classify_card,
    fetch_card_catalog, fetch_external_links, fetch_properties, inspect_card, parser_context, property_details,
    property_metadata, scan, search_cards, template_data,
)


def static_version():
    # Relative imports and CSS URLs inherit the version of the entire directory.
    directory = Path(__file__).with_name("static")
    digest = sha256()
    for path in sorted(directory.rglob("*")):
        if path.is_file():
            digest.update(path.relative_to(directory).as_posix().encode())
            digest.update(sha256(path.read_bytes()).digest())
    return digest.hexdigest()[:16]


mimetypes.add_type("text/javascript", ".mjs")
home = os.environ.get("TOOL_DATA_DIR")
app = Flask(__name__, static_url_path=f"/static/{static_version()}" if home else "/static")
app.json.sort_keys = False  # Source order matters when TemplateData omits paramOrder.
app.json.ensure_ascii = False
app.config["MAX_CONTENT_LENGTH"] = 8192
DATA_DIR = Path(app.instance_path) / "kartoteka"
DB_DIR = DATA_DIR
if home:
    app.config["SEND_FILE_MAX_AGE_DEFAULT"] = 365 * 86400
    DATA_DIR = Path(home) / "kartoteka"
    # Keep SQLite locks on the local filesystem, outside the shared NFS mount.
    DB_DIR = Path(tempfile.gettempdir()) / "kartoteka"
app.config["POPULAR_DB"] = DB_DIR / "popular.sqlite3"
app.config["RATING_DB"] = DB_DIR / "ratings.sqlite3"
API_SLOTS = BoundedSemaphore(6)

JOBS = {}
JOBS_LOCK = Lock()
WORKERS = ThreadPoolExecutor(max_workers=2, thread_name_prefix="kartoteka-scan")
TTL = 900
AUTO_INTERVAL = 7 * 24 * 3600
LIGHT_INTERVAL = 12 * 3600
HEAVY_INTERVAL = 24 * 3600
RATING_MAX_AGE = HEAVY_INTERVAL
POPULAR_LOCK = Lock()
COUNT_REFRESH_LOCK = Lock()
SNAPSHOT_WORKERS = ThreadPoolExecutor(max_workers=2, thread_name_prefix="kartoteka-cache")
catalog_cache = Snapshot(DATA_DIR / "catalog.json", AUTO_INTERVAL, fetch_card_catalog,
                         SNAPSHOT_WORKERS, min_age=LIGHT_INTERVAL)
property_cache = Snapshot(DATA_DIR / "properties.json", AUTO_INTERVAL, fetch_properties,
                          SNAPSHOT_WORKERS, min_age=HEAVY_INTERVAL)
external_links_cache = Snapshot(DATA_DIR / "external-links.json", AUTO_INTERVAL, fetch_external_links,
                                SNAPSHOT_WORKERS, min_age=LIGHT_INTERVAL)
PROPERTY_SEARCH_LOCK = Lock()
property_search = None
popular_job = None
popular_retry_after = 0
classification_job = None
classification_retry_after = 0


@app.before_request
def limit_requests():
    if not request.path.startswith("/api/"):
        return
    if request.method == "POST" and request.headers.get("Sec-Fetch-Site") in {"cross-site", "same-site"}:
        return jsonify(error="Запрос отклонён. Откройте «Картотеку» напрямую."), 403
    # Reserve web threads for the other tools while upstream APIs are busy.
    if not API_SLOTS.acquire(blocking=False):
        return jsonify(error="Сервер занят. Повторите запрос немного позже."), 503, {"Retry-After": "2"}
    request.environ["kartoteka.slot"] = True


@app.teardown_request
def release_request(_error):
    if request.environ.pop("kartoteka.slot", False):
        API_SLOTS.release()


@app.after_request
def response_headers(response):
    response.headers["Content-Security-Policy"] = "default-src 'self'; img-src 'self' data:; object-src 'none'; base-uri 'none'; frame-ancestors 'self'"
    response.headers["X-Content-Type-Options"] = "nosniff"
    if request.endpoint != "static":
        response.headers["Cache-Control"] = "no-store"
        response.vary.add("Cookie")
    return response


@app.errorhandler(WikiError)
def wiki_error(error):
    return jsonify(error=str(error)), 422


@app.errorhandler(WikiBusy)
def wiki_busy(error):
    return jsonify(error=str(error)), error.status, {"Retry-After": str(error.retry_after)}


def current_property_search():
    global property_search
    with PROPERTY_SEARCH_LOCK:
        index, _, _ = property_cache.read(refresh=True)
        if index is None:
            return None
        if property_search is None or property_search.source is not index:
            property_search = PropertySearch(index)
        return property_search


def refresh_shared_data():
    external_links_cache.read(refresh=True)
    data, _, refreshing = catalog_cache.read(refresh=True)
    if data and not refreshing:
        candidates, titles = popular_window(data["popular"])
        classify_popular(candidates)
        requested_counts(titles, refresh=True)
    # Build the index in the update thread before the first interactive search.
    current_property_search()


def standalone_history():
    return local_history(app.config["RATING_DB"].with_name("history.sqlite3"))


def request_history():
    return request.environ.get("kartoteka.history") or standalone_history()


def auto_update(history):
    next_purge = 0
    while True:
        try:
            if time.monotonic() >= next_purge:
                history.purge()
                next_purge = time.monotonic() + 3600
            purge_expired()
            refresh_shared_data()
        except Exception:
            app.logger.exception("Unable to check for expired datasets")
        time.sleep(60)


# Start in the serving process, never in the Flask reloader parent.
scheduler = None


@app.get("/", strict_slashes=False)
def index():
    global scheduler
    with POPULAR_LOCK:
        if not app.testing and scheduler is None:
            scheduler = Thread(target=auto_update, args=(request_history(),), name="kartoteka-updates", daemon=True)
            scheduler.start()
    return render_template("index.html", csrf=request.environ.get("kartoteka.csrf"))


def owner_request():
    return bool(request.environ.get("kartoteka.csrf"))


def manual_interval(seconds):
    return 0 if owner_request() else seconds


def read_snapshot(cache, force, *, wait=True):
    return cache.read(refresh=True, force=force, wait_for_first=wait, immediate=force and owner_request())


@app.get("/api/template")
def template():
    info = card_info(request.args.get("title", ""))
    data = {key: value for key, value in info.items() if key != "source"}
    data["requestId"] = request_history().open(template_name(info["title"]), scan_key(info))
    return jsonify(data)


@app.get("/api/catalog")
def catalog():
    if "prefix" in request.args:
        return jsonify(titles=search_cards(template_name(request.args["prefix"]), int(time.time() // 3600)))
    data, _, _ = card_catalog()
    with closing(popular_db()) as db:
        known = [row[0] for row in db.execute("SELECT title FROM card_checks WHERE status = 'supported'")]
    return jsonify(titles=list(dict.fromkeys([*data["titles"], *known])), catalogCount=len(data["titles"]))


@app.route("/api/external-links", methods=["GET", "POST"])
def external_links():
    data, checked_at, refreshing = read_snapshot(external_links_cache, request.method == "POST")
    if not data:
        raise WikiError("Данные шаблона «Внешние ссылки» временно недоступны.")
    return jsonify(**data, checkedAt=checked_at, refreshing=refreshing,
                   nextAt=manual_interval(external_links_cache.status()["nextAt"]),
                   failed=external_links_cache.retry_after > time.monotonic())


@app.route("/api/popular", methods=["GET", "POST"])
def popular():
    data, checked_at, refreshing = card_catalog(force=request.method == "POST")
    candidates, titles = popular_window(data["popular"])
    checking = classify_popular(candidates)
    snapshot = requested_counts(titles, refresh=True)
    return jsonify(titles=titles, catalogCount=len(data["titles"]), checkedAt=checked_at,
                   nextAt=manual_interval(catalog_cache.status()["nextAt"]),
                   catalogRefreshing=refreshing,
                   refreshing=refreshing or checking or snapshot.get("state") == "loading",
                   **snapshot)


def card_catalog(*, force=False):
    data, checked_at, refreshing = read_snapshot(catalog_cache, force)
    if data is None:
        raise WikiError("Список карточек временно недоступен. Попробуйте чуть позже.")
    return data, checked_at, refreshing


def popular_db():
    path = app.config["POPULAR_DB"]
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path)
    db.execute("""CREATE TABLE IF NOT EXISTS inclusions (
        title TEXT PRIMARY KEY, direct INTEGER NOT NULL, total INTEGER NOT NULL, checked_at INTEGER NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS card_checks (
        title TEXT PRIMARY KEY, revision INTEGER, status TEXT, checked_at INTEGER)""")
    return db


@app.route("/api/template/inclusions", methods=["GET", "POST"])
def template_inclusions():
    title = template_name(request.args.get("title", ""))
    if not title or len(title) > 200:
        raise WikiError("Введите название шаблона.")
    max_age = manual_interval(LIGHT_INTERVAL) if request.method == "POST" else LIGHT_INTERVAL
    saved = cached_inclusions(title)
    if saved and saved[2] > time.time() - max_age:
        return jsonify(articles=saved[0], total=saved[1])
    try:
        direct, total = refresh_inclusions(title, max_age)
    except WikiError:
        if saved:
            return jsonify(articles=saved[0], total=saved[1], stale=True)
        raise
    return jsonify(articles=direct, total=total)


def cached_inclusions(title):
    with closing(popular_db()) as db:
        return db.execute("SELECT direct, total, checked_at FROM inclusions WHERE title=?", (title,)).fetchone()


def refresh_inclusions(title, max_age):
    with COUNT_REFRESH_LOCK:
        saved = cached_inclusions(title)
        if saved and saved[2] > time.time() - max_age:
            return saved[:2]
        counts = article_transclusions(title)
        direct = counts.get("direct")
        if type(direct) is not int or direct < 0:
            raise WikiError("Число прямых включений недоступно.")
        with closing(popular_db()) as db, db:
            db.execute("INSERT OR REPLACE INTO inclusions VALUES (?, ?, ?, ?)",
                       (title, direct, counts["all"], int(time.time())))
        return direct, counts["all"]


def popular_window(ranked, limit=POPULAR_LIMIT):
    """Keep rejected entries in rank order, reserving slots for unchecked candidates."""
    with closing(popular_db()) as db:
        statuses = dict(db.execute("SELECT title, status FROM card_checks"))
    checked = []
    remaining = limit
    for end, title in enumerate(ranked, 1):
        status = statuses.get(title)
        if status is not None:
            checked.append(title)
        if status is None or status == "supported":
            remaining -= 1
            if not remaining:
                return ranked[:end], checked
    return ranked, checked


def rows_for_titles(db, query, titles):
    """Use the title index without exceeding SQLite's variable limit."""
    for batch in batched(dict.fromkeys(titles), 500):
        placeholders = ",".join("?" for _ in batch)
        yield from db.execute(f"{query} WHERE title IN ({placeholders})", batch)


def popular_snapshot(titles, max_age=AUTO_INTERVAL):
    with closing(popular_db()) as db:
        rows = rows_for_titles(db, "SELECT title, total, checked_at FROM inclusions", titles)
        counts = {title: {"articles": articles, "checkedAt": checked_at}
                  for title, articles, checked_at in rows}
        checked = dict(rows_for_titles(db, "SELECT title, status FROM card_checks", titles))
        unsupported = [title for title, status in checked.items() if status == "unsupported"]
        failed = [title for title, status in checked.items() if status == "failed"]
    cutoff = time.time() - max_age
    return {"counts": counts, "unsupported": sorted(unsupported), "parseFailed": failed, "refreshable": [title for title in titles
                                              if title not in counts or counts[title]["checkedAt"] <= cutoff]}


def store_card_checks(results):
    checked_at = int(time.time())
    with closing(popular_db()) as db, db:
        db.executemany("""INSERT INTO card_checks VALUES (?, ?, ?, ?) ON CONFLICT(title) DO UPDATE
            SET revision = excluded.revision, status = excluded.status, checked_at = excluded.checked_at
            WHERE excluded.revision >= card_checks.revision""",
                       ((title, revision, status, checked_at) for title, revision, status in results))


def start_refresh(target, *args):
    # Each batch is committed independently. Remaining titles can wait for the next startup.
    thread = Thread(target=target, args=args, name="kartoteka-" + target.__name__, daemon=True)
    thread.start()
    return thread


def classify_popular(titles, max_age=AUTO_INTERVAL):
    global classification_job
    with POPULAR_LOCK:
        if classification_job is not None and classification_job.is_alive():
            return True
        if max_age and time.monotonic() < classification_retry_after:
            return False
        with closing(popular_db()) as db:
            fresh = {title for title, in db.execute("SELECT title FROM card_checks WHERE checked_at > ?",
                                                  (time.time() - max_age,))}
        missing = [title for title in titles if title not in fresh]
        if not missing:
            return False
        classification_job = start_refresh(load_popular_classifications, missing)
        return True


def load_popular_classifications(titles):
    global classification_retry_after
    try:
        for batch in card_classifications(titles):
            store_card_checks(batch)
    except WikiBusy as exc:
        with POPULAR_LOCK:
            classification_retry_after = time.monotonic() + exc.retry_after
    except Exception:
        app.logger.exception("Unable to classify popular templates")
        with POPULAR_LOCK:
            classification_retry_after = time.monotonic() + 60


def load_popular_counts(titles, max_age=HEAVY_INTERVAL):
    global popular_retry_after
    try:
        for title in titles:
            refresh_inclusions(title, max_age)
    except WikiBusy as exc:
        with POPULAR_LOCK:
            popular_retry_after = time.monotonic() + exc.retry_after
    except Exception:
        app.logger.exception("Unable to load popular template counts")
        with POPULAR_LOCK:
            popular_retry_after = time.monotonic() + 30


def requested_counts(titles, *, refresh=False, max_age=AUTO_INTERVAL):
    global popular_job
    with POPULAR_LOCK:
        snapshot = popular_snapshot(titles, max_age)
        missing = snapshot["refreshable"]
        if not missing:
            return snapshot
        running = popular_job is not None and popular_job.is_alive()
        if max_age and time.monotonic() < popular_retry_after:
            return snapshot | {"error": "Число включений временно недоступно."}
        if refresh and not running:
            popular_job = start_refresh(load_popular_counts, missing, min(max_age, HEAVY_INTERVAL))
            running = True
        return snapshot | {"state": "loading"} if running else snapshot


@app.route("/api/popular/counts", methods=["GET", "POST"])
def popular_counts():
    size = request.args.get("size", type=int)
    if size is None or not 1 <= size <= POPULAR_LIMIT:
        return jsonify(error=f"Укажите число карточек от 1 до {POPULAR_LIMIT}."), 400
    data, _, _ = card_catalog()
    _, titles = popular_window(data["popular"], size)
    refresh = request.method == "POST"
    snapshot = requested_counts(titles, refresh=refresh, max_age=manual_interval(AUTO_INTERVAL) if refresh else AUTO_INTERVAL)
    return jsonify(snapshot), 202 if snapshot.get("state") == "loading" else 200


def batch_status(db, table, titles, interval, job=None, retry_after=0, *, auto_interval=AUTO_INTERVAL):
    # The oldest entry determines when this group first needs refreshing.
    stamps = dict(rows_for_titles(db, f"SELECT title, checked_at FROM {table}", titles))
    oldest = min((stamps.get(title, 0) for title in titles), default=0) or None
    status = update_status(oldest, interval, auto_interval=auto_interval,
                           running=job is not None and job.is_alive(), retry_after=retry_after)
    return status | {"unavailable": not titles}


@app.get("/api/updates")
@app.post("/api/updates/<kind>")
def updates(kind=None):
    caches = {"properties": property_cache, "catalog": catalog_cache, "external": external_links_cache}
    candidates, titles = popular_window((catalog_cache.read()[0] or {}).get("popular", []))
    if kind in caches:
        read_snapshot(caches[kind], True, wait=False)
    elif kind == "counts":
        requested_counts(titles, refresh=True, max_age=manual_interval(HEAVY_INTERVAL))
    elif kind == "checks":
        classify_popular(candidates, max_age=manual_interval(HEAVY_INTERVAL))
    elif kind:
        return jsonify(error="Неизвестный набор данных."), 404
    result = {name: cache.status() for name, cache in caches.items()}
    with closing(popular_db()) as db:
        result["counts"] = batch_status(db, "inclusions", titles, HEAVY_INTERVAL, popular_job, popular_retry_after)
        result["checks"] = batch_status(db, "card_checks", candidates, HEAVY_INTERVAL,
                                        classification_job, classification_retry_after)
    title = request.args.get("title")
    if title:
        info = card_info(title)
        names = [template_name(item) for item in [info["title"], *info["redirects"]]]
        with closing(popular_db()) as db:
            result["inclusions"] = batch_status(db, "inclusions", names, LIGHT_INTERVAL, auto_interval=None)
        key = scan_key(info)
        with closing(rating_db()) as db:
            saved = db.execute("SELECT saved_at FROM ratings WHERE key=? AND kind='result' AND saved_at>?",
                               (key, time.time() - RATING_MAX_AGE)).fetchone()
        with JOBS_LOCK:
            running = any(job["key"] == key and job["state"] in {"queued", "running"} for job in JOBS.values())
        result["rating"] = update_status(saved[0] if saved else None, 0, running=running)
    if owner_request():
        for status in result.values():
            status.update(interval=0, nextAt=0)
    return jsonify(result)


def requested_card(info=None):
    if info is None:
        info = card_info(request.args.get("title", ""))
    if "revision" in request.args and request.args.get("revision", type=int) != info["revision"]:
        raise WikiError("Версия шаблона изменилась. Загрузите его заново.")
    source = info["source"]
    return inspect_card(source["text"], int(time.time() // 1800)) | {"source": source}


@app.get("/api/card")
def card():
    info = card_info(request.args.get("title", ""))
    result = requested_card(info)
    if result["source"]["revision"] == info["revision"]:
        status = classify_card(result)
        try:
            store_card_checks((template_name(name), info["revision"], status) for name in [info["title"], *info["redirects"]])
        except sqlite3.Error:
            app.logger.exception("Unable to save template classification")
    index, _, _ = property_cache.read(refresh=True)
    ids = sorted({prop["id"] for row in result.get("rows", []) for prop in row["properties"]})
    if index is not None:
        return jsonify(result | {"propertyLabels": {pid: index[pid]["label"] for pid in ids if pid in index}})
    labels = {}
    try:
        for prop in property_metadata(ids):
            labels[prop["id"]] = prop["label"]
    except WikiError as exc:
        app.logger.warning("Unable to load property labels: %s", exc)
        return jsonify(result | {"propertyLabels": labels, "propertyLabelsUnavailable": True})
    return jsonify(result | {"propertyLabels": labels})


@app.post("/api/card/aliases")
def alias_draft():
    original = requested_card()
    if not original["supported"]:
        raise WikiError("Не удалось разобрать исходный шаблон.")
    try:
        text = rewrite_aliases(original, request.get_json())
    except ValueError as exc:
        raise WikiError("Не удалось однозначно исправить цепочку алиасов. Проверьте код вручную.") from exc
    result = analyze(text, *parser_context(int(time.time() // 1800)))
    if not result["supported"] or not set(original["inputs"]) <= set(result["inputs"]):
        raise WikiError("После правки изменился разбор шаблона. Заготовка оставлена без изменений.")
    return jsonify(result | {"source": original["source"] | {"text": text}})


@app.get("/api/templatedata")
def documentation():
    card = requested_card()
    if not card["supported"]:
        raise WikiError("Добавление TemplateData пока поддерживается для шаблонов на базе «Карточки».")
    names = {row["name"]: row["aliases"] for row in card["rows"] if row["name"] is not None}
    ordered_names = {name: names[name] for name in [*(key for key in names if key not in SERVICE), *SERVICE] if name in names}
    return jsonify(template_data(card["source"], ordered_names))


@app.post("/api/properties/search")
def search_properties():
    data = request.get_json(silent=True)
    terms = data.get("terms") if isinstance(data, dict) else None
    mode = data.get("mode") if isinstance(data, dict) else None
    if not isinstance(terms, list) or not 1 <= len(terms) <= 12 or not all(
            isinstance(term, str) and 0 < len(term) <= 500 for term in terms) or mode not in ("names", "free"):
        return jsonify(error="Введите имя, описание или P-номер свойства."), 400
    search = current_property_search()
    if search is None:
        return jsonify(error="Справочник свойств пока загружается. Повторите поиск чуть позже."), 503
    return jsonify(properties=search.search(terms, free=mode == "free"))


def scan_key(info):
    return json.dumps((info["pageid"], info["revision"], sorted(info["redirects"])), ensure_ascii=False)


def rating_db():
    path = app.config["RATING_DB"]
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path)
    db.execute("""CREATE TABLE IF NOT EXISTS ratings (
        key TEXT NOT NULL, kind TEXT NOT NULL, saved_at INTEGER NOT NULL, data BLOB NOT NULL, PRIMARY KEY (key, kind)
    )""")
    db.execute("CREATE INDEX IF NOT EXISTS ratings_saved ON ratings(saved_at)")
    return db


@app.get("/api/statistics")
def statistics():
    if not owner_request():
        return jsonify(error="Статистика доступна только владельцу сайта."), 403
    offset = request.args.get("offset", 0, type=int)
    if not 0 <= offset <= 2**31 - 1:
        return jsonify(error="Некорректное смещение."), 400
    with JOBS_LOCK:
        active = {key for key, job in JOBS.items() if job["state"] in {"queued", "running"}}
    page = request_history().page(offset, active)
    # Only the current container knows which ratings are still available.
    keys = list({row["rating_key"] for row in page["rows"]})
    if keys:
        placeholders = ",".join("?" for _ in keys)
        with closing(rating_db()) as db:
            saved = dict(db.execute(f"""SELECT key, saved_at FROM ratings
                WHERE kind='result' AND saved_at>? AND key IN ({placeholders})""",
                (time.time() - RATING_MAX_AGE, *keys)))
        for row in page["rows"]:
            timestamp = saved.get(row.pop("rating_key"))
            row["savedAt"] = timestamp
            row["expiresAt"] = timestamp + RATING_MAX_AGE if timestamp else None
    return jsonify(page)


def purge_expired():
    now = time.monotonic()
    with JOBS_LOCK:
        for job_id in list(JOBS):
            if JOBS[job_id].get("expires", float("inf")) <= now:
                del JOBS[job_id]
    with closing(rating_db()) as db, db:
        db.execute("DELETE FROM ratings WHERE kind!='qids' AND saved_at <= ?", (time.time() - RATING_MAX_AGE,))
        db.execute("""DELETE FROM ratings WHERE kind='qids' AND NOT EXISTS (
            SELECT 1 FROM ratings AS progress WHERE progress.key=ratings.key AND progress.kind='checkpoint')""")
    cutoff = time.time() - 2 * AUTO_INTERVAL
    with closing(popular_db()) as db, db:
        for table in ("inclusions", "card_checks"):
            db.execute(f"DELETE FROM {table} WHERE checked_at <= ?", (cutoff,))


def has_checkpoint(key):
    with closing(rating_db()) as db:
        return db.execute("SELECT 1 FROM ratings WHERE key=? AND kind='checkpoint' AND saved_at>?",
                          (key, time.time() - RATING_MAX_AGE)).fetchone() is not None


def pack(data):
    return zlib.compress(json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode(), level=1)


def unpack(value):
    return json.loads(zlib.decompress(value))


def read_rating(key, kind):
    with closing(rating_db()) as db:
        record = db.execute("SELECT saved_at, data FROM ratings WHERE key=? AND kind=? AND saved_at>?",
                            (key, kind, time.time() - RATING_MAX_AGE)).fetchone()
        if not record:
            return None, None
        data = unpack(record[1])
        if kind == "checkpoint":
            ids = db.execute("SELECT data FROM ratings WHERE key=? AND kind='qids'", (key,)).fetchone()
            if not ids:
                return None, None
            data["qids"] = unpack(ids[0])
        return data, record[0]


def save_rating(key, kind, data):
    saved_at = int(time.time())
    # The QID list is immutable for the duration of a scan.
    qids = None
    if kind == "checkpoint":
        data = data.copy()
        qids = data.pop("qids")
    payload = pack(data)
    with closing(rating_db()) as db, db:
        insert = "INSERT OR REPLACE INTO ratings VALUES (?, ?, ?, ?)"
        if qids is not None and not data["completed"]:
            db.execute(insert, (key, "qids", saved_at, pack(qids)))
        db.execute(insert, (key, kind, saved_at, payload))
        if kind == "result":
            db.execute("DELETE FROM ratings WHERE key=? AND kind IN ('checkpoint','qids')", (key,))
    return saved_at, payload


@app.get("/api/rating")
def cached_rating():
    info = card_info(request.args.get("title", ""))
    if request.args.get("revision", type=int) != info["revision"]:
        return jsonify(result=None)
    key = scan_key(info)
    result, checked_at = read_rating(key, "result")
    if result:
        request_history().cache_hit(request.headers.get("X-Card-Request"), key)
        apply_property_index(result)
    return jsonify(result=result, checkedAt=checked_at, resumable=has_checkpoint(key))


def apply_property_index(result):
    """Keep scan counts but use current labels, descriptions and groups."""
    index = property_cache.read()[0]
    if not index or not result["properties"]:
        return
    counts = {prop["id"]: prop["items"] for prop in result["properties"]}
    current = {prop["id"]: prop for prop in property_details(counts, index)}
    result["properties"] = [current[p["id"]] if p["id"] in index else p for p in result["properties"]]
    if counts.keys() <= index.keys():
        result.pop("labelsUnavailable", None)


def execute_scan(job_id, info, resume, history=None):
    history = history or standalone_history()
    reading = False

    def update(**values):
        with JOBS_LOCK:
            JOBS[job_id].update(values)
        if "state" in values:
            history.status(job_id, values["state"])

    def progress(step):
        nonlocal reading
        if not reading and step["stage"] == "properties":
            reading = True
            history.reading(job_id)
        update(progress=step)

    update(state="running", progress={"stage": "articles", "articles": 0})
    title = template_name(info["title"])
    key = scan_key(info)
    article_total = None
    try:
        checkpoint = read_rating(key, "checkpoint")[0] if resume else None
        if not checkpoint:
            try:
                cached = cached_inclusions(title)
                article_total = cached[1] if cached else refresh_inclusions(title, HEAVY_INTERVAL)[1]
            except (WikiError, sqlite3.Error) as exc:
                app.logger.warning("Unable to estimate article count for %s: %s", info["title"], exc)
        result = scan(info, progress, article_total, lambda: property_cache.read()[0],
                      resume=checkpoint, save=lambda data: save_rating(key, "checkpoint", data))
        checked_at, payload = save_rating(key, "result", result)
    except WikiError as exc:
        try:
            resumable = has_checkpoint(key)
        except sqlite3.Error:
            resumable = False
        update(state="failed", error=str(exc), resumable=resumable, expires=time.monotonic() + TTL)
    except Exception:
        app.logger.exception("Scan failed for %s", info["title"])
        update(state="failed", error="Произошла ошибка при сканировании. Попробуйте ещё раз.", expires=time.monotonic() + TTL)
    else:
        update(state="done", payload=payload, checkedAt=checked_at, expires=time.monotonic() + TTL)


@app.post("/api/scan")
def start_scan():
    data = request.get_json(silent=True)
    title = data.get("title") if isinstance(data, dict) else None
    if not isinstance(title, str):
        raise WikiError("Введите название шаблона.")
    info = card_info(title)
    if "revision" in data and data["revision"] != info["revision"]:
        raise WikiError("Шаблон изменился. Загрузите его заново перед сканированием.")
    if not requested_card(info)["supported"]:
        raise WikiError("Сканирование доступно для шаблонов на базе «Карточки».")
    force = data.get("force") is True
    token = request.headers.get("X-Card-Request")
    property_cache.read(refresh=True)
    key = scan_key(info)
    history = request_history()
    result = None
    with JOBS_LOCK:
        running = {job["key"]: job_id for job_id, job in JOBS.items() if job["state"] in {"queued", "running"}}
        shared_id = running.get(key)
        if not shared_id:
            resume = not force and has_checkpoint(key)
            if not force and not resume:
                result, checked_at = read_rating(key, "result")
            if result is None:
                if len(running) >= 8:
                    return jsonify(error="Очередь сканирования занята. Повторите запрос позже."), 503
                job_id = str(uuid4())
                JOBS[job_id] = {"key": key, "state": "queued", "progress": {"stage": "queued"}}
    # Keep network database calls outside the scan queue lock.
    if shared_id:
        history.attach(token, title, key, shared_id, shared=True)
        return jsonify(id=shared_id), 202
    if result is not None:
        history.cache_hit(token, key)
        apply_property_index(result)
        return jsonify(result=result, checkedAt=checked_at)
    history.attach(token, template_name(info["title"]), key, job_id)
    WORKERS.submit(execute_scan, job_id, info, resume, history=history)
    return jsonify(id=job_id), 202


@app.get("/api/scan/<uuid:job_id>")
def scan_status(job_id):
    with JOBS_LOCK:
        active = JOBS.get(str(job_id))
        if not active or active.get("expires", float("inf")) < time.monotonic():
            return jsonify(error="Результат устарел. Запустите сканирование ещё раз."), 404
        values = {key: active[key] for key in ("state", "progress", "checkedAt", "error", "resumable") if key in active}
        payload = active.get("payload")
    if payload is not None:
        values["result"] = unpack(payload)
    return jsonify(values)
