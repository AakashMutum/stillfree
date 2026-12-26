# stillfree

What free AI tools give you today, and what they used to give.

**Site: https://aakashmutum.github.io/stillfree/**

ChatGPT, Claude, Gemini, Copilot, Suno and others keep changing how much you get for free. This reads the limit from each tool's own page every day. When a limit changes, the old one stays on the site with the date, the exact words and a link to the page that said it.

Past limits come from old copies of the same pages in the Wayback Machine.

## How a limit is read

Each limit in [`data/tools.json`](data/tools.json) has the official page and one or more patterns for the sentence that states it:

```json
{"id": "suno-credits", "what": "Credits", "url": "https://help.suno.com/en/articles/2418177",
 "rules": [{"find": "(?P<n>\\d+) credits are replenished once daily", "say": "{n} a day"}]}
```

- A new value has to be read on two different days before it counts as a change.
- If a page can't be opened, the newest archived copy is used, with that copy's date.
- If the sentence is gone, nothing is guessed. The limit keeps the last day it was confirmed.
- Where a company gives no number, the site says so.

Every reading is in [`history.json`](https://aakashmutum.github.io/stillfree/history.json), which the daily run updates on the site.

## Run it

Python 3.10 or newer, nothing to install.

```
python stillfree.py check
python stillfree.py archive 1/1
python stillfree.py backfill
python stillfree.py build
python -m unittest discover tests
```

`archive` saves the text of old copies to `archive/`, which takes a few hours. `backfill` reads that folder without the network, so patterns can be changed and tried again. The archive workflow runs the first step on GitHub in four parts.

To add a tool, add it to `data/tools.json` and run both.

## License

MIT
