import unittest

from kartoteka.suggestions import PropertySearch, phrase


class PropertySuggestions(unittest.TestCase):
    def setUp(self):
        self.index = PropertySearch({
            "P1113": {"label": "количество серий", "aliases": {"ru": ["число серий"], "en": ["number of episodes"]}},
            "P1811": {"label": "список серий", "description": "страница со всеми эпизодами телесериала"},
            "P2047": {"label": "продолжительность", "labels": {"en": "duration"}},
        })

    def test_normalizes_camel_case_delimiters_yo_and_searches_aliases(self):
        self.assertEqual(phrase("режиссёрПостановщик_сериала"), "режиссер постановщик сериала")
        result = self.index.search(["числоСерии"])
        self.assertEqual(result[0]["id"], "P1113")
        self.assertEqual(result[0]["match"], "alias")
        self.assertEqual(self.index.search(["number_of_episodes"])[0]["id"], "P1113")
        self.assertEqual(self.index.search(["Duration"])[0]["id"], "P2047")

    def test_description_matching_only_in_free_search(self):
        self.assertEqual(self.index.search(["эпизодами телесериала"]), [])
        result = self.index.search(["страница со всеми эпизодами телесериала"], free=True)
        self.assertEqual(result[0]["id"], "P1811")
        self.assertEqual(result[0]["match"], "description")
        self.assertIn("эпизодами", result[0]["matchedWords"])
        self.assertEqual(self.index.search(["число серии"], free=True)[0]["matchedWords"], ["число", "серии"])
        exact = self.index.search(["p2047"], free=True)[0]
        self.assertEqual((exact["id"], exact["match"], exact["matchedWords"]), ("P2047", "id", []))

    def test_index_preserves_short_exact_names_and_does_not_grow_on_misses(self):
        search = PropertySearch({"P1": {"label": "Я", "aliases": {"en": ["of"]}}, "P2": {"label": "Дата"}})
        self.assertEqual(search.search(["я"])[0]["match"], "label")
        self.assertEqual(search.search(["of"])[0]["match"], "alias")
        self.assertEqual(search.search(["P2"])[0]["id"], "P2")
        before = len(search.by_word), len(search.exact)
        self.assertEqual(search.search(["неизвестное слово"]), [])
        self.assertEqual(before, (len(search.by_word), len(search.exact)))
