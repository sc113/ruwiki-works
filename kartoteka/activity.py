"""Short-lived, anonymous history of card requests and Wikidata scans."""

import logging
import sqlite3
import time
from contextlib import closing
from uuid import uuid4


LOG = logging.getLogger(__name__)
WINDOW = 86400
PAGE_SIZE = 50


def create_history(db):
    db.execute("""CREATE TABLE IF NOT EXISTS card_requests (
        token TEXT PRIMARY KEY, requested_at INTEGER NOT NULL, title TEXT NOT NULL, rating_key TEXT NOT NULL,
        cached INTEGER NOT NULL DEFAULT 0, job_id TEXT UNIQUE, wd_at INTEGER, state TEXT NOT NULL DEFAULT 'opened'
    )""")
    db.execute("CREATE INDEX IF NOT EXISTS requests_time ON card_requests(requested_at)")


class RequestHistory:
    def __init__(self, connect):
        self.connect = connect

    def write(self, query, args):
        # A busy statistics database must not interrupt a card lookup or a scan.
        try:
            with closing(self.connect()) as db, db:
                return db.execute(query, args).rowcount
        except (OSError, sqlite3.Error):
            LOG.warning("Unable to record card activity", exc_info=True)
            return None

    def open(self, title, key):
        token = uuid4().hex
        self.write("INSERT INTO card_requests(token, requested_at, title, rating_key) VALUES (?, ?, ?, ?)",
                   (token, int(time.time()), title, key))
        return token

    def cache_hit(self, token, key):
        if token:
            self.write("UPDATE card_requests SET cached=1 WHERE token=? AND rating_key=? AND job_id IS NULL",
                       (token, key))

    def attach(self, token, title, key, job_id, *, shared=False):
        if shared:
            self.write("""UPDATE card_requests SET state='shared'
                          WHERE token=? AND rating_key=? AND job_id IS NULL""", (token, key))
            return
        changed = self.write("""UPDATE card_requests SET job_id=?, state='queued'
                                WHERE token=? AND rating_key=? AND job_id IS NULL""", (job_id, token, key))
        if changed == 0:
            # A repeated scan or a direct API call starts its own row.
            self.write("""INSERT INTO card_requests(token, requested_at, title, rating_key, job_id, state)
                          VALUES (?, ?, ?, ?, ?, 'queued')""", (uuid4().hex, int(time.time()), title, key, job_id))

    def reading(self, job_id):
        self.write("UPDATE card_requests SET wd_at=? WHERE job_id=?", (int(time.time()), job_id))

    def status(self, job_id, state):
        self.write("UPDATE card_requests SET state=? WHERE job_id=?", (state, job_id))

    def page(self, offset, rating_lifetime, active):
        now = int(time.time())
        since = now - WINDOW
        with closing(self.connect()) as db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN")
            summary = db.execute("""SELECT count(*) AS total, count(DISTINCT title) AS cards,
                count(wd_at) AS reads, count(*) FILTER (WHERE cached=1) AS hits
                FROM card_requests WHERE requested_at>?""", (since,)).fetchone()
            rows = db.execute("""SELECT q.requested_at AS requestedAt, q.title, q.cached,
                q.state, q.wd_at AS readAt, q.job_id, r.saved_at AS savedAt
                FROM card_requests q LEFT JOIN ratings r
                ON r.key=q.rating_key AND r.kind='result' AND r.saved_at>?
                WHERE q.requested_at>? ORDER BY q.requested_at DESC, q.rowid DESC LIMIT ? OFFSET ?""",
                (now - rating_lifetime, since, PAGE_SIZE, offset))
            entries = []
            for row in rows:
                item = dict(row)
                job_id = item.pop("job_id")
                if item["state"] in {"queued", "running"} and job_id not in active:
                    item["state"] = "interrupted"
                item["expiresAt"] = item["savedAt"] + rating_lifetime if item["savedAt"] else None
                entries.append(item)
        return dict(summary) | {"rows": entries, "pageSize": PAGE_SIZE}
