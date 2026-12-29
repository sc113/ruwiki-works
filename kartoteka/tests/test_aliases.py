import unittest
from unittest.mock import patch

from kartoteka import app
from kartoteka.analysis import analyze, rewrite_aliases
from kartoteka.wiki import search_cards


CONTEXT = ({"Карточка"}, {"Wikidata"}, {})


def inspect(source):
    return analyze(source, *CONTEXT) | {"source": {"text": source, "title": "Шаблон:Тест", "revision": 7}}


class AliasDraft(unittest.TestCase):
    def test_only_shared_tests_are_equivalent_and_have_no_heading(self):
        source = """{{Карточка
        |метка1 = Скорость
        |текст1 = {{#if: {{{дистанционное|}}}{{{is_ranged|}}}{{{другое|}}}|{{{скорость|}}}}}
        |метка2 = Масса
        |текст2 = {{#if: {{{дистанционное|}}}{{{is_ranged|}}}|{{{масса|}}}}}
        |текст3 = {{#switch:{{{ключ|}}}|x={{{скорость|}}}}}
        |текст4 = {{#ifexpr: {{{a|}}} > {{{b|}}}|1}}
        }}"""
        rows = {r["name"]: r for r in inspect(source)["rows"]}
        self.assertEqual(rows["дистанционное"]["conditionPeers"], ["is_ranged"])
        self.assertEqual(rows["дистанционное"]["fields"], [])
        self.assertEqual(rows["другое"]["conditionPeers"], [])
        self.assertEqual(rows["a"]["conditionPeers"], [])
        self.assertTrue(rows["ключ"]["conditionOnly"])
        self.assertNotIn("editableChain", rows["ключ"])
        self.assertEqual(rows["скорость"]["fields"][0]["heading"], "Скорость")
        self.assertNotIn("conditionOnly", rows["скорость"])

    def test_split_if_but_keep_fallbacks_in_values_and_recompute_positions(self):
        source = """{{Карточка
|текст1 = {{#if: {{{флаг|{{{flag|}}}}}} | есть }}
|текст2 = {{{полёт|{{{first flight|}}}}}}
|текст3 = {{{масса|}}}
}}<noinclude>{{{пример|}}}</noinclude>"""
        card = inspect(source)
        changes = [{"name": "флаг", "names": ["flag", "флаг"]},
                   {"name": "полёт", "names": ["полёт", "first flight", "first_flight"]}]
        with (patch.object(app, "requested_card", return_value=card), patch.object(app, "parser_context", return_value=CONTEXT)):
            result = app.app.test_client().post("/api/card/aliases", json=changes)
            self.assertEqual(result.status_code, 200)
            self.assertEqual(app.app.test_client().post("/api/card/aliases", json=[{}]).status_code, 422)
        draft = result.get_json()
        text = draft["source"]["text"]
        self.assertIn("{{#if: {{{flag|}}}{{{флаг|}}}", text)
        self.assertIn("{{{first flight|{{{first_flight|}}}}}}", text)
        self.assertTrue(text.endswith("<noinclude>{{{пример|}}}</noinclude>"))
        self.assertIn("first_flight", draft["inputs"])
        self.assertEqual(card["source"]["text"], source)
        mass = next(r for r in draft["rows"] if r["name"] == "масса")
        self.assertEqual(mass["wikidataTarget"]["edit"]["at"], text.index("\n}}"))

    def test_unsafe_changes_are_rejected(self):
        card = inspect("{{Карточка|текст1={{{x|}}}|текст2={{{y|fallback}}}|текст3={{{z|}}}}}<!--{{{z|}}}-->")
        for key, names in [("x", ["other"]), ("x", ["x", "z"]), ("x", ["x", "a|b"]),
                           ("y", ["y", "Y"]), ("z", ["z", "Z"])]:
            with self.subTest(key=key, names=names), self.assertRaises(ValueError):
                rewrite_aliases(card, [{"name": key, "names": names}])

    @patch("kartoteka.wiki.api")
    def test_prefix_search_skips_subpages(self, api):
        api.return_value = {"query": {"search": [{"title": "Шаблон:Оружие"}, {"title": "Шаблон:Оружие/doc"}]}}
        self.assertEqual(search_cards("Ору", -1), ["Оружие"])
        self.assertEqual(api.call_args.kwargs["srsearch"], "hastemplate:Карточка prefix:Шаблон:Ору")
