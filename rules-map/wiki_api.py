import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path

import requests

API = "https://ru.wikipedia.org/w/api.php"
USER_AGENT = "RulesMap/0.1 (ru.wikipedia.org; contact: User:Solidest)"
SNAPSHOT = datetime.now(timezone.utc).date().isoformat()
CACHE = Path(os.getenv("RULESMAP_CACHE") or Path(__file__).resolve().parent / ".cache" / SNAPSHOT)
CACHE.mkdir(parents=True, exist_ok=True)
site = None
if os.getenv("PYWIKIBOT_DIR"):
    import pywikibot

    site = pywikibot.Site("ru", "wikipedia")

session = requests.Session()
session.headers["User-Agent"] = USER_AGENT
before_request = None


def query(**params):
    if site:
        return site.simple_request(action="query", formatversion=2, **params).submit()
    for attempt in range(7):
        if before_request:
            before_request()
        response = None
        try:
            response = session.get(
                API,
                params=dict(action="query", format="json", formatversion=2, utf8=1, maxlag=5, **params),
                timeout=55,
            )
            response.raise_for_status()
            data = response.json()
            if "error" not in data:
                return data
            if data["error"]["code"] not in ("maxlag", "ratelimited", "readonly"):
                raise ValueError(data["error"])
            print(data["error"], flush=True)
        except requests.RequestException as exc:
            if response is not None and 400 <= response.status_code < 500 and response.status_code != 429:
                raise
            print(str(exc)[:180], flush=True)
        delay = int(response.headers.get("Retry-After", 0)) if response is not None else 0
        time.sleep(max(delay, 2 ** (attempt + 1)))
    raise RuntimeError("Не удалось получить данные из API")


def all_pages():
    path = CACHE / "titles.jsonl"
    continuation = {}
    count = 0
    if path.exists():
        with path.open(encoding="utf-8") as file:
            for line in file:
                last = json.loads(line)
                count += len(last["pages"])
                continuation = last["next"]
    with path.open("a", encoding="utf-8") as file:
        while continuation is not None:
            data = query(
                list="allpages", apnamespace=4, apfilterredir="nonredirects", aplimit="max", **continuation
            )
            continuation = data.get("continue")
            pages = {p["pageid"]: p["title"].split(":", 1)[1] for p in data["query"]["allpages"]}
            print(json.dumps(dict(pages=pages, next=continuation), ensure_ascii=False), file=file, flush=True)
            count += len(pages)
            if not continuation or count % 5000 == 0:
                print(count, flush=True)


if __name__ == "__main__":
    all_pages()
