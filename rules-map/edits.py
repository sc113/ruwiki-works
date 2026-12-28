"""Последняя правка вне действующих и бывших ботов русской Википедии."""

import json
from datetime import date

from wiki_api import CACHE, query

# Личные и служебные учётные записи с временным флагом бота.
BOT_EXCEPTIONS = {
    264,      # Wind
    31275,    # Alex Smotrov
    1760134,  # Martin Urbanec
    2564096,  # Martin Urbanec (WMF)
}


def entries(module, **params):
    continuation = {}
    while continuation is not None:
        data = query(list=module, **params, **continuation)
        yield from data["query"][module]
        continuation = data.get("continue")


def account_ids(targets):
    """Сопоставить получателей флага с ID. Старое имя могло перейти другому участнику."""
    pending = targets.copy()
    ids = set()
    while pending:
        batch = {name: pending.pop(name) for name in list(pending)[:50]}
        users = query(list="users", ususers="|".join(batch), usprop="registration")["query"]["users"]
        if {u["name"] for u in users} != batch.keys():
            raise ValueError("Неполный ответ при проверке получателей флага бота")
        for user in users:
            name = user["name"]
            stamp = batch[name]
            if "userid" in user and (user.get("registration") or "") <= stamp:
                ids.add(user["userid"])
                continue
            # В ранних журналах новое имя записано в поле 0.
            events = entries("logevents", letype="renameuser", letitle="User:" + name,
                             ledir="newer", lestart=stamp, leprop="timestamp|details", lelimit=1)
            event = next(events, {})
            params = event.get("params", {})
            new_name = params.get("newuser") or params.get("0")
            if not new_name or event["timestamp"] <= stamp:
                raise ValueError(f"Не найден получатель флага бота {name}")
            pending[new_name] = max(pending.get(new_name, ""), event["timestamp"])
    return ids


def bot_accounts():
    """Первый запуск читает журнал целиком, следующие — до последней известной записи."""
    path = CACHE.parent / "bot-history.json"
    previous = json.loads(path.read_text("utf-8")) if path.exists() else {}
    if previous.get("snapshot") == CACHE.name:
        return set(previous["ids"]) - BOT_EXCEPTIONS

    current = {u["userid"] for u in entries("allusers", augroup="bot", aulimit="max")}
    if not current:
        raise ValueError("Не получен список ботов рувики")
    through = previous.get("through")
    bounds = {"leend": through} if through else {}
    targets = {}
    for event in entries("logevents", leaction="rights/rights", leprop="title|timestamp|details",
                         lelimit="max", **bounds):
        stamp = event["timestamp"]
        through = max(through or "", stamp)
        params = event.get("params", {})
        if "bot" in params.get("oldgroups", []) or "bot" in params.get("newgroups", []):
            # В поле userid журнала указан исполнитель, получатель задан заголовком.
            name = event["title"].split(":", 1)[1]
            targets.setdefault(name, stamp)
    if not through or (not previous and not targets):
        raise ValueError("Не получена история флага бота в рувики")
    ids = current.union(previous.get("ids", []), account_ids(targets))
    if not all(type(uid) is int and uid > 0 for uid in ids):
        raise ValueError("Некорректный ID бота рувики")
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(dict(snapshot=CACHE.name, through=through, ids=sorted(ids))), "utf-8")
    temp.replace(path)
    return ids - BOT_EXCEPTIONS


def history(page_id, page, limit):
    """Начать с версии снимка, даже если на сайте уже есть более свежие правки."""
    continuation = {}
    first = True
    while continuation is not None:
        data = query(
            prop="revisions", pageids=page_id, rvstartid=page["rev"], rvdir="older",
            rvprop="ids|timestamp|userid", rvlimit=limit, **continuation,
        )
        item, = data["query"]["pages"]
        if item.get("pageid") != page_id or not item.get("revisions"):
            raise ValueError(f"Недоступна история страницы {page_id}")
        for revision in item["revisions"]:
            if first and revision["revid"] != page["rev"]:
                raise ValueError(f"В истории нет версии снимка страницы {page_id}")
            first = False
            yield revision
        continuation = data.get("continue")


def last_edit(page_id, page, bots, cached):
    head = page["rev"]
    # Смена флага важна только для найденного автора и пропущенных ботов этой страницы.
    if cached and (cached["editor"] in bots or not bots.issuperset(cached["bots"])):
        cached = None
    if cached and cached["head"] == head:
        return cached
    if "editor" in page and page["editor"] not in bots:
        return dict(head=head, rev=head, date=page["date"], editor=page["editor"], bots=[])
    if cached and page.get("parent") == cached["head"] and page.get("editor") in bots:
        return dict(cached, head=head, bots=sorted({*cached["bots"], page["editor"]}))
    skipped = set()
    for rev in history(page_id, page, 50 if cached else "max"):
        if cached and rev["revid"] == cached["head"]:
            return dict(cached, head=head, bots=sorted(skipped.union(cached["bots"])))
        # У анонимных и скрытых авторов нет подтверждённого флага.
        uid = 0 if "userhidden" in rev else rev["userid"]
        if uid not in bots:
            day = date.fromisoformat(rev["timestamp"][:10]).isoformat()
            return dict(head=head, rev=rev["revid"], date=day, editor=uid, bots=sorted(skipped))
        skipped.add(uid)
    return dict(head=head, rev=None, date=None, editor=None, bots=sorted(skipped))


def last_edits(pages):
    """Кеш хранит только результат и идентификаторы для проверки флагов, без текстов истории."""
    bots = bot_accounts()
    path = CACHE.parent / "edits.json"
    previous = json.loads(path.read_text("utf-8")) if path.exists() else {}
    result = {}
    for i, page in pages.items():
        edit = last_edit(i, page, bots, previous.get(str(i)))
        if edit["date"] and edit["date"] > page["date"]:
            raise ValueError(f"Дата правки позже версии снимка страницы {i}")
        result[i] = edit
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(result, separators=(",", ":")), "utf-8")
    temp.replace(path)
    return result
