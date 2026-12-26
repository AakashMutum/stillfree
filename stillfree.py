"""Read free limits from vendor pages, today and in the past.

    python stillfree.py check               read every page once and save what it says
    python stillfree.py backfill [id ...]   read old copies from the Wayback Machine
    python stillfree.py build               write the site to _site/
"""
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).parent
TOOLS = ROOT / "data" / "tools.json"
HISTORY = ROOT / "data" / "history.json"
WAYBACK = "https://web.archive.org"
AGENT = "Mozilla/5.0 (compatible; stillfree/1.0; +https://github.com/AakashMutum/stillfree)"

WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "ten": 10}
SCALE = {"k": 1_000, "m": 1_000_000, "million": 1_000_000}


class Text(HTMLParser):
    SKIP = {"script", "style", "noscript", "svg", "template"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts, self.skipping = [], 0

    def handle_starttag(self, tag, attrs):
        self.skipping += tag in self.SKIP
        self.parts.append(" ")

    def handle_endtag(self, tag):
        if tag in self.SKIP and self.skipping:
            self.skipping -= 1
        self.parts.append(" ")

    def handle_data(self, data):
        if not self.skipping:
            self.parts.append(data)


def page_text(body):
    """The words of an HTML or Markdown page on one line, without markup."""
    if re.search(r"<(html|body|div|p)\b", body[:20000], re.I):
        parser = Text()
        parser.feed(body)
        parser.close()
        body = "".join(parser.parts)
    body = re.sub("[\u200b\u200c\u200d\ufeff]", "", body)
    body = body.replace("\u2019", "'").replace("\u2018", "'")
    return re.sub(r"[\s|*`]+", " ", body).strip()


def number(text):
    """'2,000' -> 2000, '10k' -> 10000, '1 million' -> 1000000, 'five' -> 5."""
    text = text.strip().lower().replace(",", "")
    if text in WORDS:
        return WORDS[text]
    found = re.fullmatch(r"(\d+(?:\.\d+)?)\s*(k|m|million)?", text)
    if not found:
        raise ValueError(f"not a number: {text!r}")
    value = float(found[1]) * SCALE.get(found[2], 1)
    return int(value) if value == int(value) else value


def sentence(text, start, end, limit=220):
    """The sentence around a match, cut to a readable length."""
    left = max(text.rfind(mark, 0, start) for mark in (". ", "? ", "! ")) + 2
    if left < 2 or start - left > 90:
        left = max(0, start - 60)
        left = text.find(" ", left, start) + 1 or start
    right = re.search(r"[.?!](?= |$)", text[end:])
    right = end + right.end() if right and right.end() < 100 else end
    return text[left:right][:limit].strip()


def read(text, rules):
    """Apply a limit's rules in order. Returns what the page says, or None."""
    for rule in rules:
        found = re.search(rule["find"], text, re.I)
        if not found:
            continue
        seen = {"quote": sentence(text, *found.span())}
        if "n" in found.groupdict():
            n = number(found["n"])
            seen["n"] = n
            seen["value"] = rule["say"].replace("{n}", f"{n:,}")
        else:
            seen["value"] = rule["say"]
        return seen
    return None


def fold(sightings):
    """Turn dated sightings into steps: one per value, first and last day seen."""
    steps = []
    for seen in sorted(sightings, key=lambda s: s["date"]):
        if steps and steps[-1]["value"] == seen["value"]:
            steps[-1]["last"] = seen["date"]
            steps[-1]["last_url"] = seen["url"]
            continue
        step = {"value": seen["value"], "first": seen["date"], "first_url": seen["url"],
                "last": seen["date"], "last_url": seen["url"], "quote": seen["quote"]}
        if "n" in seen:
            step["n"] = seen["n"]
        steps.append(step)
    return steps


def unfold(steps):
    """The sightings a list of steps was built from (its two ends)."""
    for step in steps:
        base = {k: step[k] for k in ("value", "quote", "n") if k in step}
        yield {**base, "date": step["first"], "url": step["first_url"]}
        yield {**base, "date": step["last"], "url": step["last_url"]}


def update(entry, seen):
    """Add today's reading. A new value must be read on two days before it counts,
    so one odd page can't write a false change."""
    steps = entry.get("steps", [])
    waiting = entry.pop("waiting", None)
    if steps and seen["date"] < steps[-1]["last"]:
        return
    if not steps or steps[-1]["value"] == seen["value"]:
        entry["steps"] = fold([*unfold(steps), seen])
    elif waiting and waiting["value"] == seen["value"] and waiting["date"] < seen["date"]:
        entry["steps"] = fold([*unfold(steps), waiting, seen])
    elif waiting and waiting["value"] == seen["value"]:
        entry["waiting"] = waiting
    else:
        entry["waiting"] = seen


def fetch(url, tries=1):
    request = urllib.request.Request(url, headers={"User-Agent": AGENT, "Accept-Language": "en"})
    for attempt in range(tries):
        try:
            with urllib.request.urlopen(request, timeout=60) as reply:
                return reply.read(8_000_000).decode("utf-8", "replace")
        except urllib.error.HTTPError as error:
            if error.code not in (429, 500, 502, 503, 504) or attempt == tries - 1:
                raise
        except OSError:
            if attempt == tries - 1:
                raise
        time.sleep(15 * (attempt + 1))


def copies(url, since="2023"):
    """One archived copy of a page per month, oldest first: (date, address)."""
    query = urllib.parse.urlencode({
        "url": url, "output": "json", "fl": "timestamp,original", "from": since,
        "filter": "statuscode:200", "collapse": "timestamp:6"})
    rows = json.loads(fetch(f"{WAYBACK}/cdx/search/cdx?{query}", tries=4) or "[]")[1:]
    return [(f"{t[:4]}-{t[4:6]}-{t[6:8]}", f"{WAYBACK}/web/{t}/{original}") for t, original in rows]


def raw(copy):
    """The archived page as the vendor served it, without the archive's toolbar."""
    return re.sub(r"(/web/\d{14})/", r"\1id_/", copy, count=1)


def load(path, default=None):
    return json.loads(path.read_text("utf-8")) if path.exists() else default


def save(history):
    HISTORY.write_text(json.dumps(history, indent=1, ensure_ascii=False, sort_keys=True) + "\n", "utf-8")


def limits(tools):
    for tool in tools:
        for limit in tool["limits"]:
            yield tool, limit


def live(url, today):
    try:
        return [(today, url, page_text(fetch(url, tries=2)))]
    except (OSError, ValueError) as error:
        print(f"  {url}: {error}")
        return []


def check():
    today = datetime.now(timezone.utc).date().isoformat()
    history, tools, missed = load(HISTORY, {}), load(TOOLS), []
    urls = sorted({limit["url"] for _, limit in limits(tools)})
    with ThreadPoolExecutor(8) as pool:
        pages = dict(zip(urls, pool.map(lambda url: live(url, today), urls)))
    for tool, limit in limits(tools):
        url = limit["url"]
        seen = next((dict(hit, date=d, url=u) for d, u, text in pages[url]
                     if (hit := read(text, limit["rules"]))), None)
        if not seen and not any(u != url for _, u, _ in pages[url]):
            # Blocked, or the page is drawn by scripts: use the newest archived copy.
            try:
                for date, copy in copies(url, since=str(int(today[:4]) - 1))[-1:]:
                    text = page_text(fetch(raw(copy), tries=3))
                    pages[url].append((date, copy, text))
                    if hit := read(text, limit["rules"]):
                        seen = dict(hit, date=date, url=copy)
            except (OSError, ValueError) as error:
                print(f"  archive of {url}: {error}")
        if seen:
            update(history.setdefault(limit["id"], {}), seen)
            print(f"{limit['id']}: {seen['value']} ({seen['date']})")
        else:
            missed.append(limit["id"])
            print(f"{limit['id']}: NOT FOUND")
    save(history)
    print(f"{len(missed)} not found: {', '.join(missed) or 'none'}")


def backfill(only):
    history, pages = load(HISTORY, {}), {}
    for tool, limit in limits(load(TOOLS)):
        if only and limit["id"] not in only and tool["id"] not in only:
            continue
        sightings = []
        for url in [limit["url"], *limit.get("old_urls", [])]:
            if url not in pages:
                pages[url] = []
                try:
                    for date, copy in copies(url):
                        try:
                            pages[url].append((date, copy, page_text(fetch(raw(copy), tries=3))))
                        except (OSError, ValueError) as error:
                            print(f"  {copy}: {error}")
                        time.sleep(1.5)
                except (OSError, ValueError) as error:
                    print(f"  {url}: {error}")
            for date, copy, text in pages[url]:
                if hit := read(text, limit["rules"]):
                    sightings.append(dict(hit, date=date, url=copy))
                else:
                    print(f"  {limit['id']} {date}: no match")
        entry = history.setdefault(limit["id"], {})
        entry["steps"] = fold([*unfold(entry.get("steps", [])), *sightings])
        print(f"{limit['id']}: " + " -> ".join(f"{s['value']} [{s['first']}..{s['last']}]" for s in entry["steps"]))
        save(history)


def main(args):
    if args == ["check"]:
        check()
    elif args[:1] == ["backfill"]:
        backfill(args[1:])
    elif args == ["build"]:
        import site_builder
        site_builder.build(load(TOOLS), load(HISTORY, {}), ROOT / "_site")
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
