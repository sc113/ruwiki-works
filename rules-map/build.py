"""Сборка статической карты из снимка MediaWiki."""

import json
import math
import re
from collections import Counter, defaultdict
from pathlib import Path

import mwparserfromhell

from bundle import bundle
from collect import (
    AGREEMENT_TEMPLATE,
    AGREEMENTS,
    SUBPAGE_LIMIT,
    PROTECTED_CATEGORIES,
    aliases,
    candidates,
    creation_dates,
    download,
    project_agreements,
    read_pages,
    skip_reason,
    titles,
)
from edits import last_edits
from topics import TOPICS, reviewed_topic
from wiki_api import SNAPSHOT

OUTPUT = Path(__file__).resolve().parent / "site" / "data" / "pages.js"
SKIP_BRANCH = re.compile(
    r"^(?:Вики-конференция \d+|Skype|Вандалы|К выверке|Марафон(?: юниоров)?|КУЛ должен быть очищен|"
    r"Геопозиция анонимных правщиков|Коллективные итоги на КУ|Заявки на (?:статус|снятие) [^/]+|"
    r"Пресса о Википедии|Пресс-релизы|Крупные обсуждения|Конфирмации|Список хороших статей|"
    r"Список статей, которые должны быть во всех языковых версиях|Наиболее редактируемые статьи|"
    r"Участники по числу правок|Самые активные боты|Размер в томах|Мастер статей|"
    r"Что делать, если вас заблокировали\?|Huggle2?|Исправление ссылок на неоднозначности|"
    r"Часто используемые источники|Форум арбитров|Политика русской Википедии по авторитетности источников [^/]+|"
    r"Сверка статей/Список сверяющих|Совет вики-проектов/(?:Каталог проектов|Обсуждение проектов))/"
    r"|^Добротные статьи/(?!Критерии|Процедура)|^Оценка/templates?/"
    r"|^Фильтр правок/Срабатывания|/Архивация|/Дампы/|/Отчёты/|/Лог(?:и/|\d+)"
    r"|^Стратегия движения Викимедиа/(?:вопрос|тема|подст)|^Сверка статей/Заявки",
    re.I,
)
TECH = re.compile(
    r"^Песочница|^Цикл статей года \d|^\d{10,}$|/($|~$|temp\d*$|doc$|строка$|lang$|"
    r"блок-подвал|вариант шапки|banner$|Разметка$|Следующий$|[0-9]{4}(-\d+)*$|сегодня$|config$|"
    r"CheckPageJSON|Typos$|top$|iwlinks$|join$|VisibleAuxiliaryCategories|editintro|элемент$|"
    r"Новая заявка|Старая заявка|Шаблон заявки|Баннер$|Социальные закладки|Подписи$|Школа/|"
    r"тестовый$|ст$|table$|подст$|уведомление$)|\.pl$",
    re.I,
)
SOFT_REDIRECT = re.compile(r"{{\s*(?:soft[ _]?redirect|мягкое перенаправление)\s*\|", re.I)
REDIRECT = re.compile(r"^#(?:redirect|перенаправление)", re.I)
HISTORICAL = {"историческая страница", "устаревшая служебная страница"}
NAVIGATION = "Навигация"
DISAMBIG = "Страница значений"
DISAMBIG_TEMPLATE = re.compile(
    r"(?:шаблон\s*:\s*)?(неоднозначность|дизамбиг|disambig(?:uation)?|dab)", re.I
)
UPDATE = {
    "обновить",
    "устарело",
    "update",
    "актуализировать",
    "renew",
    "информация устарела",
    "устаревшая информация",
}
MARKS = (
    ("Отменённые правила", "Правило", "Отменено"),
    ("Устаревшие проекты правил", "Проект правила", "Устарело"),
    ("Отвергнутые проекты правил", "Проект правила", "Отклонено"),
    ("Правила", "Правило", "Принято"),
    ("Руководства", "Руководство", "Принято"),
    ("Руководства, регулирующие поведение участников", "Руководство", "Принято"),
    ("Разрабатываемые проекты правил", "Проект правила", "В разработке"),
    ("Обсуждаемые правила", "Проект правила", "Обсуждается"),
    ("Соглашения тематических разделов", "Соглашение", None),
    ("Консенсусные эссе", "Консенсусное эссе", None),
    ("Эссе по алфавиту", "Эссе", None),
    ("Информационные страницы", "Информация", None),
    ("Справка", "Справка", None),
)
RULES = [
    (theme, sub, re.compile(pattern, re.I)) for theme, subs in TOPICS.items() for sub, pattern in subs.items()
]
LINK = re.compile(r"\[\[\s*:?((?:ВП|Википедия|Wikipedia|WP|ПРО|Проект):[^\]|#\n]+)", re.I)
WORDS = re.compile("[а-яёa-z]{5,}", re.I)


def excluded(page):
    title = page["title"]
    if any(c.startswith("Архив") or ":Архив" in c for c in page["cats"]):
        return "Архивы"
    if page.get("ns") == 104 or set(PROTECTED_CATEGORIES) & set(page["cats"]):
        return None
    if SKIP_BRANCH.search(title):
        return "Заявки, журналы и серии однотипных страниц"
    intro = page["text"][:300]
    if TECH.search(title) or SOFT_REDIRECT.search(intro) or REDIRECT.search(intro):
        return "Служебные страницы"
    return None


def disambiguation(page):
    # Категория «Неоднозначность» встречается и у самого руководства.
    if page.get("ns", 4) != 4 or any(c.startswith(("Юмор", "Пародии", "1 апреля")) for c in page["cats"]):
        return None
    raw = page["text"]
    if not re.search(r"{{\s*" + DISAMBIG_TEMPLATE.pattern + r"\s*[|}]", raw, re.I):
        return None
    for template in mwparserfromhell.parse(raw).filter_templates(recursive=False):
        match = DISAMBIG_TEMPLATE.fullmatch(str(template.name).strip())
        if match:
            return "Шаблон:" + match[1].capitalize()
    return None


def classify(page, project=None):
    cats = page["cats"]
    evidence = [c for c, _, _ in MARKS if c in cats]
    kind, status = next(((k, s) for c, k, s in MARKS if c in cats), ("Другие страницы", None))
    raw = page["text"]
    if not evidence and not project and (marker := disambiguation(page)):
        return DISAMBIG, "Без отметки", [marker]
    if project:
        kind = "Соглашение проекта"
        if project.get("categorymembers") and AGREEMENTS not in evidence:
            evidence.append(AGREEMENTS)
        if project.get("embeddedin"):
            evidence.append(AGREEMENT_TEMPLATE)
        for template in mwparserfromhell.parse(raw[:1500]).filter_templates(recursive=False):
            if (
                template.name.matches("Внимание")
                and template.has(1)
                and re.match(r"\s*(?:данное |это )?соглашение устарело\b", str(template.get(1).value), re.I)
            ):
                status = "Устарело"
                evidence.append("Шаблон:Внимание")
                break
    if re.search(
        r"{{\s*(историческая|устаревш|обновить|устарело|update|актуализировать|renew|информация устарела)",
        raw,
        re.I,
    ):
        for template in mwparserfromhell.parse(raw).filter_templates(recursive=False):
            name = str(template.name).strip().lower().replace("_", " ")
            if name in HISTORICAL or name in UPDATE:
                evidence.append("Шаблон:" + name.capitalize())
                status = status or ("Историческая" if name in HISTORICAL else "Нужно обновить")
                break
    return kind, status or "Без отметки", evidence


def plain(text):
    text = re.sub(
        r"<!--.*?-->|<ref\b[^>]*>.*?</ref>|\[\[(?:Файл|Изображение|Категория|File|Image|Category):.*?\]\](?:[^\n]*?\]\])?",
        "",
        text,
        flags=re.I | re.S,
    )
    code = mwparserfromhell.parse(text)
    for tag in code.filter_tags(recursive=False):
        if str(tag.tag).lower() in {
            "gallery",
            "ref",
            "pre",
            "table",
            "inputbox",
            "syntaxhighlight",
            "nowiki",
            "source",
            "templatedata",
        }:
            code.remove(tag)
    return code.strip_code().strip()


def summary(page):
    raw = page["text"][:6500]
    if REDIRECT.search(raw[:300]):
        return ""
    code = mwparserfromhell.parse(raw)
    for tpl in code.filter_templates():
        if str(tpl.name).strip().lower() in (
            "вкратце",
            "кратко",
            "в двух словах",
            "руководство в 2-х словах",
        ) and tpl.has(1):
            raw = str(tpl.get(1).value).strip()
            raw = raw[:1].upper() + raw[1:]
            break
    else:
        if page.get("ns") != 104 and "Правила" not in page["cats"] and "Руководства" not in page["cats"]:
            raw = raw.split("\n==")[0]
        raw = re.sub(r"</?noinclude>", "", raw, flags=re.I)
    clean = plain(raw)
    lines = []
    for line in clean.splitlines():
        line = " ".join(line.split()).strip(" *:;#")
        if len(line) < 28 or not re.match(r"[«„\"А-ЯЁA-Z0-9]", line) or "''" in line:
            continue
        if re.search(
            r"[{}|\[\]<>=]|__[A-Z]+__|\bUTC\b|\d+:\d+|^(?:См\.|Смотрите|Запрос |Перейти |Внимание|Последн[ея]|Данная страница является архивом|В этой статье|Участник:|Файл:|https?:)",
            line,
        ):
            continue
        lines.append(line)
        if len(line) >= 55:
            break
    result = " ".join(lines)
    if result and result[-1] not in ".!?…»" and len(result) <= 235:
        return result.rstrip(" ,:;") + "…"
    if len(result) <= 235:
        return result
    sentences = re.split(r"(?<=[.!?])\s+(?=[А-ЯЁA-Z])", result[:235])
    complete = " ".join(sentences[:-1])
    return complete if len(complete) >= 70 else result[:232].rsplit(" ", 1)[0].rstrip(",.:;") + "…"


def norm(value):
    return value.replace("_", " ").strip().lower().replace("ё", "е")


def link_key(value):
    name = re.sub(r"^(?:вп|википедия|wikipedia|wp):\s*", "", norm(value))
    return re.sub(r"^про:\s*", "проект:", name)


def topic_for(page, *, for_similarity=False):
    title = page["title"]
    cats = page["cats"]
    if page.get("ns") == 104:
        title = title.removeprefix("Проект:").split("/", 1)[-1]
        cats = []
    if any(c.startswith(("Юмор", "Фауна Википедии", "Пародии", "«Болезни»")) for c in cats):
        return "Викикультура", "Юмор"
    if not for_similarity and page.get("ns", 4) == 4:
        reviewed = reviewed_topic(title, cats)
        if reviewed:
            return reviewed
    if title.startswith(("Гаджеты/", "Викимедиа", "Именование статей/")):
        title = title.split("/")[0]
    for label in [title] + [
        c.removeprefix("Эссе:")
        for c in cats
        if not c.startswith(("Страницы ", "Страницы,", "Статьи с ", "Статьи без "))
    ]:
        for theme, sub, pattern in RULES:
            if pattern.search(label):
                return theme, sub
    if page.get("ns") == 104:
        return "Значимость и содержание", "Тематические статьи"
    return None


def vector(page, links):
    terms = Counter()
    for word in WORDS.findall(norm(page["text"][:10000])):
        terms[word[:6]] += 1
    weights = {w: 1 + math.log(n) for w, n in terms.items()}
    for word in WORDS.findall(norm(page["title"])):
        weights[word[:6]] = 5
    for target in links:
        weights["@" + str(target)] = 4
    for cat in page["cats"]:
        if cat not in PROTECTED_CATEGORIES and not cat.startswith(("Страницы ", "Страницы,", "Статьи с ")):
            weights["#" + cat] = 4
    return weights


def page_index(pages, shortcuts):
    names = {link_key(t): i for i in pages for t in shortcuts.get(i, [])}
    names.update({link_key(p["title"]): i for i, p in pages.items()})
    return names


def related(pages, shortcuts):
    """Ближайшие страницы по TF-IDF с дополнительным весом прямых викиссылок."""
    names = page_index(pages, shortcuts)
    incoming = Counter()
    links = {}
    vectors = {}
    df = Counter()
    for i, page in pages.items():
        targets = {names.get(link_key(t)) for t in LINK.findall(page["text"][:65000])} - {None, i}
        links[i] = targets
        incoming.update(targets)
        vectors[i] = vector(page, targets)
        df.update(vectors[i].keys())

    index = defaultdict(list)
    scores = defaultdict(Counter)
    for i, terms in vectors.items():
        weights = {
            t: v * math.log(len(pages) / df[t]) for t, v in terms.items() if 1 < df[t] < len(pages) / 4
        }
        length = math.hypot(*weights.values()) or 1
        for t, value in weights.items():
            fraction = value / length
            for j, other in index[t]:
                scores[i][j] += other * fraction
                scores[j][i] += other * fraction
            index[t].append((i, fraction))
        for j in sorted(links[i]):
            weight = 0.21 / (1 + incoming[j] / 60)
            scores[i][j] += weight
            scores[j][i] += weight * 0.6
    return scores, incoming


def select_pages(source, keep, pages, overrides=None):
    """Записать каждое исключение ровно на том этапе, где страница отсеялась."""
    roots = Counter(t.split("/")[0] for t in source.values() if "/" in t)
    overrides = overrides or {}
    omitted = defaultdict(lambda: defaultdict(list))

    def omit(i, reason, title):
        if overrides.get(str(i)) == "exclude":
            reason = "Исключены вручную"
        root, slash, tail = title.partition("/")
        group = ""
        if reason == "Служебные страницы" and i in pages and SOFT_REDIRECT.search(pages[i]["text"][:300]):
            root, _, tail = title.partition(":")
            root, slash = root + ":", ""
            group = "Мягкие перенаправления"
        omitted[reason][root, group].append((slash + tail, i))

    for i, title in source.items():
        if i not in keep:
            omit(i, skip_reason(title, roots), "Википедия:" + title)
    selected = {}
    for i, title in keep.items():
        mode = overrides.get(str(i))
        if i not in pages:
            omit(i, "Недоступны при загрузке", "Википедия:" + title if i in source else title)
            continue
        reason = excluded(pages[i])
        if mode == "exclude" or (reason and mode != "include"):
            omit(i, reason, "Википедия:" + title if i in source else title)
        else:
            selected[i] = pages[i]
    index = {}
    for reason, branches in omitted.items():
        index[reason] = []
        for (root, group), items in sorted(branches.items()):
            tails, ids = zip(*sorted(items))
            entry = dict(root=root, tails=list(tails), ids=list(ids))
            if group:
                entry["group"] = group
            index[reason].append(entry)
    return selected, index


def build(overrides=None):
    source = titles()
    projects = project_agreements()
    keep = candidates(overrides)
    pages = read_pages()
    shortcuts = aliases(keep)
    selected, index = select_pages(source, keep, pages, overrides)
    reasons = {reason: sum(len(b["tails"]) for b in branches) for reason, branches in index.items()}

    created = creation_dates(selected)
    edits = last_edits(selected)
    classes = {i: classify(p, projects.get(i)) for i, p in selected.items()}
    documents = {i: p for i, p in selected.items() if classes[i][0] != DISAMBIG}
    names = page_index(documents, shortcuts)
    scores, incoming = related(documents, shortcuts)
    result = []
    for i, p in selected.items():
        kind, status, evidence = classes[i]
        if kind == DISAMBIG:
            topic = NAVIGATION, "Страницы значений"
            targets = (names.get(link_key(t)) for t in LINK.findall(p["text"]))
            related_ids = list(dict.fromkeys(t for t in targets if t is not None))
            description = " · ".join(documents[t]["title"] for t in related_ids)
        else:
            topic = topic_for(p)
            related_ids = [j for j, s in scores[i].most_common(5) if s >= 0.055]
            description = summary(p)
        if not topic:
            votes = Counter()
            for j, score in scores[i].most_common(12):
                if score <= 0.05:
                    break
                # Точечные уточнения ветки не должны менять темы соседних документов.
                candidate = topic_for(documents[j], for_similarity=True)
                if candidate:
                    votes[candidate] += score**2
            topic = votes.most_common(1)[0][0] if votes else ("Сообщество и проекты", "Совместная работа")
        result.append(
            dict(
                id=i,
                ns=p.get("ns", 4),
                title=p["title"],
                rev=p["rev"],
                created=created[i],
                date=p["date"],
                modified=edits[i]["date"],
                modifiedRev=edits[i]["rev"],
                kind=kind,
                status=status,
                evidence=evidence,
                aliases=shortcuts[i],
                summary=description,
                links=incoming[i],
                topic=topic[0],
                sub=topic[1],
                similar=related_ids,
            )
        )
    assert len(result) + sum(reasons.values()) == len(source) + len(projects)
    data = dict(
        date=SNAPSHOT,
        total=len(source) + len(projects),
        wikipedia=len(source),
        projects=sum(p["ns"] == 104 for p in result),
        limit=SUBPAGE_LIMIT,
        excluded=reasons,
        exclusionIndex=index,
        topics=[*TOPICS, NAVIGATION],
        pages=result,
    )
    print(len(result), reasons)
    for key in ("topic", "kind", "status"):
        print(Counter(p[key] for p in result))
    return data


if __name__ == "__main__":
    download()
    data = build()
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    temp = OUTPUT.with_suffix(".tmp")
    temp.write_text(
        "window.RULESMAP=" + json.dumps(data, ensure_ascii=False, separators=(",", ":")) + ";\n", "utf-8"
    )
    temp.replace(OUTPUT)
    bundle()
