"""Собирает сводку и разбивку по личным скриптам рувики."""

import calendar
import gzip
import json
import re
import time
import unicodedata
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from html import escape
from http.client import HTTPException, HTTPSConnection
from os import environ
from urllib.parse import (
    parse_qs,
    quote,
    quote_plus,
    unquote,
    urlencode,
    urljoin,
    urlsplit,
)

import tree_sitter_javascript
from tree_sitter import Language, Parser, Query, QueryCursor

# Настройки
MIN_GLOBAL_OWNER_EDITS = 10
MAX_GLOBAL_OWNER_RUWIKI_RANK = 5
ACTIVITY_MONTHS = 1
MIN_SCRIPT_USERS = 2
REQUEST_INTERVAL = 0.325
REQUEST_TIMEOUT = 45
REPLICA_HOST = "ruwiki.analytics.db.svc.wikimedia.cloud"
REPLICA_PORT = 3306

RUWIKI = "ru.wikipedia.org"
META = "meta.wikimedia.org"
WIKIDATA = "www.wikidata.org"
API_BATCH_SIZE = 50
PERSONAL_SCRIPTS = (
    "common.js",
    "monobook.js",
    "vector.js",
    "vector-2022.js",
    "cologneblue.js",
    "minerva.js",
    "timeless.js",
    "simple.js",
    "myskin.js",
    "modern.js",
)
GLOBAL_SCRIPT = "global.js"
SPECIAL_WIKIS = {
    "commons.wikimedia.org": "commons",
    META: "meta",
    "species.wikimedia.org": "species",
    "incubator.wikimedia.org": "incubator",
    "outreach.wikimedia.org": "outreach",
    "foundation.wikimedia.org": "foundation",
    WIKIDATA: "wikidata",
    "www.mediawiki.org": "mw",
    "www.wikifunctions.org": "wikifunctions",
    "wikisource.org": "oldwikisource",
}
HOST_BY_PREFIX = {prefix: host for host, prefix in SPECIAL_WIKIS.items()}
LANGUAGE = r"[a-z][a-z0-9]*(?:-[a-z0-9]+)*"
LANGUAGE_WIKI = re.compile(
    rf"({LANGUAGE})\.(wikipedia|wiktionary|wikibooks|wikinews|wikiquote|wikisource|wikiversity|wikivoyage)\.org"
)
USER_NAMESPACE_ALIASES = {"user", "u", "у", "участник", "участница"}
NAMESPACE_ALIASES = {
    **dict.fromkeys(USER_NAMESPACE_ALIASES | {"користувач", "користувачка"}, "User"),
    **dict.fromkeys(("вп", "википедия", "вікіпедія"), "Project"),
}

TITLE_LOADERS = {
    b"importScript",
    b"importImmutableScript",
    b"loadScriptVersion",
    b"loadScriptVersionCrossWiki",
}
URL_LOADERS = {
    b"importScriptURI",
    b"mw.loader.load",
    b"mw.loader.getScript",
    b"$.getScript",
    b"jQuery.getScript",
}
SCRIPT_LOADERS = TITLE_LOADERS | URL_LOADERS
LOADER_NAMES = frozenset(name.rsplit(b".", 1)[-1] for name in SCRIPT_LOADERS)
JAVASCRIPT = Language(tree_sitter_javascript.language())
SCRIPT_CALL = Query(
    JAVASCRIPT,
    "(call_expression function: [(identifier) (member_expression)] @callee"
    " arguments: (arguments) @arguments)",
)
JS_REDIRECT_MARKER = re.compile(r"\A[\s\ufeff]*/\*\s*#REDIRECT\s*\*/", re.IGNORECASE)
JS_ESCAPE = re.compile(
    r"\\(?:u\{(?P<point>[\da-fA-F]+)\}|u(?P<unit>[\da-fA-F]{4})|x(?P<hex>[\da-fA-F]{2})"
    r"|(?P<octal>[0-3][0-7]{0,2}|[4-7][0-7]?)|\r\n?|[\n\u2028\u2029]|(?P<simple>.))",
    re.ASCII,
)
JS_CONTROL_ESCAPES = dict(zip("bfnrtv", "\b\f\n\r\t\v"))
INVALID_TITLE = re.compile(r"[<>\[\]|{}]")
CIRRUS_REGEX_SPECIAL = re.compile(r'([.?+*|{}\[\]()"\\#@&<>~/])')
WIKITEXT_QUERY_UNSAFE = re.compile(r"[^\w./:()$*,@~^!|\\-]+")
RETRYABLE_API_ERRORS = {
    "maxlag",
    "ratelimited",
    "readonly",
    "cirrussearch-backend-error",
    "cirrussearch-too-busy-error",
    "cirrussearch-regex-too-busy-error",
}


@dataclass(frozen=True)
class ScriptUse:
    source: str
    owner: str
    host: str
    title: str
    source_is_redirect: bool = False


@dataclass(frozen=True)
class ScriptTitles:
    imported: str
    canonical: str


@dataclass(frozen=True)
class ScriptSummary:
    title: str
    redirects: dict[str, dict[str, set[str]]]
    active_count: int
    total: int
    local_count: int
    global_count: int


class WikiApiError(RuntimeError):
    pass


class RetryableWikiApiError(WikiApiError):
    def __init__(self, reason, retry_after=None):
        super().__init__(reason)
        self.retry_after = retry_after


class WikiApi:
    def __init__(self, *, user_agent, checkpoint, progress):
        self.user_agent = user_agent
        self.checkpoint = checkpoint
        self.progress = progress
        self.connections = {}
        self.next_request = 0.0
        self.requests = 0

    def close(self):
        for connection in self.connections.values():
            connection.close()

    def wait(self, delay):
        deadline = time.monotonic() + delay
        while True:
            self.checkpoint()
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return
            time.sleep(min(2, remaining))

    def read(self, host, payload):
        headers = {"User-Agent": self.user_agent, "Accept-Encoding": "gzip"}
        path, method, body = "/w/api.php", "GET", None
        if len(payload) > 1600:
            method, body = "POST", payload.encode("ascii")
            headers.update(
                {
                    "Content-Type": "application/x-www-form-urlencoded",
                    "Promise-Non-Write-API-Action": "true",
                }
            )
        else:
            path += "?" + payload

        for _ in range(6):
            connection = self.connections.get(host)
            if connection is None:
                connection = self.connections[host] = HTTPSConnection(
                    host, timeout=REQUEST_TIMEOUT
                )
            self.wait(max(0, self.next_request - time.monotonic()))
            self.next_request = time.monotonic() + REQUEST_INTERVAL
            self.requests += 1
            try:
                connection.request(method, path, body=body, headers=headers)
                with connection.getresponse() as response:
                    status, headers_received, data = (
                        response.status,
                        response.headers,
                        response.read(),
                    )
            except (OSError, HTTPException):
                self.connections.pop(host).close()
                raise
            if status not in {301, 302, 303, 307, 308} or not headers_received.get(
                "Location"
            ):
                return status, headers_received, data
            target = urlsplit(
                urljoin(f"https://{host}{path}", headers_received["Location"])
            )
            if (
                target.scheme != "https"
                or target.path != "/w/api.php"
                or target.netloc.lower() != target.hostname
                or wiki_prefix(target.hostname) is None
            ):
                raise WikiApiError(
                    f"Неожиданное перенаправление API с {host} на {target.geturl()}"
                )
            host = target.hostname
        raise WikiApiError(f"Слишком много перенаправлений API для {host}")

    def read_query_result(self, host, fields):
        try:
            status, headers, body = self.read(host, urlencode(fields))
        except (OSError, HTTPException) as error:
            raise RetryableWikiApiError(str(error)) from error

        retry_after = headers.get("Retry-After")
        if status in {429, 500, 502, 503, 504}:
            raise RetryableWikiApiError(f"HTTP {status}", retry_after)
        if not 200 <= status < 300:
            raise WikiApiError(f"{host} · HTTP {status}")
        try:
            if headers.get("Content-Encoding") == "gzip":
                body = gzip.decompress(body)
            result = json.loads(body)
        except (ValueError, OSError, EOFError) as error:
            raise WikiApiError(f"{host} · API вернул нечитаемый ответ") from error

        if "query" in result and "error" not in result:
            return result
        error = result.get("error", {})
        reason = error.get("info", "В ответе API отсутствуют данные запроса")
        if error.get("code") not in RETRYABLE_API_ERRORS:
            raise WikiApiError(f"{host} · {reason}")
        # A Wikidata SPARQL delay does not affect Action API page-title queries.
        if host == WIKIDATA and error.get("type") == "wikibase-queryservice":
            fields.pop("maxlag", None)
        raise RetryableWikiApiError(reason, retry_after)

    def query(self, host, **params):
        if wiki_prefix(host) is None:
            raise WikiApiError(f"Неизвестный адрес Wikimedia {host}")
        fields = {
            **params,
            "action": "query",
            "format": "json",
            "formatversion": 2,
            "maxlag": 5,
        }
        for attempt in range(8):
            try:
                return self.read_query_result(host, fields)
            except RetryableWikiApiError as error:
                if attempt == 7:
                    raise WikiApiError(f"{host} · {error}") from error
                delay = max(
                    min(60, 2 ** (attempt + 2)), retry_seconds(error.retry_after)
                )
                self.progress(f"{host} · повтор через {delay:.0f} с ({error})")
                self.wait(delay)


def retry_seconds(header):
    if not header:
        return 0
    if header.isdecimal():
        return int(header)
    try:
        return (
            parsedate_to_datetime(header) - datetime.now(timezone.utc)
        ).total_seconds()
    except (TypeError, ValueError):
        return 0


def wiki_prefix(host):
    if host == RUWIKI:
        return ""
    if host in SPECIAL_WIKIS:
        return SPECIAL_WIKIS[host] + ":"
    match = LANGUAGE_WIKI.fullmatch(host or "")
    if not match:
        return None
    language, project = match.groups()
    return language + ":" if project == "wikipedia" else f"{project}:{language}:"


def user_namespace(title, display="User"):
    namespace, separator, name = title.partition(":")
    if separator and namespace.casefold() in USER_NAMESPACE_ALIASES:
        return f"{display}:{name}"
    return title


def report_title(host, title):
    return wiki_prefix(host) + user_namespace(title)


def unescape_js(match):
    code = match["point"] or match["unit"] or match["hex"]
    if code:
        return chr(int(code, 16))
    if match["octal"]:
        return chr(int(match["octal"], 8))
    return JS_CONTROL_ESCAPES.get(match["simple"], match["simple"] or "")


def js_string(node, *, allow_concatenation=False):
    parts = []
    pending = [node]
    try:
        while pending:
            part = pending.pop()
            if part.has_error:
                return None
            if part.type == "string":
                parts.append(JS_ESCAPE.sub(unescape_js, part.text[1:-1].decode()))
            elif part.type == "parenthesized_expression":
                pending.extend(
                    child for child in part.named_children if not child.is_extra
                )
            elif (
                allow_concatenation
                and part.type == "binary_expression"
                and part.child_by_field_name("operator").type == "+"
            ):
                pending.append(part.child_by_field_name("right"))
                pending.append(part.child_by_field_name("left"))
            else:
                return None
        value = "".join(parts)
        if any(unicodedata.category(char) == "Cs" for char in value):
            value = value.encode("utf-16-le", "surrogatepass").decode("utf-16-le")
        return value.strip()
    except ValueError:
        return None


def javascript_name(node):
    parts = []
    while node.type == "member_expression":
        property_node = node.child_by_field_name("property")
        if property_node is None or property_node.type != "property_identifier":
            return None
        parts.append(property_node.text)
        node = node.child_by_field_name("object")
    if node.type == "identifier":
        parts.append(node.text)
        parts.reverse()
        if parts[0] in {b"window", b"globalThis"}:
            parts = parts[1:]
        if parts and parts[0] == b"mediaWiki":
            parts[0] = b"mw"
        return b".".join(parts)
    return None


def script_calls(content):
    source = content.encode("utf-8")
    if not any(name in source for name in LOADER_NAMES):
        return
    tree = Parser(JAVASCRIPT).parse(source)
    for _, captures in QueryCursor(SCRIPT_CALL).matches(tree.root_node):
        name = javascript_name(captures["callee"][0])
        arguments = captures["arguments"][0]
        if name in SCRIPT_LOADERS and not arguments.has_error:
            values = [child for child in arguments.named_children if not child.is_extra]
            if values:
                yield name, values


def is_js_redirect(content):
    if not JS_REDIRECT_MARKER.match(content):
        return False
    root = Parser(JAVASCRIPT).parse(content.encode("utf-8")).root_node
    statements = [node for node in root.named_children if not node.is_extra]
    if (
        root.has_error
        or len(statements) != 1
        or statements[0].type != "expression_statement"
    ):
        return False
    call = statements[0].named_child(0)
    if (
        call.type != "call_expression"
        or javascript_name(call.child_by_field_name("function")) != b"mw.loader.load"
    ):
        return False
    arguments = call.child_by_field_name("arguments")
    return (
        arguments.type == "arguments"
        and arguments.named_child_count == 1
        and arguments.named_child(0).type == "string"
    )


def script_call_host(name, arguments):
    if name == b"loadScriptVersionCrossWiki":
        host = (js_string(arguments[0]) or "").lower()
        return host if wiki_prefix(host) is not None else None
    if name != b"importScript" or len(arguments) == 1:
        return RUWIKI
    language = js_string(arguments[1])
    if language is None:
        return None
    language = language.lower()
    if not language:
        return RUWIKI
    if not re.fullmatch(LANGUAGE, language):
        return None
    return HOST_BY_PREFIX.get(language, f"{language}.wikipedia.org")


def script_title_from_url(argument, host):
    try:
        url = urlsplit(urljoin(f"https://{host}/", argument))
        default_port = {"http": 80, "https": 443}.get(url.scheme)
        if (
            not url.hostname
            or not default_port
            or url.port not in (None, default_port)
            or url.username is not None
        ):
            return None
        target_host = url.hostname.replace(".m.", ".")
        if wiki_prefix(target_host) is None:
            return None
    except ValueError:
        return None
    parameters = parse_qs(url.query, keep_blank_values=True)
    if any(value.lower() == "text/css" for value in parameters.get("ctype", ())):
        return None
    if url.path.startswith("/wiki/"):
        return target_host, unquote(url.path.removeprefix("/wiki/"))
    if url.path == "/w/index.php" and parameters.get("title"):
        return target_host, parameters["title"][-1]
    return None


def script_call_target(name, arguments):
    title_index = int(name == b"loadScriptVersionCrossWiki")
    if len(arguments) <= title_index:
        return None
    if name == b"mw.loader.load" and len(arguments) > 1:
        mime_type = js_string(arguments[1])
        if mime_type is not None and mime_type not in {"", "text/javascript"}:
            return None
    host = script_call_host(name, arguments)
    title = js_string(arguments[title_index], allow_concatenation=name in URL_LOADERS)
    if not host or not title:
        return None
    if title.lower().startswith(("/", "http://", "https://")):
        if name in URL_LOADERS or name == b"importScript":
            return script_title_from_url(title, host)
        return None
    return (host, title) if name in TITLE_LOADERS else None


def normalize_script_title(host, title):
    title = title.partition("#")[0].lstrip(" :").rstrip()
    if host == RUWIKI and title.lower().startswith("ru:"):
        title = title[3:].lstrip()
    namespace, colon, rest = title.partition(":")
    alias = NAMESPACE_ALIASES.get(namespace.strip().casefold())
    if colon and alias:
        title = f"{alias}:{rest}"
    if (
        title
        and not title.lower().endswith(".css")
        and not INVALID_TITLE.search(title)
        and all(unicodedata.category(char) != "Cc" for char in title)
    ):
        return title
    return None


def script_imports(content, source, owner):
    source_is_redirect = is_js_redirect(content)
    for name, arguments in script_calls(content):
        if target := script_call_target(name, arguments):
            host, title = target
            if normalized := normalize_script_title(host, title):
                yield ScriptUse(source, owner, host, normalized, source_is_redirect)


def batches(values, size=API_BATCH_SIZE):
    values = tuple(values)
    for start in range(0, len(values), size):
        yield values[start : start + size]


def queries(api, host, **params):
    while True:
        response = api.query(host, **params)
        if params.get("list") == "search" and response.get("warnings"):
            raise WikiApiError(
                f"{host} · предупреждение поиска: {response['warnings']}"
            )
        yield response["query"]
        continuation = response.get("continue")
        if not continuation:
            break
        params.update(continuation)


def page_owner(title, filenames):
    _, colon, path = title.partition(":")
    owner, slash, filename = path.partition("/")
    if colon and owner and slash and filename in filenames:
        return owner.replace("_", " ")
    return None


def personal_script_title_query(filenames):
    stems = "|".join(
        CIRRUS_REGEX_SPECIAL.sub(r"\\\1", name.removesuffix(".js"))
        for name in filenames
    )
    return rf"intitle:/^[^\/]+\/({stems})\.js$/"


def search_script_pages(api, host, filenames):
    pages = {}
    seen = set()
    expected = 0
    for result in queries(
        api,
        host,
        list="search",
        srnamespace=2,
        srlimit="max",
        srinfo="totalhits",
        srprop="redirecttitle",
        srsort="title_natural_asc",
        srsearch=personal_script_title_query(filenames),
    ):
        total = result.get("searchinfo", {}).get("totalhits")
        if total is None:
            raise WikiApiError(f"{host} · поиск не сообщил число результатов")
        expected = max(expected, total)
        for hit in result["search"]:
            seen.add(hit["title"])
            for title in (hit["title"], hit.get("redirecttitle", "")):
                if owner := page_owner(title, filenames):
                    pages[title] = owner
    if len(seen) < expected:
        raise WikiApiError(
            f"{host} · поиск вернул {len(seen)} уникальных результатов из {expected}"
        )
    return pages


def global_script_pages(api, local_owners):
    owners = dict.fromkeys(search_script_pages(api, META, (GLOBAL_SCRIPT,)).values())
    selected = [owner for owner in owners if owner in local_owners]
    for batch in batches(owner for owner in owners if owner not in local_owners):
        users = api.query(
            RUWIKI, list="users", usprop="editcount", ususers="|".join(batch)
        )["query"]["users"]
        selected.extend(
            user["name"]
            for user in users
            if (user.get("editcount") or 0) >= MIN_GLOBAL_OWNER_EDITS
        )
    return {f"User:{owner}/{GLOBAL_SCRIPT}": owner for owner in selected}


def load_script_imports(api, host, owners_by_title):
    for titles in batches(owners_by_title):
        owners = {title: owners_by_title[title] for title in titles}
        for result in queries(
            api,
            host,
            prop="revisions",
            rvprop="content",
            rvslots="main",
            titles="|".join(titles),
        ):
            for alias in result.get("normalized", []):
                if alias["from"] in owners:
                    owners[alias["to"]] = owners[alias["from"]]
            for page in result.get("pages", ()):
                title = page["title"]
                revisions = page.get("revisions", ())
                if title not in owners or not revisions:
                    continue
                content = (
                    revisions[0].get("slots", {}).get("main", {}).get("content", "")
                )
                yield from script_imports(
                    content, report_title(host, title), owners[title]
                )


def filter_global_imports(api, imports, local_owners):
    imports = list(imports)
    candidates = dict.fromkeys(
        use.owner for use in imports if use.owner not in local_owners
    )
    api.progress(f"Проверяю место рувики у {len(candidates)} владельцев global.js")
    selected = set()
    for index, owner in enumerate(candidates, start=1):
        user = api.query(META, meta="globaluserinfo", guiuser=owner, guiprop="merged")[
            "query"
        ]["globaluserinfo"]
        counts = {wiki["wiki"]: wiki["editcount"] for wiki in user.get("merged", ())}
        ruwiki_edits = counts.get("ruwiki")
        if (
            ruwiki_edits is not None
            and sum(count > ruwiki_edits for count in counts.values())
            < MAX_GLOBAL_OWNER_RUWIKI_RANK
        ):
            selected.add(owner)
        if index % 100 == 0:
            api.progress(f"Проверено {index} из {len(candidates)}")
    api.progress(
        f"Рувики входит в топ-{MAX_GLOBAL_OWNER_RUWIKI_RANK} у {len(selected)} владельцев без локального JS",
    )
    return [
        use for use in imports if use.owner in local_owners or use.owner in selected
    ]


def follow_redirects(title, redirects):
    visited = set()
    while title in redirects and title not in visited:
        visited.add(title)
        title = redirects[title]
    return title


def title_resolutions(api, host, titles):
    result = api.query(host, redirects=1, iwurl=1, titles="|".join(titles))["query"]
    normalized = {row["from"]: row["to"] for row in result.get("normalized", ())}
    redirects = {row["from"]: row["to"] for row in result.get("redirects", ())}
    interwiki = {row["title"]: row["url"] for row in result.get("interwiki", ())}
    pages = {
        page["title"] for page in result.get("pages", ()) if not page.get("invalid")
    }
    for title in titles:
        source = normalized.get(title, title)
        target = follow_redirects(source, redirects)
        imported = report_title(host, source)
        canonical = report_title(host, target) if target in pages else imported
        url = interwiki.get(target)
        route = script_title_from_url(url, host) if url else None
        yield title, ScriptTitles(imported, canonical), route, source == target


def resolve_script_titles(api, host, titles, visited=frozenset()):
    titles = dict.fromkeys(titles)
    visited = visited | {(host, title) for title in titles}
    resolved = {}
    routes = defaultdict(lambda: defaultdict(list))
    for batch in batches(titles):
        for title, resolution, route, direct in title_resolutions(api, host, batch):
            resolved[title] = resolution
            if route and route not in visited:
                target_host, target = route
                routes[target_host][target].append((title, direct))

    for target_host, targets in routes.items():
        foreign = resolve_script_titles(api, target_host, targets, visited)
        for target, sources in targets.items():
            for title, direct in sources:
                imported = (
                    foreign[target].imported if direct else resolved[title].imported
                )
                resolved[title] = ScriptTitles(imported, foreign[target].canonical)
    return resolved


def calendar_months_ago(moment, months):
    year, month = divmod(moment.year * 12 + moment.month - 1 - months, 12)
    day = min(moment.day, calendar.monthrange(year, month + 1)[1])
    return moment.replace(year=year, month=month + 1, day=day)


def users_with_recent_edits(api, owners, cutoff):
    active = set()
    for batch in batches(owners):
        pending = dict.fromkeys(batch)
        continuation = {}
        while pending:
            response = api.query(
                RUWIKI,
                list="usercontribs",
                ucuser="|".join(pending),
                ucend=cutoff,
                ucprop="timestamp",
                uclimit="max",
                **continuation,
            )
            edits = response["query"]["usercontribs"]
            names = {edit.get("user") for edit in edits}
            if names.difference(pending):
                # The API can canonicalize a name from an unusual user-page title.
                for owner in pending:
                    result = api.query(
                        RUWIKI,
                        list="usercontribs",
                        ucuser=owner,
                        ucend=cutoff,
                        ucprop="timestamp",
                        uclimit=1,
                    )["query"]
                    if result["usercontribs"]:
                        active.add(owner)
                break
            active.update(names)
            continuation = response.get("continue")
            if not continuation:
                break
            if names:
                for owner in names:
                    pending.pop(owner)
                # Restart with just the unresolved users to skip prolific editors.
                continuation = {}
    return active


def api_active_users(api, owners, since):
    cutoff = since.strftime("%Y-%m-%dT%H:%M:%SZ")
    active = users_with_recent_edits(api, owners, cutoff)
    remaining = [owner for owner in owners if owner not in active]
    api.progress(
        f"Свежие правки есть у {len(active)} участников. Проверяю журналы для {len(remaining)}",
    )
    for index, owner in enumerate(remaining, start=1):
        result = api.query(
            RUWIKI,
            list="logevents",
            lelimit=1,
            leprop="timestamp",
            leuser=owner,
            leend=cutoff,
        )["query"]
        if result.get("logevents"):
            active.add(owner)
        if index % 100 == 0:
            api.progress(f"Журналы проверены для {index} из {len(remaining)}")
    return active


def replica_active_users(owners, since, checkpoint):
    try:
        import pymysql
    except ImportError as error:
        raise WikiApiError(
            "Для реплики требуется PyMySQL. Команда установки — python -m pip install PyMySQL"
        ) from error
    user, password = (
        environ.get("TOOL_REPLICA_USER"),
        environ.get("TOOL_REPLICA_PASSWORD"),
    )
    if not user or not password:
        raise WikiApiError(
            "Задайте TOOL_REPLICA_USER и TOOL_REPLICA_PASSWORD для подключения к реплике"
        )
    cutoff = since.strftime("%Y%m%d%H%M%S").encode("ascii")
    active = set()
    try:
        with (
            pymysql.connect(
                host=REPLICA_HOST,
                port=REPLICA_PORT,
                user=user,
                password=password,
                database="ruwiki_p",
                charset="utf8mb4",
                binary_prefix=True,
                connect_timeout=REQUEST_TIMEOUT,
                read_timeout=REQUEST_TIMEOUT,
                autocommit=True,
            ) as connection,
            connection.cursor() as cursor,
        ):
            for batch in batches(owners, 500):
                checkpoint()
                placeholders = ", ".join(["%s"] * len(batch))
                cursor.execute(
                    f"""
                    SELECT CAST(account.actor_name AS CHAR CHARACTER SET utf8mb4)
                    FROM actor AS account
                    WHERE account.actor_name IN ({placeholders})
                      AND (
                        EXISTS (SELECT 1 FROM revision_userindex
                                WHERE rev_actor = account.actor_id AND rev_timestamp >= %s)
                        OR EXISTS (SELECT 1 FROM logging_userindex
                                   WHERE log_actor = account.actor_id AND log_timestamp >= %s)
                      )
                    """,
                    [*(owner.encode("utf-8") for owner in batch), cutoff, cutoff],
                )
                active.update(owner for (owner,) in cursor)
    except pymysql.MySQLError as error:
        raise WikiApiError(f"Ошибка запроса к реплике рувики · код {error.args[0]}") from error
    return active


def collect_reports(api, started, *, backend):
    since = calendar_months_ago(started.astimezone(timezone.utc), ACTIVITY_MONTHS)
    local_pages = search_script_pages(api, RUWIKI, PERSONAL_SCRIPTS)
    api.progress(f"Личных JS-страниц рувики найдено {len(local_pages)}")
    imports = list(load_script_imports(api, RUWIKI, local_pages))
    local_owners = set(local_pages.values())
    global_pages = global_script_pages(api, local_owners)
    api.progress(f"Страниц global.js в выборке {len(global_pages)}")
    global_imports = load_script_imports(api, META, global_pages)
    imports.extend(filter_global_imports(api, global_imports, local_owners))

    titles_by_host = defaultdict(dict)
    for use in imports:
        titles_by_host[use.host][use.title] = None
    api.progress("Сверяю названия страниц и перенаправления")
    resolved_titles = {
        host: resolve_script_titles(api, host, titles)
        for host, titles in titles_by_host.items()
    }

    owners = dict.fromkeys(use.owner for use in imports)
    api.progress(
        f"Проверяю активность {len(owners)} участников за период с {since:%Y-%m-%d %H:%M:%S} UTC",
    )
    if backend == "replica":
        active = replica_active_users(owners, since, api.checkpoint)
    else:
        active = api_active_users(api, owners, since)
    uses_by_script, detail_rows = group_script_uses(imports, resolved_titles)
    return format_reports(uses_by_script, detail_rows, active)


def group_script_uses(imports, resolved_titles):
    uses_by_script = defaultdict(dict)
    detail_rows = {}
    for use in imports:
        titles = resolved_titles[use.host][use.title]
        script, imported = titles.canonical, titles.imported
        source_host = META if use.source.startswith("meta:") else RUWIKI
        imported_uses = uses_by_script[script].setdefault(imported, {})
        imported_uses.setdefault(source_host, set()).add(use.owner)
        if not use.source_is_redirect:
            detail_rows[use.source, imported] = None
    return uses_by_script, detail_rows


def summarize_scripts(uses_by_script, active):
    for title, imports in uses_by_script.items():
        local = set().union(*(by_host.get(RUWIKI, ()) for by_host in imports.values()))
        global_owners = set().union(
            *(by_host.get(META, ()) for by_host in imports.values())
        )
        owners = local | global_owners
        if len(owners) >= MIN_SCRIPT_USERS:
            yield ScriptSummary(
                title=title,
                redirects={
                    alias: by_host
                    for alias, by_host in imports.items()
                    if alias != title
                },
                active_count=len(owners & active),
                total=len(owners),
                local_count=len(local),
                global_count=len(global_owners),
            )


def script_search_pattern(title):
    # Omit interwiki and namespace prefixes so localized and encoded aliases can match.
    prefix_and_name, slash, subpage = title.partition("/")
    path = prefix_and_name.rsplit(":", 1)[-1] + slash + subpage
    parts = []
    for part in re.findall(r"[^\x20-\x7e]+|.", path):
        if part == " ":
            parts.append(r"([ _+]|%20)")
            continue
        literal = CIRRUS_REGEX_SPECIAL.sub(r"\\\1", part)
        encoded = quote(part, safe="") if part.isascii() else part
        variants = [literal]
        if encoded != part:
            variants.append(encoded)
        if part in {"/", "'", '"'}:
            variants.append(r"\\" + literal)
        parts.append("(" + "|".join(variants) + ")" if len(variants) > 1 else literal)
    return "".join(parts)


def script_search_url(host, source_pattern):
    filenames = (GLOBAL_SCRIPT,) if host == META else PERSONAL_SCRIPTS
    search = f"{personal_script_title_query(filenames)} insource:/({source_pattern})/i"
    # Keep letters and URL punctuation readable in a bracketed MediaWiki link.
    search_value = WIKITEXT_QUERY_UNSAFE.sub(
        lambda match: quote_plus(match.group()), search
    )
    parameters = urlencode(
        {
            "title": "Special:Search",
            "profile": "advanced",
            "fulltext": 1,
            "ns2": 1,
        },
        safe=":",
    )
    return f"https://{host}/w/index.php?{parameters}&search={search_value}"


def search_count_link(count, url, color=None):
    label = str(count)
    if color:
        label = f'<span style="color:{color}">{label}</span>'
    return f'<span class="plainlinks">[{url} {label}]</span>'


def script_name_cell(title, redirects):
    main_link = f"[[:{title}]]"
    if not redirects:
        return main_link

    color = "var(--color-subtle,#54595d)"
    alias_links = []
    for alias, owners_by_host in sorted(redirects.items()):
        source_pattern = script_search_pattern(alias)
        local_count = len(owners_by_host.get(RUWIKI, ()))
        counts = search_count_link(
            local_count, script_search_url(RUWIKI, source_pattern), color
        )
        if global_owners := owners_by_host.get(META):
            global_link = search_count_link(
                len(global_owners), script_search_url(META, source_pattern), color
            )
            counts += f" + {global_link}"
        alias_links.append(
            f'[[:{alias}|<span style="color:{color}">{escape(alias)}</span>]] ({counts})'
        )
    branches = "<br>&emsp;".join(alias_links)
    return (
        f'data-sort-value="{escape(title)}" | {main_link}'
        f'<div style="margin-left:1em;font-size:85%;color:{color}">'
        f'<span aria-hidden="true">↳&nbsp;</span>{branches}</div>'
    )


def format_details(detail_rows):
    sources_by_script = defaultdict(dict)
    for source, script in detail_rows:
        sources_by_script[user_namespace(script, "u")][user_namespace(source, "u")] = (
            None
        )

    details = ["<center>", '{|class="standard sortable"', "!Скрипт!!Страницы вызова"]
    for script in sorted(sources_by_script, key=str.casefold):
        sources = sorted(sources_by_script[script], key=str.casefold)
        script_cell = f"[[:{script}]]"
        if len(sources) > 1:
            script_cell = f'rowspan="{len(sources)}" | {script_cell}'
        details.extend(("|-", f"|{script_cell}||[[:{sources[0]}]]"))
        for source in sources[1:]:
            details.extend(("|-", f"|[[:{source}]]"))
    return "\n".join([*details, "|}", "</center>"])


def format_reports(uses_by_script, detail_rows, active):
    return format_summary(summarize_scripts(uses_by_script, active)), format_details(
        detail_rows
    )


def format_summary(rows):
    activity_period = (
        "последний месяц"
        if ACTIVITY_MONTHS == 1
        else f"последние {ACTIVITY_MONTHS} мес."
    )
    minimum_users = (
        "два и более участника"
        if MIN_SCRIPT_USERS == 2
        else f"как минимум {MIN_SCRIPT_USERS} участн."
    )
    summary = [
        "[[К:Википедия:Статистика и прогнозы]]{{shortcut|ВП:СИС}}",
        f"В отчёт входят скрипты, которыми пользуются {minimum_users}."
        " Учитываются незакомментированные подключения.",
        "",
        "* «Локально» — личные JS-файлы рувики, «Глобально» — <code>global.js</code> на Мете."
        f" У владельцев без личного JS-файла в рувики учитывается <code>global.js</code> при {MIN_GLOBAL_OWNER_EDITS}"
        f" и более правках в рувики, если она входит в топ-{MAX_GLOBAL_OWNER_RUWIKI_RANK} их вики по числу правок.",
        "* В «Всего» каждый участник учитывается один раз, даже при подключении в обеих вики."
        " Подключения через перенаправления засчитываются основному скрипту.",
        f"* Активным считается участник с правкой или записью в журнале рувики за {activity_period}."
        " По умолчанию таблица отсортирована по числу активных.",
        "* Под названием скрипта показаны перенаправления со счётчиками в формате «(рувики + Мета)»."
        " Второе число есть только при подключениях с Меты."
        " Эти числа и счётчики «Локально» и «Глобально» открывают поиск по JS-файлам, включая комментарии.",
        "",
        "<center>",
        "[[Special:GadgetUsage|Статистика гаджетов]] · [[/details|Разбивка по страницам]]",
        "",
        '{|class="standard sortable"',
        '!Скрипт!!Активных!!Неактивных!!data-sort-type="number" | Локально'
        '!!data-sort-type="number" | Глобально!!data-sort-type="number" | Всего',
    ]
    for row in sorted(rows, key=lambda row: -row.active_count):
        cell = script_name_cell(row.title, row.redirects)
        titles = (row.title, *sorted(row.redirects))
        source_pattern = "|".join(dict.fromkeys(map(script_search_pattern, titles)))
        site_cells = []
        for host, count in ((RUWIKI, row.local_count), (META, row.global_count)):
            link = search_count_link(count, script_search_url(host, source_pattern))
            site_cells.append(f'data-sort-value="{count}" | {link}')
        summary.extend(
            (
                "|-",
                f"|{cell}||{row.active_count}||{row.total - row.active_count}"
                f"||{'||'.join(site_cells)}||{row.total}",
            )
        )
    return "\n".join([*summary, "|}", "</center>"])
