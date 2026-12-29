from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from kartoteka import app as service
from kartoteka.snapshot import Snapshot


class UpdateTests(TestCase):
    def test_background_index_is_reused_and_tracks_new_snapshots(self):
        source = {"P18": {"label": "Изображение"}}
        with (
            patch.object(service, "property_search", None),
            patch.object(service.property_cache, "read", return_value=(source, 1, False)) as read,
            patch.object(service.catalog_cache, "read", return_value=(None, None, True)),
            patch.object(service.external_links_cache, "read"),
            patch.object(service, "PropertySearch", wraps=service.PropertySearch) as build,
        ):
            service.refresh_shared_data()
            build.assert_called_once_with(source)
            client = service.app.test_client()
            query = {"mode": "free", "terms": ["P18"]}
            url = "/api/properties/search"
            self.assertEqual(client.post(url, json=query).json["properties"][0]["label"], "Изображение")
            service.refresh_shared_data()
            build.assert_called_once()
            read.return_value = ({"P18": {"label": "Фото"}}, 2, False)
            self.assertEqual(client.post(url, json=query).json["properties"][0]["label"], "Фото")
            self.assertEqual(build.call_count, 2)
            read.return_value = (None, None, True)
            self.assertEqual(client.post(url, json=query).status_code, 503)

    def test_manual_refresh_does_not_change_automatic_interval(self):
        fetch = Mock(return_value={"value": 1})
        with TemporaryDirectory() as temp, ThreadPoolExecutor(max_workers=1) as pool, patch("kartoteka.snapshot.time.time") as clock:
            clock.return_value = 1000000
            cache = Snapshot(Path(temp) / "data.json", service.AUTO_INTERVAL, fetch, pool,
                             min_age=service.LIGHT_INTERVAL)
            cache.read(refresh=True, wait_for_first=True)
            clock.return_value += 12 * 3600 - 1
            self.assertFalse(cache.read(force=True)[2])
            clock.return_value += 1
            self.assertFalse(cache.read(refresh=True)[2])
            self.assertTrue(cache.read(force=True)[2])
            pool.submit(lambda: None).result()
            self.assertEqual(fetch.call_count, 2)
            clock.return_value += 7 * 86400 - 1
            self.assertFalse(cache.read(refresh=True)[2])
            clock.return_value += 1
            self.assertTrue(cache.read(refresh=True)[2])
        self.assertEqual(fetch.call_count, 3)

    def test_updates_and_cached_property_labels(self):
        info = {"pageid": 1, "title": "Шаблон:Книга", "revision": 31, "redirects": []}
        index = {"P50": {"label": "Автор", "description": "Создатель книги"}}
        with (
            TemporaryDirectory() as temp,
            patch.dict(service.app.config, RATING_DB=Path(temp) / "ratings.db", POPULAR_DB=Path(temp) / "popular.db"),
            patch.object(service, "card_info", return_value=info),
            patch.object(service.catalog_cache, "read", return_value=({"popular": ["Книга"]}, None, False)),
            patch.object(service.property_cache, "read", return_value=(index, None, False)),
        ):
            client = service.app.test_client()
            saved = {"properties": [{"id": "P50", "items": 5, "label": "Старое"}]}
            stamp, _ = service.save_rating(service.scan_key(info), "result", saved)
            status = client.get("/api/updates?title=Книга").get_json()
            for key in ("properties", "external", "catalog", "checks", "counts"):
                self.assertEqual(status[key]["autoInterval"], 7 * 86400)
            for key in ("rating", "inclusions"):
                self.assertIsNone(status[key]["autoInterval"])
            for key in ("external", "catalog", "inclusions"):
                self.assertEqual(status[key]["interval"], 12 * 3600)
            for key in ("properties", "checks", "counts"):
                self.assertEqual(status[key]["interval"], 24 * 3600)
            self.assertEqual(status["rating"]["nextAt"], stamp)
            self.assertEqual(client.post("/api/updates/unknown").status_code, 404)
            rating = client.get("/api/rating?title=Книга&revision=31").get_json()
            self.assertEqual(rating["checkedAt"], stamp)
            self.assertEqual(rating["result"]["properties"], [{"id": "P50", "items": 5, **index["P50"]}])
