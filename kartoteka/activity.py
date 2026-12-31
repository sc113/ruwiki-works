"""Anonymous history of card requests and Wikidata scans."""

import logging
import time
from functools import lru_cache
from threading import Lock
from uuid import uuid4

from sqlalchemy import (
    BigInteger, Column, Integer, MetaData, String, Table, Text, URL, create_engine, func, select,
)
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.pool import NullPool


LOG = logging.getLogger(__name__)
WINDOW = 31 * 86400
PAGE_SIZE = 50
LOCAL_LOCK = Lock()

card_requests = Table(
    "kartoteka_requests", MetaData(),
    Column("id", Integer, primary_key=True),
    Column("token", String(32), nullable=False, unique=True),
    Column("requested_at", BigInteger, nullable=False, index=True),
    Column("title", String(255), nullable=False),
    Column("rating_key", Text, nullable=False),
    Column("cached", Integer, nullable=False, default=0),
    Column("job_id", String(36), unique=True),
    Column("wd_at", BigInteger),
    Column("state", String(16), nullable=False, default="opened"),
)


@lru_cache(maxsize=1)
def local_history(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    engine = create_engine(URL.create("sqlite", database=str(path)), poolclass=NullPool)
    with LOCAL_LOCK:
        return RequestHistory(engine)


class RequestHistory:
    def __init__(self, engine):
        self.engine = engine
        card_requests.create(engine, checkfirst=True)

    def write(self, statement):
        # A busy statistics database must not interrupt a card lookup or a scan.
        try:
            with self.engine.begin() as conn:
                return conn.execute(statement).rowcount
        except SQLAlchemyError:
            LOG.warning("Unable to record card activity", exc_info=True)
            return None

    def purge(self):
        self.write(card_requests.delete().where(card_requests.c.requested_at <= int(time.time()) - WINDOW))

    def open(self, title, key):
        token = uuid4().hex
        self.write(card_requests.insert().values(token=token, requested_at=int(time.time()), title=title, rating_key=key))
        return token

    @staticmethod
    def pending(token, key):
        c = card_requests.c
        return card_requests.update().where(c.token == token, c.rating_key == key, c.job_id.is_(None))

    def cache_hit(self, token, key):
        if token:
            self.write(self.pending(token, key).values(cached=1))

    def attach(self, token, title, key, job_id, *, shared=False):
        if shared:
            self.write(self.pending(token, key).values(state="shared"))
            return
        changed = self.write(self.pending(token, key).values(job_id=job_id, state="queued"))
        if changed == 0:
            # A repeated scan or a direct API call starts its own row.
            self.write(card_requests.insert().values(
                token=uuid4().hex, requested_at=int(time.time()), title=title,
                rating_key=key, job_id=job_id, state="queued",
            ))

    def reading(self, job_id):
        self.write(card_requests.update().where(card_requests.c.job_id == job_id).values(wd_at=int(time.time())))

    def status(self, job_id, state):
        self.write(card_requests.update().where(card_requests.c.job_id == job_id).values(state=state))

    def page(self, offset, active):
        c = card_requests.c
        recent = c.requested_at > int(time.time()) - WINDOW
        totals = select(func.count().label("total"), func.count(c.title.distinct()).label("cards"),
                        func.count(c.wd_at).label("reads"), func.count(func.nullif(c.cached, 0)).label("hits"))
        page = select(c.requested_at.label("requestedAt"), c.title, c.cached, c.state,
                      c.wd_at.label("readAt"), c.job_id, c.rating_key).where(recent)
        with self.engine.connect() as conn:
            summary = conn.execute(totals.where(recent)).mappings().one()
            rows = conn.execute(page.order_by(c.requested_at.desc(), c.id.desc()).limit(PAGE_SIZE).offset(offset))
            entries = [dict(row) for row in rows.mappings()]
        for item in entries:
            job_id = item.pop("job_id")
            if item["state"] in {"queued", "running"} and job_id not in active:
                item["state"] = "interrupted"
        return dict(summary) | {"rows": entries, "pageSize": PAGE_SIZE}
