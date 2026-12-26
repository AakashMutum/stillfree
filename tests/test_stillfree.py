import contextlib
import gzip
import io
import json
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent.parent))
import site_builder
import stillfree as sf


def seen(value, day, n=None):
    out = {"value": value, "date": day, "url": f"u/{day}", "quote": value}
    return out if n is None else {**out, "n": n}


class Reading(unittest.TestCase):
    def test_page_text_drops_scripts_and_markup(self):
        html = "<html><script>99 credits</script><p>Free users get&nbsp;<b>150</b> daily tokens.</p></html>"
        self.assertEqual(sf.page_text(html), "Free users get 150 daily tokens.")
        self.assertEqual(sf.page_text("| Free account | `5` minutes |"), "Free account 5 minutes")

    def test_gzipped_pages_are_unpacked_and_junk_is_refused(self):
        page = "Free users\u2019 limit: 50 credits a day".encode()
        self.assertEqual(sf.decode(gzip.compress(page)), page.decode())
        self.assertEqual(sf.decode(page), page.decode())
        self.assertRaises(ValueError, sf.decode, bytes(range(128, 256)) * 9)

    def test_numbers(self):
        for text, want in [("2,000", 2000), ("10k", 10000), ("1 million", 1000000), ("32 thousand", 32000), ("five", 5), ("3.5", 3.5)]:
            self.assertEqual(sf.number(text), want)
        self.assertRaises(ValueError, sf.number, "many")

    def test_first_matching_rule_wins_and_keeps_the_sentence(self):
        rules = [{"find": "unlimited texts", "say": "Unlimited"}, {"find": r"(?P<n>[\d,]+) texts", "say": "{n} a day"}]
        got = sf.read("Hello there. Free plans get 1,000 texts daily. Bye.", rules)
        self.assertEqual(got, {"n": 1000, "value": "1,000 a day", "quote": "Free plans get 1,000 texts daily."})
        self.assertIsNone(sf.read("nothing here", rules))

    def test_dollars_keep_two_decimals(self):
        rules = [{"find": r"Free \$(?P<n>[\d.]+)", "say": "${n} a month"}]
        self.assertEqual(sf.read("Free $0.10", rules)["value"], "$0.10 a month")
        self.assertEqual(sf.read("Free $5", rules)["value"], "$5 a month")

    def test_perplexity_reads_the_free_column(self):
        limit = {l["id"]: l["rules"] for _, l in sf.limits(sf.load(sf.TOOLS))}
        old = "Unlimited basic searches 3 Pro searches per day 3 Research uses per day"
        new = "Very limited amount of Pro Searches. Feature Free Pro Pro Searches 3/day Weekly limits Research Queries 1/month"
        self.assertEqual(sf.read(old, limit["perplexity-pro"])["value"], "3 a day")
        self.assertEqual(sf.read(old, limit["perplexity-research"])["value"], "3 a day")
        self.assertEqual(sf.read(new, limit["perplexity-pro"])["value"], "3 a day")
        self.assertEqual(sf.read(new, limit["perplexity-research"])["value"], "1 a month")

    def test_lovable_daily_is_not_the_monthly_cap(self):
        rules = next(l["rules"] for _, l in sf.limits(sf.load(sf.TOOLS)) if l["id"] == "lovable-daily")
        self.assertEqual(sf.read("used 30 daily build credits in the calendar month. Free 5 per day, up to 30 per month",
                                 rules)["n"], 5)
        self.assertIsNone(sf.read("used 30 daily build credits in the calendar month", rules))

    def test_every_rule_is_valid(self):
        ids = set()
        for tool, limit in sf.limits(sf.load(sf.TOOLS)):
            self.assertNotIn(limit["id"], ids)
            ids.add(limit["id"])
            for rule in limit["rules"]:
                groups = sf.re.compile(rule["find"]).groupindex
                self.assertEqual("n" in groups, "{n}" in rule["say"], limit["id"])


class History(unittest.TestCase):
    def test_fold_merges_and_unfold_round_trips(self):
        steps = sf.fold([seen("b", "2025-03-01"), seen("a", "2025-01-01"), seen("a", "2025-02-01")])
        self.assertEqual([(s["value"], s["first"], s["last"]) for s in steps],
                         [("a", "2025-01-01", "2025-02-01"), ("b", "2025-03-01", "2025-03-01")])
        self.assertEqual(sf.fold(sf.unfold(steps)), steps)

    def test_new_value_needs_two_days(self):
        entry = {"steps": sf.fold([seen("a", "2025-01-01")])}
        sf.update(entry, seen("b", "2025-01-02"))
        self.assertEqual(len(entry["steps"]), 1)
        sf.update(entry, seen("b", "2025-01-02"))
        self.assertEqual(len(entry["steps"]), 1)
        sf.update(entry, seen("b", "2025-01-03"))
        self.assertEqual(entry["steps"][-1]["first"], "2025-01-02")
        self.assertNotIn("waiting", entry)

    def test_one_odd_page_is_forgotten(self):
        entry = {"steps": sf.fold([seen("a", "2025-01-01")])}
        sf.update(entry, seen("b", "2025-01-02"))
        sf.update(entry, seen("a", "2025-01-03"))
        self.assertEqual([s["value"] for s in entry["steps"]], ["a"])
        self.assertNotIn("waiting", entry)

    def test_older_archived_copy_changes_nothing(self):
        entry = {"steps": sf.fold([seen("a", "2025-01-05")])}
        before = json.dumps(entry)
        sf.update(entry, seen("b", "2025-01-02"))
        self.assertEqual(json.dumps(entry), before)

    def test_backfill_reads_saved_copies(self):
        limit = {"id": "t", "url": "https://x.com/a", "old_urls": ["https://x.com/a*"],
                 "rules": [{"find": r"(?P<n>\d+) credits a day", "say": "{n} a day"}]}
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            (tmp / "tools.json").write_text(json.dumps([{"id": "t", "limits": [limit]}]), "utf-8")
            with mock.patch.multiple(sf, TOOLS=tmp / "tools.json", HISTORY=tmp / "history.json",
                                     ARCHIVE=tmp / "archive"):
                sf.folder("https://x.com/a*").mkdir(parents=True)
                for day, n in [("2025-01-01", 50), ("2025-02-01", 20)]:
                    (sf.folder("https://x.com/a*") / f"{day}.txt").write_text(
                        f"https://old/{day}\nFree plans get {n} credits a day.\n", "utf-8")
                with contextlib.redirect_stdout(io.StringIO()):
                    sf.backfill()
                steps = sf.load(sf.HISTORY)["t"]["steps"]
        self.assertEqual([(s["value"], s["first"], s["first_url"]) for s in steps],
                         [("50 a day", "2025-01-01", "https://old/2025-01-01"),
                          ("20 a day", "2025-02-01", "https://old/2025-02-01")])


class Page(unittest.TestCase):
    def test_direction_only_compares_like_with_like(self):
        a, b = seen("50 a day", "2025-01-01", 50), seen("100 a day", "2025-02-01", 100)
        self.assertEqual(site_builder.direction(a, b), "more")
        self.assertEqual(site_builder.direction(b, a), "less")
        self.assertEqual(site_builder.direction(a, seen("60 a month", "2025-02-01", 60)), "changed")

    def test_vendor_words_are_escaped(self):
        steps = sf.fold([seen("<img src=x>", "2025-01-01")])
        html = site_builder.row({"name": "T"}, {"id": "t", "what": "w", "url": "https://x"}, steps, date(2025, 1, 2))
        self.assertNotIn("<img", html)


if __name__ == "__main__":
    unittest.main()
