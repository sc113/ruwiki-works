import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from kartoteka import app as service
from kartoteka.activity import PAGE_SIZE


class CardActivityTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.dict(service.app.config, RATING_DB=root / "ratings.db", POPULAR_DB=root / "popular.db"))
        self.info = {"pageid": 42, "title": "Шаблон:Книга", "redirects": [], "revision": 17}
        self.enterContext(patch.object(service, "card_info", return_value=self.info))
        self.enterContext(patch.object(service, "requested_card", return_value={"supported": True}))
        self.enterContext(patch.object(service, "cached_inclusions", return_value=(2, 2, 1)))
        self.enterContext(patch.object(service.property_cache, "read", return_value=({}, 1, False)))
        self.enterContext(patch.object(service, "JOBS", {}))
        self.submit = self.enterContext(patch.object(service.WORKERS, "submit"))
        self.client = service.app.test_client()

    def open_card(self):
        token = self.client.get("/api/template?title=Книга").json["requestId"]
        return {"X-Card-Request": token}

    def stats(self, offset=0):
        return self.client.get(f"/api/statistics?offset={offset}", environ_overrides={"kartoteka.csrf": "ok"}).json

    def test_journal_is_private_and_excludes_background_checks(self):
        service.store_card_checks([("Книга", 17, "supported")])
        self.assertEqual(self.stats()["total"], 0)
        self.open_card()
        self.assertEqual(self.client.get("/api/statistics", headers={"X-CSRF-Token": "ok"}).status_code, 403)
        row, = self.stats()["rows"]
        self.assertEqual((row["title"], row["state"], row["readAt"]), ("Книга", "opened", None))
        self.assertFalse({"token", "job_id", "rating_key"} & row.keys())

    def test_one_scan_shared_by_two_openings_and_then_cached(self):
        first, second = self.open_card(), self.open_card()
        body = {"title": "Книга"}
        start = self.client.post("/api/scan", json=body, headers=first)
        self.assertEqual(self.client.post("/api/scan", json=body, headers=second).json, start.json)
        self.submit.assert_called_once()
        self.assertEqual(self.stats()["reads"], 0)

        def scan(info, progress, *args, **kwargs):
            progress({"stage": "articles"})
            self.assertEqual(self.stats()["reads"], 0)
            for _ in range(2):
                progress({"stage": "properties"})
            return {"properties": [], "articles": 2, "items": 2}

        with patch.object(service, "scan", side_effect=scan):
            service.execute_scan(start.json["id"], self.info, False)
        third = self.open_card()
        for _ in range(2):
            self.client.get("/api/rating?title=Книга&revision=17", headers=third)
        stats = self.stats()
        self.assertEqual((stats["total"], stats["cards"], stats["reads"], stats["hits"]), (3, 1, 1, 1))
        cached, shared, original = stats["rows"]
        self.assertTrue(cached["cached"])
        self.assertEqual(shared["state"], "shared")
        self.assertIsNone(shared["readAt"])
        self.assertEqual(original["state"], "done")
        self.assertGreater(original["expiresAt"], time.time())

    def test_failure_before_wikidata_is_distinct_from_failed_read(self):
        def broken_scan(info, progress, *args, **kwargs):
            if read:
                progress({"stage": "properties"})
            raise service.WikiError("Ошибка")

        headers = self.open_card()
        for read in (False, True):
            start = self.client.post("/api/scan", json={"title": "Книга"}, headers=headers)
            with patch.object(service, "scan", side_effect=broken_scan):
                service.execute_scan(start.json["id"], self.info, False)
        newer, older = self.stats()["rows"]
        self.assertEqual(newer["state"], "failed")
        self.assertIsNotNone(newer["readAt"])
        self.assertIsNone(older["readAt"])

    def test_history_outlives_the_24_hour_rating(self):
        key = service.scan_key(self.info)
        start = int(time.time())
        with patch.object(time, "time", return_value=start):
            self.open_card()
            service.save_rating(key, "result", {"properties": []})
            self.assertEqual(self.stats()["rows"][0]["expiresAt"], start + 86400)
        with patch.object(time, "time", return_value=start + 86400):
            self.assertIsNone(service.read_rating(key, "result")[0])
            self.assertIsNone(self.stats()["rows"][0]["expiresAt"])
        with patch.object(time, "time", return_value=start + 31 * 86400 - 1):
            service.standalone_history().purge()
            self.assertEqual(self.stats()["total"], 1)
        with patch.object(time, "time", return_value=start + 31 * 86400):
            self.assertEqual(self.stats()["total"], 0)
            service.standalone_history().purge()
        self.assertEqual(self.stats()["total"], 0)

    def test_pagination(self):
        for _ in range(PAGE_SIZE + 1):
            self.open_card()
        self.assertEqual(len(self.stats()["rows"]), PAGE_SIZE)
        self.assertEqual(len(self.stats(PAGE_SIZE)["rows"]), 1)
