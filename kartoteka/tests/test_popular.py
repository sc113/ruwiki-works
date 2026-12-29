import json
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from kartoteka import app as service
from kartoteka import wiki
from kartoteka.snapshot import Snapshot


class PopularCardsTests(unittest.TestCase):
    def test_batch_checks_use_one_parse_for_a_redirect_and_store_together(self):
        response = {"query": {
            "redirects": [{"from": "Шаблон:Личность", "to": "Шаблон:Персона"}],
            "pages": [{"title": "Шаблон:Персона", "revisions": [
                {"revid": 41, "slots": {"main": {"content": "{{Карточка}}"}}}
            ]}],
        }}
        with (patch.object(wiki, "api", return_value=response),
              patch.object(wiki, "parser_context", return_value=()),
              patch.object(wiki, "analyze", return_value={"supported": True}) as analyze,
              patch.object(service, "store_card_checks") as store):
            service.load_popular_classifications(["Персона", "Личность"])
            analyze.assert_called_once_with("{{Карточка}}")
            store.assert_called_once_with([("Персона", 41, "supported"), ("Личность", 41, "supported")])

    def test_rank_uses_mediawiki_order_and_only_catalog_templates(self):
        batches = [
            {"continue": {"continue": "-||", "cmcontinue": "next", "qpoffset": 3},
             "query": {"categorymembers": [{"title": "Шаблон:Книга"}], "querypage": {"results": [
                 {"ns": 828, "title": "Модуль:Проверка"},
                 {"ns": 10, "title": "Шаблон:Вне каталога"},
                 {"ns": 10, "title": "Шаблон:Персона"},
             ]}}},
            {"query": {
                "categorymembers": [{"title": "Шаблон:Персона"}, {"title": "Шаблон:Минерал"}],
                "querypage": {"results": [
                    {"ns": 10, "title": "Шаблон:Книга"},
                    {"ns": 10, "title": "Шаблон:Минерал"},
                ]},
            }},
        ]
        with patch.object(wiki, "api", side_effect=batches) as api:
            self.assertEqual(wiki.fetch_card_catalog(), {
                "titles": ["Книга", "Персона", "Минерал"],
                "popular": ["Персона", "Книга", "Минерал"],
            })
            self.assertEqual(api.call_count, 2)
            self.assertEqual(api.call_args.kwargs["qpoffset"], 3)
            self.assertEqual(api.call_args.kwargs["cmcontinue"], "next")

    def test_quarry_supplements_mediawiki_without_reordering_or_adding_non_catalog_pages(self):
        batch = {"query": {
            "categorymembers": [{"title": "Шаблон:" + title} for title in ("А", "Б", "В", "Г")],
            "querypage": {"results": [{"ns": 10, "title": "Шаблон:В"}]},
        }}
        result = {"headers": ["Шаблон", "Включений", "Дата создания"], "rows": [
            ["[[Шаблон:Вне каталога|Вне каталога]]", 999],
            ["[[Шаблон:А|А]] <small>doc</small>", 20],
            ["[[Шаблон:Б|Б]]", 50],
            ["[[Шаблон:В|В]]", 10],
        ]}
        with (patch.object(wiki, "POPULAR_LIMIT", 2), patch.object(wiki, "api", return_value=batch),
              patch.object(wiki, "get_json", return_value=result) as fetch):
            self.assertEqual(wiki.fetch_card_catalog()["popular"], ["В", "Б", "А"])
            fetch.assert_called_once_with(wiki.CARD_QUERY, {})
            fetch.side_effect = wiki.WikiError("Недоступно")
            with self.assertLogs("kartoteka.wiki", level="WARNING"):
                self.assertEqual(wiki.fetch_card_catalog()["popular"], ["В"])

    def test_popular_limit_applies_to_supported_cards_only(self):
        titles = [f"Шаблон {i}" for i in range(305)]
        with TemporaryDirectory() as temp, patch.dict(service.app.config, POPULAR_DB=Path(temp) / "test.db"):
            service.store_card_checks([(titles[0], 1, "failed"), (titles[2], 1, "unsupported")])
            service.store_card_checks((name, 1, "supported") for name in titles[3:])
            candidates, checked = service.popular_window(titles)
            self.assertEqual(candidates, titles[:302])
            self.assertNotIn(titles[1], checked)
            service.store_card_checks([(titles[1], 1, "unsupported")])
            candidates, checked = service.popular_window(titles)
            self.assertEqual(checked, titles[:303])
            self.assertEqual(candidates, checked)
            snapshot = service.popular_snapshot(checked)
            self.assertEqual(len(checked) - len(snapshot["unsupported"]) - len(snapshot["parseFailed"]), 300)

    def test_article_count_is_limited_to_main_namespace(self):
        with patch.object(wiki, "get_json", return_value={"transclusions": {"all": 33}}) as get_json:
            self.assertEqual(wiki.article_transclusions("Персона")["all"], 33)
            get_json.assert_called_once_with(wiki.LINK_COUNT, {
                "page": "Шаблон:Персона", "project": "ru.wikipedia.org", "namespaces": "0",
            })

    def test_popular_snapshot_only_reads_requested_titles_across_batches(self):
        names = [f"Имя {i}" for i in range(510)] + ["Д'Артаньян"]
        with TemporaryDirectory() as temp, patch.dict(service.app.config, POPULAR_DB=Path(temp) / "counts.db"):
            service.store_card_checks((name, 1, "failed") for name in [*names, "Лишний"])
            self.assertEqual(service.popular_snapshot([])["parseFailed"], [])
            result = service.popular_snapshot([*names, names[0]])
            self.assertCountEqual(result["parseFailed"], names)
            self.assertEqual(result["counts"], {})

    def test_template_and_redirect_have_separate_cached_direct_and_total_counts(self):
        with (
            TemporaryDirectory() as temp,
            patch.dict(service.app.config, POPULAR_DB=Path(temp) / "counts.sqlite3"),
            patch.object(service, "article_transclusions", side_effect=[{"all": 10, "direct": 7}, {"all": 3, "direct": 3}]) as counts,
        ):
            client = service.app.test_client()
            for _ in range(2):
                self.assertEqual(client.get("/api/template/inclusions", query_string={"title": "Шаблон:Персона"}).json,
                                 {"articles": 7, "total": 10})
                self.assertEqual(client.get("/api/template/inclusions", query_string={"title": "Шаблон:Личность"}).json,
                                 {"articles": 3, "total": 3})
            self.assertEqual([call.args[0] for call in counts.call_args_list], ["Персона", "Личность"])
            self.assertEqual(service.popular_snapshot(["Персона"])["counts"]["Персона"]["articles"], 10)
            with patch.object(service.time, "time", return_value=time.time() + 86401):
                counts.side_effect = service.WikiError("Link Count недоступен.")
                self.assertEqual(client.get("/api/template/inclusions?title=Персона").json,
                                 {"articles": 7, "total": 10, "stale": True})

    def test_counts_refresh_automatically_and_reuse_values_for_seven_days(self):
        titles = [f"Шаблон {index}" for index in range(100)]
        job = Mock()
        job.is_alive.return_value = True
        with (
            TemporaryDirectory() as temp,
            patch.multiple(service, popular_job=None, popular_retry_after=0),
            patch.dict(service.app.config),
            patch.object(service, "start_refresh", return_value=job) as submit,
            patch.object(service, "card_catalog", return_value=({"popular": titles, "titles": titles + ["Ещё один"]}, 100, False)),
            patch.object(service, "article_transclusions", return_value={"all": 12, "direct": 10}) as fetch,
            patch.object(service, "classify_popular", return_value=False),
        ):
            service.app.config["POPULAR_DB"] = Path(temp) / "counts.sqlite3"
            client = service.app.test_client()
            service.store_card_checks((title, 1, "supported") for title in titles)
            start = client.get("/api/popular").json
            self.assertEqual(start["titles"], titles)
            self.assertEqual(start["catalogCount"], 101)
            self.assertEqual(start["checkedAt"], 100)
            self.assertTrue(start["refreshing"])
            submit.assert_called_once_with(service.load_popular_counts, titles, service.HEAVY_INTERVAL)
            self.assertTrue(client.get("/api/popular").json["refreshing"])
            submit.assert_called_once()
            service.load_popular_counts(titles)
            self.assertEqual(client.get("/api/template/inclusions?title=Шаблон 1").json, {"articles": 10, "total": 12})
            self.assertEqual(fetch.call_count, len(titles))
            job.is_alive.return_value = False
            fresh = client.get("/api/popular").json
            stored = fresh["counts"]
            self.assertEqual([row["articles"] for row in stored.values()], [12] * 100)
            self.assertTrue(all(row["checkedAt"] for row in stored.values()))
            self.assertFalse(fresh["refreshing"])
            self.assertEqual(submit.call_count, 1)
            self.assertEqual(client.get("/api/popular/counts?size=300").status_code, 200)
            self.assertEqual(client.get("/api/popular/counts?size=301").status_code, 400)
            with patch.object(service.time, "time", return_value=max(row["checkedAt"] for row in stored.values()) + 7 * 86400):
                expired = client.get("/api/popular").json
                self.assertEqual(expired["counts"], stored)
                self.assertTrue(expired["refreshing"])
                self.assertEqual(submit.call_count, 2)
                submit.assert_called_with(service.load_popular_counts, titles, service.HEAVY_INTERVAL)

    def test_template_info_uses_revision_timestamp_with_redirect_continuation(self):
        pages = [
            [{"ns": 10, "title": "Шаблон:Персона", "pageid": 1,
              "revisions": [{"revid": 23, "timestamp": "2025-06-01T00:00:00Z", "slots": {"main": {"content": "text"}}}],
              "redirects": [{"title": "Шаблон:Личность"}]}],
            [{"ns": 10, "title": "Шаблон:Персона", "pageid": 1,
              "redirects": [{"title": "Шаблон:Infobox Person"}]}],
        ]
        with patch.object(wiki, "paginated", return_value=iter(pages)):
            info = wiki.lookup("Персона", -1)
        self.assertEqual(info["revision"], 23)
        self.assertEqual(info["source"]["text"], "text")
        self.assertEqual(info["modified"], "2025-06-01T00:00:00Z")
        self.assertEqual(info["redirects"], ["Шаблон:Личность", "Шаблон:Infobox Person"])
        with patch.object(service, "card_info", return_value=info):
            self.assertNotIn("source", service.app.test_client().get("/api/template?title=Персона").json)


class WikimediaRequestTests(unittest.TestCase):
    def test_rate_limit_returns_immediately_and_covers_both_wikimedia_sites(self):
        session = Mock()
        session.get.return_value = Mock(status_code=429, headers={"Retry-After": "60"})
        with (
            patch.object(wiki.HTTP, "session", session, create=True),
            patch.object(wiki, "NEXT_REQUEST", {"Wikimedia": 0}),
            patch.object(wiki, "COOLDOWNS", {}),
            patch("kartoteka.wiki.time.sleep") as sleep,
            patch("kartoteka.wiki.time.monotonic", return_value=10),
        ):
            for endpoint in (wiki.RU, wiki.WD):
                with self.assertRaises(wiki.WikiBusy) as error:
                    wiki.api(endpoint)
                self.assertEqual(error.exception.status, 429)
                self.assertEqual(error.exception.retry_after, 60)
            session.get.assert_called_once()
            sleep.assert_not_called()


class DiskSnapshotTests(unittest.TestCase):
    def test_incompatible_snapshots_are_not_served(self):
        with TemporaryDirectory() as temp:
            path = Path(temp) / "catalog.json"
            for version in (None, 42):
                path.write_text(json.dumps({"data": ["test"], "checkedAt": 5, "version": version}))
                self.assertEqual(Snapshot(path, 60, Mock(), Mock()).read(), (None, None, False))

    def test_force_refresh_bypasses_a_fresh_snapshot(self):
        with TemporaryDirectory() as temp, ThreadPoolExecutor(max_workers=1) as worker:
            cache = Snapshot(Path(temp) / "catalog.json", 86400, Mock(side_effect=[["old"], ["new"]]), worker)
            self.assertEqual(cache.read(refresh=True, wait_for_first=True)[0], ["old"])
            self.assertEqual(cache.read(force=True)[0], ["old"])
            worker.submit(lambda: None).result()
            self.assertEqual(cache.read()[0], ["new"])

    def test_reuses_saved_snapshot_and_serves_it_while_refreshing(self):
        first = {"P1": {"label": "Старое название"}}
        second = {"P1": {"label": "Новое название"}}
        with TemporaryDirectory() as temp, ThreadPoolExecutor(max_workers=1) as worker:
            path = Path(temp) / "properties.json"
            source = Mock(side_effect=[first, second])
            cache = Snapshot(path, 43200, source, worker)
            self.assertEqual(cache.read(refresh=True, wait_for_first=True)[0], first)
            cache = Snapshot(path, 43200, source, worker)
            data, checked_at, refreshing = cache.read(refresh=True)
            self.assertEqual(data, first)
            self.assertFalse(refreshing)
            source.assert_called_once()
            with patch("kartoteka.snapshot.time.time", return_value=checked_at + 43200):
                self.assertEqual(cache.read(refresh=True), (first, checked_at, True))
                worker.submit(lambda: None).result()
            self.assertEqual(cache.read()[0], second)
            self.assertEqual(source.call_count, 2)


class StoredRatingTests(unittest.TestCase):
    def test_checkpoint_keeps_one_qid_list_and_expires_with_progress(self):
        with (TemporaryDirectory() as temp,
              patch.dict(service.app.config, RATING_DB=Path(temp) / "ratings.db", POPULAR_DB=Path(temp) / "popular.db"),
              patch.object(service, "JOBS", {"old": {"expires": 0}, "active": {"state": "running"}})):
            progress = {"qids": [f"Q{i}" for i in range(1, 2001)], "completed": 0}
            stamp, _ = service.save_rating("a", "checkpoint", progress)
            progress["completed"] = 1000
            with patch.object(service.time, "time", return_value=stamp + 3600), patch.object(service, "pack", wraps=service.pack) as pack:
                service.save_rating("a", "checkpoint", progress)
                pack.assert_called_once_with({"completed": 1000})
            with patch.object(service.time, "time", return_value=stamp + service.RATING_MAX_AGE + 1):
                service.purge_expired()
                self.assertEqual(service.read_rating("a", "checkpoint")[0], progress)
                self.assertEqual(list(service.JOBS), ["active"])
            service.save_rating("a", "result", {"properties": []})
            self.assertFalse(service.has_checkpoint("a"))
            self.assertEqual(service.read_rating("a", "qids"), (None, None))
            service.save_rating("b", "checkpoint", progress | {"completed": 0})
            with patch.object(service.time, "time", return_value=stamp + service.RATING_MAX_AGE + 7200):
                service.purge_expired()
            self.assertEqual(service.read_rating("b", "qids"), (None, None))
            self.assertFalse(service.has_checkpoint("b"))

    def test_compact_result(self):
        with TemporaryDirectory() as temp, patch.dict(service.app.config, RATING_DB=Path(temp) / "rating.db"):
            result = {"properties": [{"label": "Пример"}] * 100}
            service.save_rating("a", "result", result)
            self.assertLess(len(service.pack(result)), len(json.dumps(result)) // 2)
            self.assertEqual(service.read_rating("a", "result")[0], result)

    def test_completed_job_keeps_its_compressed_result_after_rescan(self):
        info = {"pageid": 2, "revision": 31, "title": "Шаблон:Книга", "redirects": []}
        job_id = str(service.uuid4())
        key = service.scan_key(info)
        result = {"articles": 10, "properties": [{"id": "P50", "items": 5}]}
        with (
            TemporaryDirectory() as temp,
            patch.dict(service.app.config, RATING_DB=Path(temp) / "rating.db"),
            patch.object(service, "JOBS", {job_id: {"key": key}}),
            patch.object(service, "cached_inclusions", return_value=(10, 10, 0)),
            patch.object(service, "scan", return_value=result),
        ):
            service.execute_scan(job_id, info, False)
            job = service.JOBS[job_id]
            self.assertNotIn("result", job)
            self.assertEqual(job["payload"], service.pack(result))
            service.save_rating(key, "result", {"articles": 11, "properties": []})
            client = service.app.test_client()
            status = client.get("/api/scan/" + job_id).json
            self.assertEqual(status["state"], "done")
            self.assertEqual(status["result"], result)
            self.assertNotIn("payload", status)
            job["expires"] = 0
            self.assertEqual(client.get("/api/scan/" + job_id).status_code, 404)

    def test_rejects_unrelated_or_unsupported_scans(self):
        client = service.app.test_client()
        with (patch.object(service, "card_info", return_value={"revision": 3}),
              patch.object(service, "inspect_card") as inspect,
              patch.object(service.WORKERS, "submit") as submit):
            self.assertEqual(client.get("/api/card?revision=2").status_code, 422)
            inspect.assert_not_called()
            with patch.object(service, "requested_card", return_value={"supported": False}):
                self.assertEqual(client.post("/api/scan", json={"title": "X"}).status_code, 422)
            submit.assert_not_called()

    def test_requests_release_capacity_and_protect_updates(self):
        client = service.app.test_client()
        self.assertEqual(client.post("/api/popular", headers={"Sec-Fetch-Site": "cross-site"}).status_code, 403)
        with patch.object(service, "API_SLOTS", service.BoundedSemaphore(1)) as slots:
            slots.acquire()
            self.assertEqual(client.get("/api/template").status_code, 503)
            slots.release()
            for _ in range(2):
                self.assertEqual(client.get("/api/template").status_code, 422)

    def test_cache_force_and_checkpoint_resume(self):
        info = {"pageid": 2, "revision": 31, "title": "Шаблон:Книга", "redirects": []}
        with (
            TemporaryDirectory() as temp,
            patch.dict(service.app.config),
            patch.object(service, "card_info", return_value=info),
            patch.object(service, "requested_card", return_value={"supported": True}),
            patch.object(service.property_cache, "read"),
            patch.object(service, "JOBS", {}),
            patch.object(service.WORKERS, "submit") as submit,
        ):
            service.app.config["RATING_DB"] = Path(temp) / "ratings.sqlite3"
            client = service.app.test_client()
            key = service.scan_key(info)
            result = {"articles": 4, "items": 4, "properties": [], "sources": []}
            stamp, _ = service.save_rating(key, "result", result)
            data = {"title": "Книга", "revision": 31}
            self.assertEqual(client.get("/api/rating?title=Книга&revision=31").json["result"], result)
            self.assertEqual(client.post("/api/scan", json=data).json, {"result": result, "checkedAt": stamp})
            submit.assert_not_called()
            forced = client.post("/api/scan", json=data | {"force": True})
            self.assertEqual(forced.status_code, 202)
            self.assertFalse(submit.call_args.args[-1])
            self.assertEqual(client.post("/api/scan", json=data | {"force": True}).json, forced.json)
            submit.assert_called_once()
            service.JOBS.clear()
            progress = {"completed": 0, "qids": ["Q1", "Q2", "Q3"]}
            service.save_rating(key, "checkpoint", progress)
            self.assertEqual(client.post("/api/scan", json=data).status_code, 202)
            self.assertTrue(submit.call_args.args[-1])
            self.assertEqual(service.read_rating(key, "checkpoint")[0], progress)
            with patch.object(service.time, "time", return_value=stamp + 86402):
                self.assertIsNone(client.get("/api/rating?title=Книга&revision=31").json["result"])

    def test_only_current_revision_changes_popular_classification(self):
        info = {"pageid": 2, "revision": 31, "title": "Шаблон:Книга", "redirects": ["Шаблон:Книжка"]}
        with (
            TemporaryDirectory() as temp,
            patch.dict(service.app.config),
            patch.object(service, "card_info", return_value=info),
            patch.object(service, "requested_card") as requested,
            patch.object(service.property_cache, "read", return_value=({}, None, False)),
        ):
            service.app.config["POPULAR_DB"] = Path(temp) / "popular.sqlite3"
            client = service.app.test_client()
            requested.return_value = {"supported": False, "source": {"revision": 31}}
            self.assertEqual(client.get("/api/card").status_code, 200)
            self.assertEqual(set(service.popular_snapshot(["Книга", "Книжка"])["unsupported"]), {"Книга", "Книжка"})
            requested.return_value = {"supported": True, "source": {"revision": 30}}
            self.assertEqual(client.get("/api/card").status_code, 200)
            self.assertEqual(service.popular_snapshot(["Книга"])["unsupported"], ["Книга"])
            requested.return_value["source"]["revision"] = 31
            self.assertEqual(client.get("/api/card").status_code, 200)
            self.assertEqual(service.popular_snapshot(["Книга", "Книжка"])["unsupported"], [])
            requested.return_value = {"supported": False, "analysisFailed": True, "source": {"revision": 31}}
            self.assertEqual(client.get("/api/card").status_code, 200)
            snapshot = service.popular_snapshot(["Книга", "Книжка"])
            self.assertEqual(snapshot["unsupported"], [])
            self.assertEqual(set(snapshot["parseFailed"]), {"Книга", "Книжка"})
