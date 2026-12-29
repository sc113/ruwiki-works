"""Read-only access to ruwiki and Wikidata."""

import json
import logging
import os
import re
import threading
import time
from collections import Counter
from email.utils import parsedate_to_datetime
from functools import lru_cache
from itertools import batched
from math import ceil
from urllib.parse import quote

import mwparserfromhell as mw
import requests

from .analysis import (
    GENDER_SWITCH, IMAGE_HELPER, NUMBER_SWITCH, PLURAL_SWITCH, POSITION, analyze, read_bindings, selected_properties,
    template_name, transcluded,
)


RU = "https://ru.wikipedia.org/w/api.php"
WD = "https://www.wikidata.org/w/api.php"
LINK_COUNT = "https://linkcount.toolforge.org/api/"
SPARQL = ("https://qlever.dev/api/wikidata", "https://query.wikidata.org/sparql")
PROPERTY_SPARQL = ("https://query-next.wikidata.org/sparql", *SPARQL)
UA = os.getenv("KARTOTEKA_USER_AGENT") or "Kartoteka/0.1 (https://ru.wikipedia.org/wiki/User:Solidest)"
HELPERS = ("Карточка/Викисклад", "Карточка/оригинал имени", "Карточка/оригинал названия", "Карточка/оригинал названия произведения")
CARD_CATEGORY = "Категория:Шаблоны-карточки по алфавиту"
POPULAR_LIMIT = 300
CARD_QUERY = "https://quarry.wmcloud.org/query/111756/result/latest/0/json"
HTTP = threading.local()
LOG = logging.getLogger(__name__)
REQUEST_GROUP = {url: url.split("/")[2] for url in (LINK_COUNT, CARD_QUERY, *PROPERTY_SPARQL)} | {RU: "Wikimedia", WD: "Wikimedia"}
HOST_LOCKS = {group: threading.Lock() for group in REQUEST_GROUP.values()}
NEXT_REQUEST = dict.fromkeys(HOST_LOCKS, 0.0)
COOLDOWNS = {}


class WikiError(Exception):
    """A message suitable for the UI."""


class WikiUnavailable(WikiError):
    """A network or upstream server failure that may be retried."""


class WikiBusy(WikiError):
    def __init__(self, group, status, retry_after):
        self.status = status
        self.retry_after = max(1, ceil(retry_after))
        reason = "ограничил частоту запросов" if status == 429 else "временно перегружен"
        super().__init__(f"{group} {reason}. Повторите через {self.retry_after} с.")


def retry_delay(header):
    if not header:
        return 5
    if header.isdecimal():
        return max(1, int(header))
    try:
        return max(1, ceil(parsedate_to_datetime(header).timestamp() - time.time()))
    except (ValueError, OverflowError):
        return 5


def get_json(url, params, accept="application/json"):
    if not hasattr(HTTP, "session"):
        HTTP.session = requests.Session()
        HTTP.session.headers["User-Agent"] = UA
    group = REQUEST_GROUP[url]
    with HOST_LOCKS[group]:
        until, status = COOLDOWNS.get(group, (0, 429))
        now = time.monotonic()
        if until > now:
            raise WikiBusy(group, status, until - now)
        delay = NEXT_REQUEST[group] - now
        if delay > 0:
            time.sleep(delay)
        try:
            if url in PROPERTY_SPARQL:
                response = HTTP.session.post(url, data=params, headers={"Accept": accept}, timeout=(4, 12))
            else:
                response = HTTP.session.get(url, params=params, headers={"Accept": accept}, timeout=(4, 10))
            if response.status_code in {429, 503}:
                delay = retry_delay(response.headers.get("Retry-After", "").strip())
                COOLDOWNS[group] = (time.monotonic() + delay, response.status_code)
                LOG.warning("%s: HTTP %s (Retry-After %ss)", group, response.status_code, delay)
                raise WikiBusy(group, response.status_code, delay)
            response.raise_for_status()
            data = response.json()
        except requests.RequestException as exc:
            LOG.warning("%s: %s", group, type(exc).__name__)
            code = exc.response.status_code if exc.response is not None else None
            error = WikiUnavailable if code is None or code >= 500 else WikiError
            raise error(f"Нет ответа от {group}. Попробуйте ещё раз.") from exc
        finally:
            NEXT_REQUEST[group] = time.monotonic() + (0.65 if url == SPARQL[0] else 0.4)
        error = data.get("error")
        if error is None:
            return data
        if not isinstance(error, dict):
            raise WikiError(f"{group}: ошибка запроса.")
        status = {"maxlag": 503, "ratelimited": 429}.get(error.get("code"))
        if status:
            delay = retry_delay(response.headers.get("Retry-After", "").strip())
            COOLDOWNS[group] = (time.monotonic() + delay, status)
            raise WikiBusy(group, status, delay)
        raise WikiError(f"MediaWiki: {error.get('info', 'ошибка запроса')}")


def api(url=RU, **params):
    return get_json(url, {"action": "query", "format": "json", "formatversion": 2, **params})


def paginated(result_key="pages", *, retry_transient=False, **params):
    continuation = {}
    while True:
        try:
            data = api(**(params | continuation))
        except WikiUnavailable:
            if not retry_transient:
                raise
            time.sleep(1)
            data = api(**(params | continuation))
        yield data.get("query", {}).get(result_key, [])
        continuation = data.get("continue")
        if not continuation:
            return


def wiki_link(title, revision=None):
    if revision:
        return f"https://ru.wikipedia.org/w/index.php?oldid={revision}"
    return "https://ru.wikipedia.org/wiki/" + quote(title.replace(" ", "_"), safe=":/")


@lru_cache(maxsize=64)
def lookup(title, _bucket):
    title = template_name(title)
    if not title or len(title) > 200 or re.search(r"[|\[\]{}<>#\x00-\x1f]", title):
        raise WikiError("Введите одно название шаблона рувики.")
    pages = paginated(titles=f"Шаблон:{title}", redirects=1, prop="revisions|redirects",
                      rvprop="ids|timestamp|content", rvslots="main", rdnamespace=10, rdlimit="max")
    canonical = None
    aliases = []
    for batch in pages:
        for page in batch:
            if page.get("ns") != 10 or "missing" in page or "invalid" in page:
                continue
            if canonical is None and page.get("revisions"):
                canonical = page
            aliases.extend(item["title"] for item in page.get("redirects", []))
    if canonical is None:
        raise WikiError("Шаблон с таким названием в русской Википедии не найден.")
    revision = canonical["revisions"][0]
    return {"title": canonical["title"], "pageid": canonical["pageid"], "source": revision_data(canonical),
            "revision": revision["revid"], "modified": revision["timestamp"],
            "url": wiki_link(canonical["title"]), "redirects": list(dict.fromkeys(aliases))}


def card_info(title):
    return lookup(template_name(title), int(time.time() // 180))


@lru_cache(maxsize=256)
def search_cards(prefix, _bucket):
    if not re.fullmatch(r"[\w ()–—-]{3,100}", prefix):
        return []
    result = api(list="search", srnamespace=10, srprop="", srlimit=20,
                 srsearch=f"hastemplate:Карточка prefix:Шаблон:{prefix}")
    return [template_name(page["title"]) for page in result["query"]["search"] if "/" not in page["title"]]


def fetch_card_catalog():
    titles, ranked = {}, {}
    cursor = {}
    while True:
        data = api(list="categorymembers|querypage", cmtitle=CARD_CATEGORY, cmnamespace=10,
                   cmtype="page", cmprop="title", cmlimit="max", qppage="Mostlinkedtemplates",
                   qplimit="max", **cursor)
        batch = data.get("query", {})
        titles.update(dict.fromkeys(template_name(page["title"]) for page in batch.get("categorymembers", ())))
        rows = batch.get("querypage", {}).get("results", ())
        ranked.update(dict.fromkeys(template_name(row["title"]) for row in rows if row["ns"] == 10))
        cursor = data.get("continue")
        if not cursor:
            break

    # Mostlinkedtemplates stops at 5,000 pages. Keep its order and append
    # candidates from the latest completed Quarry run before checking support.
    if len(titles) > POPULAR_LIMIT:
        try:
            ranked.update(dict.fromkeys(quarry_cards()))
        except WikiError as exc:
            LOG.warning("No supplementary template ranking: %s", exc)
    return {"titles": list(titles), "popular": [name for name in ranked if name in titles]}


def quarry_cards():
    data = get_json(CARD_QUERY, {})
    if data.get("headers", [])[:2] != ["Шаблон", "Включений"]:
        raise WikiError("Неизвестный формат результата Quarry.")
    counts = {}
    for row in data.get("rows", []):
        if not isinstance(row, list) or len(row) < 2 or not isinstance(row[0], str) or type(row[1]) is not int:
            continue
        match = re.match(r"\[\[(Шаблон:[^|\]]+)", row[0])
        if match:
            counts[template_name(match[1])] = row[1]
    if not counts:
        raise WikiError("В результате Quarry нет карточек.")
    return sorted(counts, key=counts.get, reverse=True)


def article_transclusions(title):
    data = get_json(LINK_COUNT, {"page": f"Шаблон:{title}", "project": "ru.wikipedia.org", "namespaces": "0"})
    transclusions = data.get("transclusions")
    articles = transclusions.get("all") if isinstance(transclusions, dict) else None
    if type(articles) is not int or articles < 0:
        raise WikiError("Link Count не вернул число статей.")
    return transclusions


def sources(titles):
    pages = api(titles="|".join(titles), redirects=1, prop="revisions", rvslots="main", rvprop="ids|content")
    return [revision_data(page) for page in pages.get("query", {}).get("pages", []) if page.get("revisions")]


def card_classifications(titles):
    context = parser_context(int(time.time() // 1800))
    for batch in batched(titles, 20):
        query = api(titles="|".join(f"Шаблон:{name}" for name in batch), redirects=1, prop="revisions",
                    rvslots="main", rvprop="ids|content").get("query", {})
        redirects = {template_name(entry["from"]): template_name(entry["to"]) for entry in query.get("redirects", [])}
        pages = {template_name(page["title"]): revision_data(page)
                 for page in query.get("pages", []) if page.get("revisions")}
        results = {}
        checks = []
        for title in batch:
            resolved = title
            visited = set()
            while resolved in redirects and resolved not in visited:
                visited.add(resolved)
                resolved = redirects[resolved]
            source = pages.get(resolved)
            if source is None:
                continue
            if resolved not in results:
                results[resolved] = classify_card(analyze(source["text"], *context))
            checks.append((title, source["revision"], results[resolved]))
        yield checks


def classify_card(result):
    if result["supported"]:
        return "supported"
    return "failed" if result.get("analysisFailed") else "unsupported"


def revision_data(page):
    rev = page["revisions"][0]
    text = rev.get("slots", {}).get("main", {}).get("content")
    if not isinstance(text, str):
        raise WikiError("Не удалось загрузить исходник шаблона.")
    return {"title": page["title"], "revision": rev["revid"], "text": text,
            "url": wiki_link(page["title"], rev["revid"])}


@lru_cache(maxsize=4)
def parser_context(_bucket):
    names = {key: {key} for key in ("Карточка", "Wikidata", PLURAL_SWITCH, NUMBER_SWITCH, GENDER_SWITCH, IMAGE_HELPER)}
    helpers = {}
    refs = "|".join(f"Шаблон:{name}" for name in (*names, *HELPERS))
    helper_sources = {}
    for batch in paginated(titles=refs, redirects=1, prop="revisions|redirects", rvslots="main",
                           rvprop="ids|content", rdlimit="max", rdnamespace=10):
        for page in batch:
            key = template_name(page["title"])
            if key in names:
                names[key].update(template_name(item["title"]) for item in page.get("redirects", []))
            elif page.get("revisions"):
                helper_sources[key] = revision_data(page)
    for key, helper in helper_sources.items():
        code = transcluded(helper["text"])
        props = [item[0] for item in read_bindings(code, names["Wikidata"], {})]
        for node in code.filter_templates():
            if str(node.name).strip().casefold() == "#invoke:wikidata" and node.has("property"):
                props.extend(item[0] for item in selected_properties(node.get("property").value))
        helpers[key] = list(dict.fromkeys(props))
    return (names["Карточка"], names["Wikidata"], helpers, names[PLURAL_SWITCH], names[NUMBER_SWITCH],
            names[GENDER_SWITCH], names[IMAGE_HELPER])


@lru_cache(maxsize=48)
def inspect_card(text, bucket):
    return analyze(text, *parser_context(bucket))


def extract_td(source):
    blocks = mw.parse(source["text"]).filter_tags(matches=lambda tag: str(tag.tag).strip().casefold() == "templatedata")
    records = []
    for tag in blocks:
        try:
            data = json.loads(str(tag.contents))
        except ValueError as exc:
            raise WikiError(f"Некорректный JSON TemplateData на странице {source['title']}.") from exc
        if isinstance(data, dict) and isinstance(data.get("params"), dict) and all(isinstance(param, dict) for param in data["params"].values()):
            records.append({key: source[key] for key in ("title", "url", "revision")} | {"data": data, "wikitext": str(tag)})
    return records


def doc_titles(source):
    titles = []
    for call in mw.parse(source["text"]).filter_templates():
        if template_name(call.name).casefold() not in {"doc", "документация", "documentation"} or not call.has(1):
            continue
        value = call.get(1).value
        name = str(value).strip()
        if not name or len(name) > 240 or value.filter_templates() or re.search(r"[|#{}\[\]<>]", name):
            continue
        if name.startswith("/"):
            titles.append(source["title"] + name)
        else:
            titles.append("Шаблон:" + template_name(name))
    return list(dict.fromkeys([*titles, source["title"] + "/doc", source["title"] + "/Документация"]))[:12]


def published_example(pages):
    names = {}
    found = False
    dynamic = False
    for page in pages:
        for call in mw.parse(page["text"]).filter_templates():
            if template_name(call.name).casefold() != "пример с именами параметров":
                continue
            found = True
            positions = {str(arg.name).strip(): arg.value for arg in call.params if POSITION.fullmatch(str(arg.name).strip())}
            for value in positions.values():
                if value.filter_templates() or value.filter_arguments():
                    dynamic = True
                    continue
                if name := value.strip_code().strip():
                    names[name] = None
    return {"names": list(names), "dynamic": dynamic} if found else None


def template_data(source, main_names):
    docs = sources(doc_titles(source))
    pages = [source, *docs]
    example = published_example(pages)
    example_data = {"publishedExample": example, "exampleParameterCount": len(example["names"]) if example else None}
    records = [record for page in pages for record in extract_td(page)]
    if len(records) == 1:
        return records[0] | example_data

    effective = api(action="templatedata", titles=source["title"], includeMissingTitles=1).get("pages", {})
    page = next(iter(effective.values()), {})
    # MediaWiki can supply inferred parameters even without a published TemplateData block.
    has_template_data = "params" in page and not page.get("notemplatedata")
    if records:
        if has_template_data:
            template_params = set(page["params"])
            matches = [record for record in records if set(record["data"]["params"]) == template_params]
            if len(matches) == 1:
                return matches[0] | example_data
        raise WikiError("Найдено несколько исходных блоков TemplateData. Выберите нужный блок в документации.")

    if has_template_data:
        raise WikiError("TemplateData подключено, но исходный блок в шаблоне и известных подстраницах не найден.")
    target = docs[0] if docs else {"title": source["title"] + "/doc", "revision": None}
    params = {name: {"aliases": aliases} if aliases else {} for name, aliases in main_names.items()}
    if "nocat" in params:
        params["nocat"].update(type="boolean", autovalue="1")
    padding = "_" * min(20, max(map(len, params), default=1))
    return {"title": target["title"], "url": wiki_link(target["title"]), "revision": target["revision"], "new": True,
            "data": {"format": "{{_\n| " + padding + " = _\n}}\n", "params": params, "paramOrder": list(params)}} | example_data


def property_counts(qids):
    ids = " ".join("wd:" + qid for qid in qids)
    query = f"""PREFIX wd: <http://www.wikidata.org/entity/>
PREFIX wikibase: <http://wikiba.se/ontology#>
SELECT ?property (COUNT(DISTINCT ?item) AS ?items) WHERE {{
  VALUES ?item {{ {ids} }}
  ?item ?predicate ?value .
  ?property wikibase:directClaim ?predicate .
}}
GROUP BY ?property"""
    busy = []
    for url in PROPERTY_SPARQL:
        try:
            try:
                data = get_json(url, {"query": query}, "application/sparql-results+json")
            except WikiBusy as exc:
                if exc.retry_after > 8:
                    raise
                time.sleep(exc.retry_after)
                data = get_json(url, {"query": query}, "application/sparql-results+json")
            bindings = data["results"]["bindings"]
            return {row["property"]["value"].rsplit("/", 1)[-1]: int(row["items"]["value"]) for row in bindings}, url.split("/")[2]
        except (WikiError, KeyError, ValueError) as exc:
            if isinstance(exc, WikiBusy):
                busy.append(exc)
            LOG.warning("%s, %s QID: %s", url, len(qids), exc)
    if len(busy) == len(PROPERTY_SPARQL):
        raise min(busy, key=lambda error: error.retry_after)
    raise WikiError(f"Сервисы Викиданных не ответили для пакета из {len(qids)} элементов.")


def property_counts_from_claims(qids):
    counts = Counter()
    for batch in batched(qids, 50):
        entities = api(WD, action="wbgetentities", ids="|".join(batch), props="claims").get("entities")
        if not isinstance(entities, dict) or not all(qid in entities for qid in batch):
            raise WikiError("Викиданные вернули неполный пакет элементов.")
        for entity in entities.values():
            for pid, claims in entity.get("claims", {}).items():
                rank = "preferred" if any(claim.get("rank") == "preferred" for claim in claims) else "normal"
                if any(claim.get("rank") == rank and claim.get("mainsnak", {}).get("snaktype") in ("value", "somevalue")
                       for claim in claims):
                    counts[pid] += 1
    return counts, "www.wikidata.org"


def fetch_external_links():
    pages = sources(["Модуль:External links/data"])
    if not pages:
        raise WikiError("Не удалось загрузить данные шаблона «Внешние ссылки».")
    page = pages[0]
    return {"revision": page["revision"], "properties": external_link_properties(page["text"])}


def external_link_properties(text):
    """Read the property field of active entries in the module's exported lists."""
    text = re.sub(r"--\[(=*)\[.*?\]\1\]", "", text, flags=re.S)
    labels = dict(re.findall(r"""(?m)^\s*(\w+)\.label\s*=\s*['"](.+?)['"]""", text))
    exported = set(re.findall(r"(?m)^\s*table\.insert\(\s*data\s*,\s*(\w+)\s*\)", text))
    lists = re.findall(r"(?ms)^[ \t]*(\w+)\.list\s*=\s*\{(.*?)^[ \t]*\}", text)
    # The first field is either a display name or a {Q-id, name} pair.
    entry = re.compile(r"""\s*\{\s*(?:\{.*?\}|['"].*?['"])\s*,\s*['"](P[1-9]\d*)(?::Q\d+)?['"]""")
    properties = {}
    for group, body in lists:
        if group not in exported:
            continue
        label = labels.get(group, "Внешние ссылки")
        for line in body.splitlines():
            if match := entry.match(line):
                sections = properties.setdefault(match[1], [])
                if label not in sections:
                    sections.append(label)
            elif line.lstrip().startswith("{"):
                raise WikiError("Изменился формат записи в данных шаблона «Внешние ссылки».")
    if not properties or exported.difference(group for group, _ in lists):
        raise WikiError("Не удалось разобрать данные шаблона «Внешние ссылки».")
    return properties


def fetch_properties():
    """Read property terms in Russian and English, plus the media-rating class."""
    prefix = """PREFIX wikibase: <http://wikiba.se/ontology#>
PREFIX wdt: <http://www.wikidata.org/prop/direct/>
PREFIX wd: <http://www.wikidata.org/entity/>
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
PREFIX schema: <http://schema.org/>
PREFIX skos: <http://www.w3.org/2004/02/skos/core#>"""
    localized = """
SELECT ?property ?type ?label ?description WHERE {{
  ?property wikibase:propertyType ?type .
  OPTIONAL {{ ?property rdfs:label ?label . FILTER(LANG(?label) = "{lang}") }}
  OPTIONAL {{ ?property schema:description ?description . FILTER(LANG(?description) = "{lang}") }}
}}"""
    aliases = """
SELECT ?property ?alias WHERE {{
  ?property wikibase:propertyType ?type ; skos:altLabel ?alias .
  FILTER(LANG(?alias) = "{lang}")
}}"""
    ratings = """
SELECT ?property WHERE {
  ?property wdt:P31 wd:Q24716199 ; wikibase:propertyType ?type .
}"""
    for url in PROPERTY_SPARQL:
        def bindings(query):
            return get_json(url, {"query": prefix + query}, "application/sparql-results+json")["results"]["bindings"]

        try:
            index = {}
            for lang in ("en", "ru"):
                rows = bindings(localized.format(lang=lang))
                if not rows:
                    raise WikiError("Пустой список свойств.")
                for row in rows:
                    pid = row["property"]["value"].rsplit("/", 1)[-1]
                    kind = row["type"]["value"].rsplit("#", 1)[-1]
                    datatype = "commonsMedia" if kind == "CommonsMedia" else re.sub(r"(?<=[a-z])(?=[A-Z])", "-", kind).lower()
                    prop = index.setdefault(pid, {"label": "", "description": "", "type": datatype,
                                                  "labels": {}, "aliases": {}})
                    for key in ("label", "description"):
                        if key in row:
                            prop[key] = row[key]["value"]
                    if "label" in row:
                        prop["labels"][lang] = row["label"]["value"]
                for row in bindings(aliases.format(lang=lang)):
                    pid = row["property"]["value"].rsplit("/", 1)[-1]
                    if pid in index:
                        index[pid]["aliases"].setdefault(lang, []).append(row["alias"]["value"])
            for row in bindings(ratings):
                pid = row["property"]["value"].rsplit("/", 1)[-1]
                if pid in index:
                    index[pid]["mediaRating"] = True
            return index
        except (WikiError, KeyError, ValueError) as exc:
            LOG.warning("Unable to fetch property index from %s: %s", url, exc)
    raise WikiError("Не удалось обновить список свойств Викиданных.")


def property_metadata(ids, descriptions=False):
    props = "labels|descriptions|datatype" if descriptions else "labels|datatype"
    for batch in batched(ids, 50):
        data = api(WD, action="wbgetentities", ids="|".join(batch), props=props, languages="ru|en", redirects="yes")
        redirects = {entry["from"]: entry["to"] for entry in data.get("redirects", [])}
        for pid in batch:
            info = data.get("entities", {}).get(redirects.get(pid, pid), {})
            label = info.get("labels", {}).get("ru") or info.get("labels", {}).get("en") or {}
            description = info.get("descriptions", {}).get("ru") or info.get("descriptions", {}).get("en") or {}
            yield {"id": pid, "label": label.get("value", ""), "description": description.get("value", ""),
                   "type": info.get("datatype", "")}


def property_details(counts, index=None):
    order = sorted(counts, key=lambda pid: (-counts[pid], int(pid[1:])))
    if index is not None:
        for pid in order:
            prop = index.get(pid, {})
            yield {"id": pid, "items": counts[pid], **{key: prop[key] for key in
                   ("label", "description", "type", "mediaRating") if key in prop}}
        return
    for prop in property_metadata(order, descriptions=True):
        yield {**prop, "items": counts[prop["id"]]}


def scan(info, progress, article_total=None, get_property_index=lambda: None, *, resume=None, save=None):
    def checkpoint():
        if save:
            save({"articles": articles, "withoutItem": without_item, "qids": qids, "completed": completed,
                  "counts": counts, "sources": sorted(endpoints)})

    def report_articles():
        found = len(pages)
        progress({"stage": "articles", "articles": found,
                  "total": max(article_total, found) if article_total is not None else None})

    if resume is None:
        pages = {}
        report_articles()
        for title in [info["title"], *info["redirects"]]:
            for batch in paginated(retry_transient=True, generator="embeddedin", geititle=title,
                                   geinamespace=0, geifilterredir="nonredirects",
                                   geilimit="max", prop="pageprops", ppprop="wikibase_item"):
                for page in batch:
                    qid = page.get("pageprops", {}).get("wikibase_item", "")
                    pages[page["pageid"]] = qid if re.fullmatch(r"Q[1-9]\d*", qid) else pages.get(page["pageid"], "")
                report_articles()
        articles, without_item = len(pages), sum(not qid for qid in pages.values())
        unique = set(pages.values())
        del pages
        unique.discard("")
        qids = sorted(unique)
        del unique
        completed, counts, endpoints = 0, Counter(), set()
        checkpoint()
    else:
        qids = resume["qids"]
        articles, without_item = resume["articles"], resume["withoutItem"]
        completed, counts, endpoints = resume["completed"], Counter(resume["counts"]), set(resume["sources"])
    batch_size = 1000
    parts = (len(qids) + batch_size - 1) // batch_size
    fallback_batches = 0
    for index in range(completed // batch_size + 1, parts + 1):
        pending = [qids[completed:index * batch_size]] if completed < len(qids) else []
        while pending:
            chunk = pending.pop()
            progress({"stage": "properties", "batch": index, "batches": parts,
                      "completed": completed, "items": len(qids), "chunkSize": len(chunk)})
            try:
                part, endpoint = property_counts(chunk)
            except WikiError as exc:
                if len(chunk) > 125 and not isinstance(exc, WikiBusy):
                    middle = len(chunk) // 2
                    pending.extend((chunk[middle:], chunk[:middle]))
                    continue
                if len(chunk) > 125 or fallback_batches >= 2:
                    raise WikiError(f"{exc} Обработано {completed} из {len(qids)} элементов.") from exc
                progress({"stage": "claims", "completed": completed, "items": len(qids)})
                try:
                    fallback_batches += 1
                    part, endpoint = property_counts_from_claims(chunk)
                except WikiError as fallback_error:
                    raise WikiError(f"{exc} Обработано {completed} из {len(qids)} элементов. {fallback_error}") from fallback_error
            counts.update(part)
            endpoints.add(endpoint)
            completed += len(chunk)
            checkpoint()
    progress({"stage": "labels", "completed": 0, "properties": len(counts)})
    properties = {}
    labels_unavailable = False
    try:
        for prop in property_details(counts, get_property_index()):
            properties[prop["id"]] = prop
            if len(properties) % 50 == 0:
                progress({"stage": "labels", "completed": len(properties), "properties": len(counts)})
    except WikiError as exc:
        LOG.warning("Unable to load all labels for %s: %s", info["title"], exc)
        labels_unavailable = True
        for pid in sorted(counts, key=lambda pid: (-counts[pid], int(pid[1:]))):
            properties.setdefault(pid, {"id": pid, "items": counts[pid]})
    result = {"articles": articles, "withoutItem": without_item, "items": len(qids),
              "properties": list(properties.values()), "sources": sorted(endpoints)}
    if labels_unavailable:
        result["labelsUnavailable"] = True
    return result
