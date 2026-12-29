import time
import unittest
from unittest.mock import patch

from kartoteka import app as service
from kartoteka import wiki


class ExternalLinks(unittest.TestCase):
    def test_only_exported_active_property_fields(self):
        source = """
links.label = 'Сайты'
links.list = {
    { { 'Q1', 'Пример' }, 'P123', 'https://example.org/P777' },
    { 'Повтор', 'P123', '...' },
    { 'Уточнение', 'P42:Q1', '...' },
    -- { 'Старый', 'P12', '...' },
    --[=[
    { 'Архив', 'P13', '...' },
    ]=]
}
table.insert( data, links )
extra.label = "Каталоги"
extra.list = {
    { "Другая запись", "P123", "..." },
}
table.insert(data, extra)
draft.list = {
    { 'Черновик', 'P888', '...' },
}
"""
        self.assertEqual(wiki.external_link_properties(source), {"P123": ["Сайты", "Каталоги"], "P42": ["Сайты"]})

    def test_missing_or_unrecognized_source_cannot_replace_snapshot(self):
        for pages in ([], [{"revision": 5, "text": "return {}"}]):
            with patch.object(wiki, "sources", return_value=pages), self.assertRaises(wiki.WikiError):
                wiki.fetch_external_links()

    def test_manual_refresh_and_stale_status(self):
        client = service.app.test_client()
        with patch.object(service, "external_links_cache") as cache:
            cache.status.return_value = {"nextAt": 0}
            cache.read.return_value = ({"revision": 5, "properties": {"P42": ["Сайты"]}}, 123, False)
            cache.retry_after = 0
            data = client.get("/api/external-links").get_json()
            cache.read.assert_called_once_with(refresh=True, force=False, wait_for_first=True, immediate=False)
            self.assertFalse(data["failed"])
            cache.retry_after = time.monotonic() + 60
            data = client.post("/api/external-links").get_json()
            cache.read.assert_called_with(refresh=True, force=True, wait_for_first=True, immediate=False)
            self.assertTrue(data["failed"])
            self.assertEqual(data["properties"]["P42"], ["Сайты"])
