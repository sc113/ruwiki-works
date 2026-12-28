import gzip
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

import collect
import daily
import wiki_api


def html(version):
    return f"<html><script>window.RULESMAP={version}</script></html>".encode()


class DailyTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)

    def test_revision_and_category_refresh(self):
        old = {i: dict(text="old", rev=i, date="2026-01-01", cats=["old"], size=3) for i in range(1, 5)}
        first = dict(pageid=1, ns=4, title="Википедия:A", lastrevid=1, categories=[dict(title="Категория:Новая")])
        second = dict(pageid=2, ns=4, title="Википедия:B", lastrevid=22)
        rev = dict(revid=22, parentid=2, userid=98, timestamp="2026-12-27", size=3, slots=dict(main=dict(content="new")))
        pages = [first, second, dict(pageid=3, missing=True), dict(pageid=4, redirect=True, ns=4)]
        with patch.object(collect, "query", side_effect=[
                dict(query=dict(pages=pages)), dict(query=dict(pages=[dict(second, revisions=[rev])])),
        ]) as api:
            result = collect.fetch_pages(list(old), old)
        self.assertEqual(set(result), {1, 2})
        self.assertEqual(result[1]["cats"], ["Новая"])
        self.assertEqual(result[1]["text"], "old")
        self.assertEqual(result[2]["text"], "new")
        self.assertEqual((result[2]["editor"], result[2]["parent"]), (98, 2))
        self.assertIn("userid", api.call_args_list[1].kwargs["rvprop"])
        self.assertEqual(api.call_args_list[0].kwargs["prop"], "info|categories")
        self.assertEqual(api.call_args_list[1].kwargs["pageids"], "2")

    def test_changed_pages_and_new_titles(self):
        source = Mock(CACHE=self.home, BATCH_SIZE=35)
        source.candidates.return_value = {1: "A", 2: "B", 3: "new", 4: "renamed"}
        old = {1: dict(title="A"), 2: dict(title="B"), 4: dict(title="old"), 5: dict(title="deleted")}
        source.read_pages.return_value = old
        source.fetch_pages.return_value = {}
        daily.refresh(source, self.home / "previous", {"2": 18})
        self.assertEqual(source.fetch_pages.call_args_list[0].args, ([2, 3, 4], None))
        self.assertEqual(source.fetch_pages.call_args_list[1].args, ([1], old))

    def test_publish_acknowledges_start_only_and_preserves_backup(self):
        state = {"changes:status": {"latest": 11}, "changes:pending": {"5": 11},
                 "rulesmap:selection": {"5": "include"}}
        store = Mock(get_state=state.get, set_state=state.__setitem__)
        live = self.home / "live"
        daily.publish(live, html(1))

        def refresh(*args):
            state["changes:status"] = {"latest": 12}
            target = self.home / "data.tmp"
            target.touch()
            return target
        with patch.object(wiki_api, "before_request"), patch("daily.refresh", side_effect=refresh) as scan, \
                patch("bundle.render", return_value=html(2).decode()), patch("build.build") as build:
            build.return_value = dict(pages=[0] * 1500, projects=30)
            daily.update(store, self.home, "day1", Mock(), lambda: True)
            self.assertEqual(scan.call_args.args[-1], {"5": "include"})
            build.assert_called_once_with({"5": "include"})
            self.assertEqual(state[daily.STATE]["ack"], 11)
            self.assertEqual(gzip.decompress((live / "previous.html.gz").read_bytes()), html(1))
            daily.update(store, self.home, "day1", Mock(), lambda: True)
            daily.update(store, self.home, "day2", Mock(), lambda: False)
            self.assertEqual(scan.call_count, 1)
            build.return_value = dict(pages=[0] * 1100, projects=30)
            with self.assertRaises(ValueError):
                daily.update(store, self.home, "day2", Mock(), lambda: True)
            self.assertEqual(state[daily.STATE]["stage"], "error")
            self.assertEqual(state[daily.STATE]["ack"], 11)
            self.assertEqual(gzip.decompress((live / "index.html.gz").read_bytes()), html(2))

    def test_manual_run_same_day_and_pause_before_publication(self):
        state = {daily.STATE: {"stage": "ok", "day": "today", "started": 10, "ack": 2}}
        store = Mock(get_state=state.get, set_state=state.__setitem__)
        daily.publish(self.home / "live", html(1))
        jobs = [{"due_at": 20}]
        target = self.home / "new.jsonl"
        target.touch()
        with patch.object(wiki_api, "before_request"), patch("daily.refresh", return_value=target) as scan, \
                patch("bundle.render", return_value=html(2).decode()), patch("build.build") as build:
            build.return_value = dict(pages=[0] * 1500, projects=30)
            paused = Mock(side_effect=[True, False])
            self.assertFalse(daily.update(store, self.home, "today", Mock(), paused, jobs=jobs))
            self.assertEqual(state[daily.STATE]["stage"], "paused")
            self.assertEqual(gzip.decompress((self.home / "live/index.html.gz").read_bytes()), html(1))
            self.assertTrue(daily.update(store, self.home, "today", Mock(), lambda: True, jobs=jobs))
            self.assertEqual(gzip.decompress((self.home / "live/index.html.gz").read_bytes()), html(2))
            self.assertTrue(daily.update(store, self.home, "today", Mock(), lambda: True, jobs=jobs))
            self.assertEqual(scan.call_count, 2)
