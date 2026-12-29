"""Local lexical lookup of Wikidata properties for an infobox field."""

import re
import unicodedata
from collections import defaultdict
from math import log

import regex


CAMEL_CASE = regex.compile(r"(?<=\p{Ll})(?=\p{Lu})|(?<=\p{Lu})(?=\p{Lu}\p{Ll})")
WORD = re.compile(r"[^\W_]+")
RU_ENDING = re.compile(r"(?<=[а-я]{3})(иями|ями|ами|ого|ему|ому|ыми|ими|иях|ией|ов|ев|ий|ый|ой|ая|ое|ые|ую|ам|ям|ах|ях|ом|ем|ей|ия|ие|ии|а|я|ы|и|е|у|ю|ь)$")
STOP_WORDS = frozenset("это или для при над под как его ее этих того всех который которая которые of the and for with".split())


def phrase(value):
    value = CAMEL_CASE.sub(" ", unicodedata.normalize("NFKC", value))
    return " ".join(WORD.findall(value.casefold().replace("ё", "е")))


def keywords(value):
    return frozenset(RU_ENDING.sub("", word) for word in value.split() if len(word) >= 3 and word not in STOP_WORDS)


class PropertySearch:
    def __init__(self, source):
        self.source = source
        self.records = []
        self.by_word = defaultdict(list)
        self.exact = defaultdict(list)
        for pid, prop in source.items():
            labels = dict.fromkeys([prop.get("label", ""), *prop.get("labels", {}).values()])
            aliases = dict.fromkeys(alias for aliases in prop.get("aliases", {}).values() for alias in aliases)
            terms = []
            for kind, values in (("label", labels), ("alias", aliases)):
                for value in values:
                    if normalized := phrase(value):
                        terms.append((normalized, keywords(normalized), kind, value))
            description = prop.get("description", "")
            words = keywords(phrase(description))
            position = len(self.records)
            for word in words.union(*(term[1] for term in terms)):
                self.by_word[word].append(position)
            # Short names and stop words have no searchable tokens.
            for normalized, tokens, _, _ in terms:
                if not tokens:
                    self.exact[normalized].append(position)
            self.exact[pid.lower()].append(position)
            self.records.append((pid, terms, description, words))
        self.weights = {word: log((len(self.records) + 1) / (len(entries) + 1))
                        for word, entries in self.by_word.items()}

    def search(self, values, *, free=False):
        queries = {normalized: keywords(normalized) for value in values if (normalized := phrase(value))}
        if not queries:
            return []
        query_words = frozenset().union(*queries.values())
        positions = {i for word in query_words for i in self.by_word.get(word, ())}
        positions.update(i for term in queries for i in self.exact.get(term, ()))
        results = []
        for position in positions:
            pid, terms, description, description_words = self.records[position]
            if pid.lower() in queries:
                results.append((120, pid, "id", pid))
                continue
            best = (0, "", "")
            for normalized, words, kind, value in terms:
                score = 0
                if normalized in queries:
                    score = 100
                elif words:
                    for query in queries.values():
                        if not query:
                            continue
                        overlap = len(words & query)
                        if words == query:
                            score = max(score, 88)
                        elif overlap == len(query):
                            score = max(score, 57 + 14 * overlap / len(words))
                        elif overlap >= 2 and overlap / len(query) >= .5:
                            score = max(score, 36 + 20 * overlap / len(words | query))
                    if free and (shared := words & query_words):
                        locality = len(shared) / len(words)
                        weight = sum(self.weights[word] for word in shared)
                        score = max(score, min(65, 22 + 25 * locality + 1.2 * weight))
                if score:
                    score += 3 if kind == "label" else 0
                    best = max(best, (score, kind, value))
            if free and (shared := description_words & query_words):
                weight = sum(self.weights[word] for word in shared)
                if len(shared) > 1 or len(query_words) == 1 or weight >= 5:
                    best = max(best, (min(48, 12 + 2 * weight), "description", description))
            if best[0]:
                results.append((best[0], pid, best[1], best[2]))

        ranked = sorted(results, key=lambda row: (-row[0], int(row[1][1:])))[:12]
        query_tokens = dict.fromkeys(word for query in queries for word in query.split())
        matches = []
        for _, pid, kind, value in ranked:
            prop = self.source[pid]
            shared = keywords(phrase(value)) & query_words if free and kind != "id" else ()
            words = [word for word in query_tokens if RU_ENDING.sub("", word) in shared]
            matches.append({"id": pid, "label": prop.get("label", ""), "description": prop.get("description", ""),
                            "type": prop.get("type", ""), "match": kind, "matched": value, "matchedWords": words[:5]})
        return matches
