---
name: powerpoint
description: Make a PowerPoint deck (.pptx) from tool results, with key figures, bullet points, tables and native charts. Use it when the person asks for slides or a presentation.
---
# PowerPoint decks

Use this skill when the person wants slides to present or share. For a report to read use word or
pdf; for data to work on, excel.

## Workflow

1. Get the data with the application's tools in this turn. Never invent data. A list that comes
   in pages (the result has a total, a next offset, a cursor or a next page) goes in whole: call
   the tool for every page, then pass all the pages as ONE file,
   `{"name": "rows.json", "fromTool": "<tool>", "calls": [1, 2, 3]}`, never one file per page.
2. If you do not know the shape of a result, run `scripts/inspect_input.py` with the result as a
   file: it prints every path you can reference.
3. Plan few slides with one message each. When the person asks for a number of slides, that is
   the whole deck, the title slide included: pass it as `slideCount` and the script refuses a deck
   of another length. Write the text yourself and put every figure in it as a
   placeholder (`{{sales.json:totals.revenue|eur}}`). Run `scripts/build.py` once with
   `skill_run`, passing the tool results as files
   (`files: [{"name": "sales.json", "fromTool": "<tool>"}]`).
4. If the script prints an error, fix the spec as it says and run it again. Nothing is written
   when there is an error.
5. Answer in one or two sentences: what the deck holds. Do not paste its content or a link: the
   person gets a download card.

## Example

```json
{"name": "powerpoint", "script": "scripts/build.py",
 "files": [{"name": "sales.json", "fromTool": "sales_report"}],
 "args": {
   "filename": "Vendite {{sales.json:period|month}}",
   "title": "Vendite di {{sales.json:period|month}}",
   "subtitle": "Dati al {{sales.json:generated|date}}",
   "slideCount": 5,
   "slides": [
     {"type": "title"},
     {"type": "kpis", "title": "In sintesi", "items": [
       {"label": "Ricavi", "value": "sales.json:totals.revenue", "format": "eur",
        "delta": "change_pct(sales.json:totals.revenue, sales.json:totals.previous)",
        "deltaLabel": "sull'anno precedente"},
       {"label": "Unità vendute", "value": "sales.json:totals.units", "format": "int"}]},
     {"type": "bullets", "title": "Punti chiave", "items": [
       "Ricavi a **{{sales.json:totals.revenue|eur}}**",
       "Prima area: {{sales.json:regions[0].region}}"],
      "notes": "Commentare il calo del Centro."},
     {"type": "chart", "title": "Ricavi mensili", "chart": {"type": "line",
      "source": "sales.json:months", "category": "month", "categoryFormat": "mon",
      "values": ["revenue", "previous"], "labels": ["2026", "2025"], "format": "eur"}},
     {"type": "table", "title": "Ricavi per area", "source": "sales.json:regions",
      "columns": [
        {"key": "region", "header": "Area"},
        {"key": "revenue", "header": "Ricavi", "format": "eur"},
        {"key": "share", "header": "Quota", "compute": "share_of:revenue"}],
      "sort": {"key": "revenue", "desc": true}, "total": true}]}}
```

## Slides

| Type | Fields |
|---|---|
| `title` | `title?`, `subtitle?` (default: the deck's) |
| `section` | `title` (a divider on the accent colour) |
| `bullets` | `title`, `items` (at most 10 short points), `numbered?` |
| `text` | `title`, `text` (a blank line starts a new paragraph) |
| `kpis` | `title`, `items`: `{label, value, format, delta?, deltaFormat?, deltaLabel?}` (2 to 4 reads best) |
| `table` | `title` and a table spec (`source`, `columns`, `compute`, `sort`, `limit`, `others`, `total`) |
| `chart` | `title`, `chart`: `{type: column|bar|line|pie, source, category, values, labels?, format?, categoryFormat?}` |

Every slide takes `notes` (speaker notes). A table over 12 rows continues on more slides, titled
`(1/2)`, `(2/2)`; prefer `limit` with `others: true` for long lists. Top level: `filename`,
`title`, `subtitle`, `slideCount` (the slides asked for, title slide included), `locale` (`it` default, or `en`), `accent` (`"#RRGGBB"`). Tables and charts:
`references/data.md`. Full schema: `references/spec.md`.

## Formats

`eur` `1.234,56 €`, `eur0` `1.235 €`, `int` `1.235`, `num` `1.234,56`, `num1` `1.234,6`,
`pct` (value already in percent) `12,3%`, `pct100` (fraction) `12,3%`, `date` `13/12/2026`,
`month` `novembre 2026`, `mon` `nov 2026`, `text`. On slides prefer `eur0` for large amounts.

## Never

- Never type a figure from a tool into the text or args: use a placeholder or a reference. Evokai
  refuses args that contain one.
- Never invent data, and never compute totals, shares or changes yourself: use `total`,
  `compute` and the functions (`change_pct`, `sum`...).
- Never write your own files into `output/`: the script writes the deck there.
