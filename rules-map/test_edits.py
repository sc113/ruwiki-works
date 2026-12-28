import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import edits


def history(*pairs, more=False):
    rows = [dict(revid=rev, userid=uid, timestamp=f"2026-01-{rev:02d}T12:00:00Z") for rev, uid in pairs]
    data = {"query": {"pages": [dict(pageid=42, revisions=rows)]}}
    if more:
        data["continue"] = {"rvcontinue": "next"}
    return data


def rights(name, day, old=(), new=()):
    return dict(title="Участник:" + name, timestamp=f"2026-01-{day:02d}T12:00:00Z",
                params=dict(oldgroups=list(old), newgroups=list(new)), userid=99)


class EditTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.day = self.root / "day1"
        self.day.mkdir()
        self.enterContext(patch.object(edits, "CACHE", self.day))
        self.api = self.enterContext(patch.object(edits, "query"))
        self.page = dict(rev=8, date="2026-01-08", editor=10)
        self.previous = dict(head=7, rev=6, date="2026-01-06", editor=30, bots=[20])

    def test_group_pages_and_new_snapshot(self):
        self.api.side_effect = [
            {"query": {"allusers": [{"userid": 10}]}, "continue": {"aufrom": "Next"}},
            {"query": {"allusers": [{"userid": 20}]}},
            {"query": {"logevents": [rights("Human", 7, new=["sysop"])]}, "continue": {"lecontinue": "older"}},
            {"query": {"logevents": [rights("OldBot", 6, old=["bot"]), rights("OldBot", 4, new=["bot"])]}},
            {"query": {"users": [{"name": "OldBot", "userid": 30}]}},
            {"query": {"allusers": [{"userid": 20}]}},
            {"query": {"logevents": [rights("ShortBot", 8, new=["bot"]), rights("Human", 7)]}},
            {"query": {"users": [{"name": "ShortBot", "userid": 40}]}},
        ]
        self.assertEqual(edits.bot_accounts(), {10, 20, 30})
        self.assertEqual(edits.bot_accounts(), {10, 20, 30})
        self.assertEqual(self.api.call_count, 5)
        calls = self.api.call_args_list
        self.assertEqual(calls[1].kwargs["augroup"], "bot")
        self.assertEqual(calls[1].kwargs["aufrom"], "Next")
        self.assertEqual(calls[2].kwargs["leaction"], "rights/rights")
        self.assertNotIn("leend", calls[2].kwargs)
        self.assertEqual(calls[3].kwargs["lecontinue"], "older")
        self.assertEqual(calls[4].kwargs["ususers"], "OldBot")
        tomorrow = self.root / "day2"
        tomorrow.mkdir()
        with patch.object(edits, "CACHE", tomorrow):
            self.assertEqual(edits.bot_accounts(), {10, 20, 30, 40})
        self.assertEqual(calls[6].kwargs["leend"], "2026-01-07T12:00:00Z")

    def test_temporary_flag_exceptions_are_counted_as_human(self):
        self.api.side_effect = [
            {"query": {"allusers": [{"userid": 264}, {"userid": 31275}, {"userid": 20}]}},
            {"query": {"logevents": [rights("Martin Urbanec", 4, new=["bot"]),
                                     rights("Martin Urbanec (WMF)", 4, old=["bot"])]}},
            {"query": {"users": [{"name": "Martin Urbanec", "userid": 1760134},
                                 {"name": "Martin Urbanec (WMF)", "userid": 2564096}]}},
        ]
        self.assertEqual(edits.bot_accounts(), {20})
        self.assertEqual(edits.bot_accounts(), {20})
        page = dict(self.page, editor=31275)
        self.assertEqual(edits.last_edits({42: page})[42]["rev"], 8)
        self.assertEqual(self.api.call_count, 3)

    def test_renamed_account_and_reused_name(self):
        self.api.side_effect = [
            {"query": {"users": [{"name": "Old", "missing": True}]}},
            {"query": {"logevents": [{"params": {"0": "Middle"}, "timestamp": "2011-01-01T00:00:00Z"}]}},
            {"query": {"users": [{"name": "Middle", "userid": 12, "registration": "2021-01-01T00:00:00Z"}]}},
            {"query": {"logevents": [{"params": {"newuser": "New"}, "timestamp": "2015-01-01T00:00:00Z"}]}},
            {"query": {"users": [{"name": "New", "userid": 11, "registration": None}]}},
        ]
        self.assertEqual(edits.account_ids({"Old": "2010-01-01T00:00:00Z"}), {11})
        self.assertEqual(self.api.call_args_list[3].kwargs["letitle"], "User:Middle")

    def test_failed_log_lookup_does_not_advance_cursor(self):
        path = self.root / "bot-history.json"
        original = json.dumps(dict(snapshot="other", ids=[20], through="2026-01-01T00:00:00Z"))
        path.write_text(original, "utf-8")
        self.api.side_effect = [
            {"query": {"allusers": [{"userid": 10}]}},
            {"query": {"logevents": [rights("Lost", 6, old=["bot"])]}},
            {"query": {"users": [{"name": "Lost", "missing": True}]}},
            {"query": {"logevents": []}},
        ]
        with self.assertRaises(ValueError):
            edits.bot_accounts()
        self.assertEqual(path.read_text("utf-8"), original)

    def test_former_bot_edits_excluded_before_grant_and_after_removal(self):
        self.api.side_effect = [
            {"query": {"allusers": [{"userid": 20}]}},
            {"query": {"logevents": [rights("Old", 6, old=["bot"]), rights("Old", 4, new=["bot"])]}},
            {"query": {"users": [{"name": "Old", "userid": 10}]}},
            history((8, 10), (5, 10), (3, 10), (2, 99)),
        ]
        row = edits.last_edits({42: self.page})[42]
        self.assertEqual((row["rev"], row["editor"], row["bots"]), (2, 99, [10]))

    def test_multiple_bot_accounts_and_history_continuation(self):
        self.api.side_effect = [history((8, 10), (7, 20), more=True), history((6, 30))]
        result = edits.last_edit(42, self.page, {10, 20}, None)
        self.assertEqual(result, dict(self.previous, head=8, bots=[10, 20]))
        self.assertEqual(self.api.call_args.kwargs["rvcontinue"], "next")
        self.assertEqual(self.api.call_args.kwargs["rvstartid"], 8)
        self.assertNotIn("content", self.api.call_args.kwargs["rvprop"])

    def test_single_bot_after_cache_and_next_human_need_no_history(self):
        bot = edits.last_edit(42, dict(self.page, parent=7), {10, 20}, self.previous)
        self.assertEqual(bot, dict(self.previous, head=8, bots=[10, 20]))
        human = edits.last_edit(42, dict(rev=9, date="2026-01-09", editor=0), {10, 20}, bot)
        self.assertEqual((human["rev"], human["bots"]), (9, []))
        self.api.assert_not_called()

    def test_new_bot_run_stops_at_cached_head(self):
        self.api.return_value = history((8, 10), (7, 20), more=True)
        result = edits.last_edit(42, self.page, {10, 20}, self.previous)
        self.assertEqual(result, dict(self.previous, head=8, bots=[10, 20]))
        self.assertEqual(self.api.call_count, 1)

    def test_human_edit_between_bot_edits(self):
        self.api.return_value = history((8, 10), (7, 30), (6, 20))
        old = dict(self.previous, head=6)
        self.assertEqual(edits.last_edit(42, self.page, {10, 20}, old)["rev"], 7)

    def test_flag_changes_without_new_revision(self):
        page = dict(rev=7, date="2026-01-07", editor=20)
        same = edits.last_edit(42, page, {20, 99}, self.previous)
        self.assertEqual(same, self.previous)
        removed = edits.last_edit(42, page, {10}, self.previous)
        self.assertEqual(removed["rev"], 7)
        self.api.assert_not_called()
        self.api.return_value = history((7, 20), (6, 30), (5, 40))
        added = edits.last_edit(42, page, {20, 30}, self.previous)
        self.assertEqual(added["rev"], 5)

    def test_no_non_bot_edit(self):
        self.api.return_value = history((8, 10), (7, 20))
        result = edits.last_edit(42, self.page, {10, 20}, None)
        self.assertEqual(result["bots"], [10, 20])
        self.assertIsNone(result["rev"])
        self.assertIsNone(result["date"])

    def test_failed_checks_preserve_cache(self):
        path = self.root / "edits.json"
        old = json.dumps({42: self.previous})
        path.write_text(old, "utf-8")
        self.api.side_effect = [
            {"query": {"allusers": []}},
            {"query": {"allusers": [{"userid": 10}]}},
            {"query": {"logevents": [rights("Bot", 4, new=["bot"])]}},
            {"query": {"users": [{"name": "Bot", "userid": 10}]}},
            history((9, 10)),
        ]
        for _ in range(2):
            with self.assertRaises(ValueError):
                edits.last_edits({42: self.page})
            self.assertEqual(path.read_text("utf-8"), old)
