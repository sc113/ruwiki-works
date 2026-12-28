"""Публикация карты и ручной отбор страниц через общую сессию владельца."""

import base64
import gzip
import hashlib
import json
import os
import re
import zlib
from pathlib import Path
from threading import Lock

from flask import Response, abort, jsonify, redirect, request, session, url_for

from .auth import authenticated_admin, csrf_token
from .bundle import SITE, render

SELECTION = "rulesmap:selection"


def read_snapshot(source):
    raw = gzip.decompress(source.read_bytes()) if source.suffix == ".gz" else source.read_bytes()
    marker = b"window.RULESMAP="
    start = raw.index(marker) + len(marker)
    data, _ = json.JSONDecoder().raw_decode(raw[start:].decode("utf-8"))
    if not isinstance(data, dict) or not data.get("pages") or not isinstance(data.get("exclusionIndex"), dict):
        raise ValueError("Incomplete map")
    return data


def prepare(data):
    # Из сохранённой публикации брать только JSON, интерфейс всегда из текущего образа.
    html = render(data).encode("utf-8")
    hashes = [
        "'sha256-" + base64.b64encode(hashlib.sha256(script).digest()).decode() + "'"
        for script in re.findall(b"<script>(.*?)</script>", html, re.S)
    ]
    titles = {p["id"]: ("" if p["ns"] == 104 else "Википедия:") + p["title"] for p in data["pages"]}
    for branches in data["exclusionIndex"].values():
        for branch in branches:
            for page_id, tail in zip(branch.get("ids", []), branch["tails"]):
                titles[page_id] = branch["root"] + tail
    return html, gzip.compress(html, compresslevel=5, mtime=0), " ".join(hashes), titles


def register_map(app):
    home = os.environ.get("TOOL_DATA_DIR")
    if home:
        live = Path(home) / "rulesmap" / "live"
        sources = [live / "index.html.gz", live / "previous.html.gz", Path("/opt/rulesmap/index.html.gz")]
    else:
        sources = [SITE / "data" / "pages.js"]
    store = app.extensions["store"]
    lock = Lock()
    current = version = None

    def snapshot():
        nonlocal current, version
        with lock:
            for source in sources:
                try:
                    info = source.stat()
                    key = (source, info.st_ino, info.st_mtime_ns, info.st_size)
                    if key != version:
                        current = prepare(read_snapshot(source))
                        version = key
                    break
                except (OSError, EOFError, ValueError, zlib.error, KeyError, TypeError):
                    if current is not None:
                        break
            if current is None:
                abort(503, "Снимок карты пока недоступен.")
            return current

    def owner():
        return authenticated_admin() and not session.get("admin_preview")

    @app.get("/rules-map", strict_slashes=False)
    def rules_map():
        if not home and not sources[0].is_file():
            return redirect("https://ruwiki-works.toolforge.org/rules-map")
        html, packed, hashes, _ = snapshot()
        compressed = request.accept_encodings["gzip"] > 0
        response = Response(packed if compressed else html, mimetype="text/html")
        response.headers.update({
            "Vary": "Accept-Encoding",
            "Cache-Control": "no-cache",
            "Referrer-Policy": "no-referrer",
            "Content-Security-Policy": (
                "default-src 'none'; script-src " + hashes + "; style-src 'unsafe-inline'; "
                "img-src data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
            ),
        })
        if compressed:
            response.headers["Content-Encoding"] = "gzip"
        response.add_etag()
        return response.make_conditional(request)

    @app.get("/rules-map/admin", strict_slashes=False)
    def rules_map_admin():
        if owner():
            return redirect(url_for("rules_map"))
        if session.get("username") or not app.extensions["settings"].admin_username:
            abort(403)
        return redirect(url_for("map_login"))

    @app.get("/rules-map/api/selection")
    def rules_map_selection():
        if not owner():
            return jsonify(admin=False)
        return jsonify(admin=True, csrf=csrf_token(), choices=store.get_state(SELECTION, {}))

    @app.post("/rules-map/api/selection")
    def rules_map_update():
        if not owner():
            abort(403)
        page_id = request.form.get("page", type=int)
        mode = request.form.get("mode")
        if not page_id or page_id < 1 or mode not in {"auto", "include", "exclude"}:
            abort(400)
        titles = snapshot()[3]
        if page_id not in titles or titles[page_id] != request.form.get("title"):
            abort(409)
        store.patch_state(SELECTION, {str(page_id): mode})
        return jsonify(page=page_id, mode=mode)
