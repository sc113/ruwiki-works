import json
import re
from collections import Counter
from datetime import date

from wiki_api import CACHE, all_pages, query

SUBPAGE_LIMIT = 100
BATCH_SIZE = 35
AGREEMENTS = "Соглашения тематических разделов"
AGREEMENT_TEMPLATE = "Шаблон:Соглашение проекта"
PROTECTED_CATEGORIES = (
    "Правила",
    "Руководства",
    "Правила и руководства",
    "Руководства, регулирующие поведение участников",
    "Обсуждаемые правила",
    "Проекты правил",
    "Разрабатываемые проекты правил",
    "Отменённые правила",
    "Отвергнутые проекты правил",
    "Консенсусные эссе",
    "Устаревшие проекты правил",
    AGREEMENTS,
)
ARCHIVE = re.compile(r"(?:^|[/ (—-])архив(?:ы|ный|ная|ные|ное)?(?:$|[ /):._\d-])", re.I)
SERVICE = re.compile(
    r"\.(?:json|css|js|lua)$|^(?:Map data|JSON-данные выборов АК)(?:/|$)"
    r"|/(?:wrapper|шапка|подвал|песочница|тесты|документация|заголовок|навигация|шаблон)(?:/|$)",
    re.I,
)


def titles():
    result = {}
    with (CACHE / "titles.jsonl").open(encoding="utf-8") as file:
        for line in file:
            chunk = json.loads(line)
            result.update({int(k): v for k, v in chunk["pages"].items()})
    if not result or chunk["next"] is not None:
        raise ValueError("Неполный список страниц")
    return result


def collect_categories():
    path = CACHE / "protected.json"
    categories = json.loads(path.read_text("utf-8")) if path.exists() else {}
    for name in PROTECTED_CATEGORIES:
        if name in categories:
            continue
        continuation = {}
        ids = []
        while continuation is not None:
            data = query(
                list="categorymembers",
                cmtitle="Категория:Википедия:" + name,
                cmnamespace=4,
                cmlimit="max",
                **continuation,
            )
            ids.extend(p["pageid"] for p in data["query"]["categorymembers"])
            continuation = data.get("continue")
        categories[name] = ids
        print(name, len(ids), flush=True)
    path.write_text(json.dumps(categories, ensure_ascii=False), "utf-8")
    return categories


def skip_reason(title, counts):
    if ARCHIVE.search(title):
        return "Архивы"
    if SERVICE.search(title):
        return "Служебные страницы"
    if "/" in title and counts[title.split("/")[0]] >= SUBPAGE_LIMIT:
        return "Массовые подстраницы"
    return None


def project_agreements():
    """Объединить два источника по pageid. Другие пространства не включать."""
    path = CACHE / "projects.json"
    if path.exists():
        return {int(i): item for i, item in json.loads(path.read_text("utf-8")).items()}
    records = {}
    sources = (
        (
            "categorymembers",
            dict(cmtitle="Категория:Википедия:" + AGREEMENTS, cmnamespace=104, cmtype="page", cmlimit="max"),
        ),
        (
            "embeddedin",
            dict(eititle=AGREEMENT_TEMPLATE, einamespace=104, eifilterredir="nonredirects", eilimit="max"),
        ),
    )
    for key, params in sources:
        continuation = {}
        while continuation is not None:
            data = query(list=key, **params, **continuation)
            for page in data["query"][key]:
                if page["ns"] != 104 or ARCHIVE.search(page["title"]):
                    continue
                entry = records.setdefault(page["pageid"], {"title": page["title"]})
                entry[key] = True
            continuation = data.get("continue")
    path.write_text(json.dumps(records, ensure_ascii=False), "utf-8")
    return records


def candidates(overrides=None):
    source = titles()
    overrides = overrides or {}
    protected = {i for ids in collect_categories().values() for i in ids}
    counts = Counter(t.split("/")[0] for t in source.values() if "/" in t)
    result = {
        i: t
        for i, t in source.items()
        if not skip_reason(t, counts) or (i in protected and not ARCHIVE.search(t))
        or overrides.get(str(i)) == "include"
    }
    result.update({i: item["title"] for i, item in project_agreements().items()})
    return result


def fetch_pages(ids, cached=None):
    continuation = {}
    result = {}
    props = dict(prop="info|categories")
    if cached is None:
        props.update(prop="info|categories|revisions", rvslots="main", rvprop="content|timestamp|ids|size|userid")
    while continuation is not None:
        data = query(
            pageids="|".join(map(str, ids)),
            **props,
            cllimit="max",
            **continuation,
        )
        for p in data["query"]["pages"]:
            if "pageid" not in p or "missing" in p or p.get("ns") not in (4, 104) or p.get("redirect"):
                continue
            title = p["title"] if p["ns"] == 104 else p["title"].split(":", 1)[1]
            item = result.setdefault(p["pageid"], dict(title=title, ns=p["ns"], cats=[]))
            if cached is not None:
                old = cached.get(p["pageid"])
                if old and old["rev"] == p.get("lastrevid"):
                    item.update({k: old[k] for k in ("rev", "text", "date", "size")})
                    item.update({k: old[k] for k in ("editor", "parent") if k in old})
            item["cats"].extend(
                c["title"].split(":", 1)[1].removeprefix("Википедия:") for c in p.get("categories", [])
            )
            if p.get("revisions"):
                r = p["revisions"][0]
                if "userid" in r:
                    item["editor"] = r["userid"]
                if "parentid" in r:
                    item["parent"] = r["parentid"]
                item.update(
                    text=r["slots"]["main"]["content"],
                    date=r["timestamp"][:10],
                    rev=r["revid"],
                    size=r["size"],
                )
        continuation = data.get("continue")
    stale = [i for i, item in result.items() if "text" not in item]
    if stale and cached is not None:
        for i in stale:
            del result[i]
        result.update(fetch_pages(stale))
    elif stale:
        raise RuntimeError("Не все тексты получены")
    return result


def read_pages(path=None):
    path = path or CACHE / "pages.jsonl"
    if not path.exists():
        return {}
    with path.open(encoding="utf-8") as file:
        return {int(i): v for line in file for i, v in json.loads(line).items()}


def creation_dates(pages):
    """Кеш первой доступной ревизии общий для всех ежедневных снимков."""
    path = CACHE.parent / "created.json"
    known = json.loads(path.read_text("utf-8")) if path.exists() else {}
    result = {}

    def save():
        temp = path.with_suffix(".tmp")
        temp.write_text(json.dumps(known, sort_keys=True), "utf-8")
        temp.replace(path)

    fetched = 0
    for i, page in pages.items():
        key = str(i)
        if key not in known or known[key] > page["date"]:
            # MediaWiki допускает rvdir=newer только для одной страницы за запрос.
            response = query(prop="revisions", pageids=i, rvprop="timestamp", rvdir="newer", rvlimit=1)
            item, = response["query"]["pages"]
            if item.get("pageid") != i or not item.get("revisions"):
                raise ValueError(f"Нет истории страницы {i}")
            first = date.fromisoformat(item["revisions"][0]["timestamp"][:10]).isoformat()
            if first > page["date"]:
                raise ValueError(f"Дата создания после последней правки у страницы {i}")
            known[key] = first
            fetched += 1
            if fetched % 50 == 0:
                save()
        result[i] = known[key]
    if fetched % 50:
        save()
    return result


def aliases(source):
    path = CACHE / "aliases.json"
    result = json.loads(path.read_text("utf-8")) if path.exists() else {}
    missing = [i for i in source if str(i) not in result]
    for index in range(0, len(missing), 50):
        batch = missing[index : index + 50]
        redirects = {str(i): [] for i in batch}
        continuation = {}
        while continuation is not None:
            data = query(
                pageids="|".join(map(str, batch)),
                prop="redirects",
                rdnamespace="4|104",
                rdlimit="max",
                **continuation,
            )
            for p in data["query"]["pages"]:
                for r in p.get("redirects", []):
                    name = r["title"].split(":", 1)[1]
                    if len(name) <= 24 and ("/" not in name or r["ns"] == 104):
                        prefix = "ПРО:" if r["ns"] == 104 else ""
                        redirects[str(p["pageid"])].append(prefix + name)
            continuation = data.get("continue")
        result.update(redirects)
        path.write_text(json.dumps(result, ensure_ascii=False), "utf-8")
    return {int(i): names for i, names in result.items()}


def download():
    all_pages()
    source = candidates()
    missing = sorted(source.keys() - read_pages().keys())
    print(len(source), len(missing), flush=True)
    with (CACHE / "pages.jsonl").open("a", encoding="utf-8") as file:
        for index in range(0, len(missing), BATCH_SIZE):
            pages = fetch_pages(missing[index : index + BATCH_SIZE])
            print(json.dumps(pages, ensure_ascii=False), file=file, flush=True)
            print(index + len(pages), "/", len(missing), flush=True)
    aliases(source)


if __name__ == "__main__":
    download()
