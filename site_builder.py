"""Turn data/tools.json and data/history.json into one static page."""
import json
import shutil
from datetime import date
from html import escape
from pathlib import Path

ASSETS = Path(__file__).parent / "assets"
STALE_DAYS = 14


def day(iso):
    d = date.fromisoformat(iso)
    return f"{d.day} {d:%b %Y}"


def month(iso):
    return f"{date.fromisoformat(iso):%b %Y}"


def direction(old, new):
    """Up or down only when both are counts of the same thing."""
    if "n" not in old or "n" not in new:
        return "changed"
    if old["value"].replace(f"{old['n']:,}", "#", 1) != new["value"].replace(f"{new['n']:,}", "#", 1):
        return "changed"
    return "more" if new["n"] > old["n"] else "less"


def when(old, new):
    """A change happened somewhere between two readings, so say both days."""
    if old["last"] == new["first"]:
        return day(new["first"])
    return f"between {day(old['last'])} and {day(new['first'])}"


def chart(steps, end):
    """A step line of the number over time, from zero."""
    if len(steps) < 2 or any(direction(steps[0], s) == "changed" for s in steps[1:]):
        return ""
    start = date.fromisoformat(steps[0]["first"]).toordinal()
    span = max(1, end.toordinal() - start)
    top = max(s["n"] for s in steps) or 1
    points = []
    for i, s in enumerate(steps):
        x = (date.fromisoformat(s["first"]).toordinal() - start) / span * 200
        stop = steps[i + 1]["first"] if i + 1 < len(steps) else s["last"]
        x2 = (date.fromisoformat(stop).toordinal() - start) / span * 200
        y = 38 - s["n"] / top * 34
        points += [f"{x:.1f},{y:.1f}", f"{x2:.1f},{y:.1f}"]
    label = ", then ".join(f"{s['value']} from {month(s['first'])}" for s in steps)
    return (f'<svg viewBox="0 0 200 40" preserveAspectRatio="none" role="img" aria-label="{escape(label)}">'
            f'<title>{escape(label)}</title><path class="base" d="M0 38H200"/>'
            f'<polyline points="{" ".join(points)}"/></svg>')


def proof(url, text):
    return f'<a href="{escape(url)}" rel="noopener">{escape(text)}</a>'


def row(tool, limit, steps, today):
    now = steps[-1]
    age = (today - date.fromisoformat(now["last"])).days
    checked = (f'<span class="old">Last confirmed {day(now["last"])}</span>' if age > STALE_DAYS
               else f'Confirmed {day(now["last"])}')
    if len(steps) > 1:
        history = chart(steps, today) or f"Changed {month(now['first'])}"
        note = f"Was: {escape(steps[-2]['value'])}"
    else:
        history = f"Same since {month(now['first'])}" if now["first"] != now["last"] else "First reading"
        note = ""
    items = "".join(
        f'<li><b>{escape(s["value"])}</b><q>{escape(s["quote"])}</q><span>Seen from '
        f'{proof(s["first_url"], day(s["first"]))} to {proof(s["last_url"], day(s["last"]))}</span></li>'
        for s in reversed(steps))
    return (f'<details id="{escape(limit["id"])}"><summary>'
            f'<span class="tool"><b>{escape(tool["name"])}</b>{escape(limit["what"])}</span>'
            f'<span class="now">{escape(now["value"])}</span>'
            f'<span class="past">{history}<small>{note}</small></span>'
            f'<span class="seen">{checked}</span></summary>'
            f'<ol>{items}</ol><p>{proof(limit["url"], "Official page")}</p></details>')


def build(tools, history, out):
    known = [(t, l, history[l["id"]]["steps"]) for t in tools for l in t["limits"]
             if history.get(l["id"], {}).get("steps")]
    if not known:
        raise SystemExit("no readings yet: run check first")
    today = max(date.fromisoformat(s[-1]["last"]) for _, _, s in known)
    first = min(s[0]["first"] for _, _, s in known)

    changes = sorted(((new["first"], t, l, old, new) for t, l, s in known for old, new in zip(s, s[1:])),
                     key=lambda c: c[0], reverse=True)
    words = {"more": "More", "less": "Less", "changed": "Changed"}
    latest = "".join(
        f'<li><a href="#{escape(l["id"])}"><span class="tag {direction(old, new)}">{words[direction(old, new)]}</span>'
        f'<b>{escape(t["name"])}</b> {escape(l["what"]).lower() if l["what"][:2] != "API" else escape(l["what"])}'
        f'<span class="swap"><s>{escape(old["value"])}</s> <strong>{escape(new["value"])}</strong></span>'
        f'<small>{when(old, new)}</small></a></li>' for _, t, l, old, new in changes[:6])

    kinds = list(dict.fromkeys(t["kind"] for t, _, _ in known))
    slug = {k: k.lower().replace(" ", "-") for k in kinds}
    nav = "".join(f'<a href="#{slug[k]}">{escape(k)}</a>' for k in kinds)
    sections = "".join(
        f'<section id="{slug[k]}"><h2>{escape(k)}</h2>'
        + "".join(row(t, l, s, today) for t, l, s in known if t["kind"] == k) + "</section>" for k in kinds)

    page = (ASSETS / "page.html").read_text("utf-8")
    for key, value in {
        "NAV": nav, "LATEST": latest, "SECTIONS": sections, "CHECKED": day(today.isoformat()),
        "SINCE": month(first), "LIMITS": str(len(known)), "CHANGES": str(len(changes)),
        "TOOLS": str(len({t["id"] for t, _, _ in known})),
    }.items():
        page = page.replace("{{" + key + "}}", value)
    shutil.rmtree(out, ignore_errors=True)
    out.mkdir(parents=True)
    (out / "index.html").write_text(page, "utf-8")
    shutil.copy(ASSETS / "style.css", out)
    # The daily run picks this copy up again the next day.
    (out / "history.json").write_text(json.dumps(history, indent=1, ensure_ascii=False, sort_keys=True), "utf-8")
    print(f"built {out / 'index.html'}: {len(known)} limits, {len(changes)} changes")
