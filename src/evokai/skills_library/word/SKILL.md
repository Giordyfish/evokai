---
name: word
description: Make a Word document (.docx) from tool results, with headings, text, tables, key figures and charts. Use it when the person asks for a Word file or an editable report, letter or summary.
---
# Word documents

Use this skill when the person wants an editable document: a report, a summary, a letter, minutes.
For a fixed layout to print or send, use pdf; for data to work on, excel; for slides, powerpoint.

## Workflow

1. Get the data with the application's tools in this turn. Never invent data. A list that comes
   in pages (the result has a total, a next offset, a cursor or a next page) goes in whole: call
   the tool for every page, then pass all the pages as ONE file,
   `{"name": "rows.json", "fromTool": "<tool>", "calls": [1, 2, 3]}`, never one file per page.
2. If you do not know the shape of a result, run `scripts/inspect_input.py` with the result as a
   file: it prints every path you can reference.
3. Write the text yourself, and put every figure in it as a placeholder
   (`{{sales.json:totals.revenue|eur}}`). Run `scripts/build.py` once with `skill_run`, passing
   the tool results as files (`files: [{"name": "sales.json", "fromTool": "<tool>"}]`).
4. If the script prints an error, fix the spec as it says and run it again. Nothing is written
   when there is an error.
5. Answer in one or two sentences: what the document holds. Do not paste its content or a link:
   the person gets a download card.

## Example

```json
{"name": "word", "script": "scripts/build.py",
 "files": [{"name": "sales.json", "fromTool": "sales_report"}],
 "args": {
   "filename": "Rapporto vendite {{sales.json:period|month}}",
   "title": "Rapporto vendite",
   "subtitle": "{{sales.json:period|month}}",
   "footer": "Uso interno",
   "blocks": [
     {"type": "kpis", "items": [
       {"label": "Ricavi", "value": "sales.json:totals.revenue", "format": "eur",
        "delta": "change_pct(sales.json:totals.revenue, sales.json:totals.previous)",
        "deltaLabel": "sull'anno precedente"},
       {"label": "Unità vendute", "value": "sales.json:totals.units", "format": "int"}]},
     {"type": "heading", "text": "Sintesi", "level": 1},
     {"type": "paragraph", "text": "A {{sales.json:period|month}} i ricavi sono stati **{{sales.json:totals.revenue|eur}}**, {{change_pct(sales.json:totals.revenue, sales.json:totals.previous)|pct}} sull'anno precedente."},
     {"type": "bullets", "items": ["Prima area: {{sales.json:regions[0].region}} con {{sales.json:regions[0].revenue|eur}}"]},
     {"type": "heading", "text": "Ricavi per area", "level": 2},
     {"type": "table", "source": "sales.json:regions",
      "columns": [
        {"key": "region", "header": "Area"},
        {"key": "revenue", "header": "Ricavi", "format": "eur"},
        {"key": "share", "header": "Quota", "compute": "share_of:revenue"}],
      "sort": {"key": "revenue", "desc": true}, "total": true,
      "caption": "Fonte: gestionale vendite."},
     {"type": "chart", "chart": {"type": "line", "source": "sales.json:months",
      "category": "month", "categoryFormat": "mon", "values": ["revenue", "previous"],
      "labels": ["2026", "2025"], "format": "eur", "title": "Ricavi mensili"}}]}}
```

## Blocks

| Type | Fields |
|---|---|
| `heading` | `text`, `level` 1 to 3 |
| `paragraph` | `text` (placeholders, `**bold**`, a blank line starts a new paragraph) |
| `bullets`, `numbered` | `items`: texts |
| `table` | a table spec (`source`, `columns`, `compute`, `sort`, `limit`, `others`, `total`) and `caption` |
| `kpis` | `items`: `{label, value, format, delta?, deltaFormat?, deltaLabel?}` (1 to 8) |
| `chart` | `chart`: `{type: column|bar|line|pie, source, category, values, labels?, format?, categoryFormat?, title?}` |
| `pagebreak` | none |

Top level: `filename`, `title`, `subtitle`, `locale` (`it` default, or `en`), `accent`
(`"#RRGGBB"`), `header` (default: the title, from page 2), `footer` (left of `Pagina X di Y`).
Tables and charts: `references/data.md`. Full schema: `references/spec.md`.

## Formats

`eur` `1.234,56 €`, `eur0` `1.235 €`, `int` `1.235`, `num` `1.234,56`, `num1` `1.234,6`,
`pct` (value already in percent) `12,3%`, `pct100` (fraction) `12,3%`, `date` `13/12/2026`,
`month` `novembre 2026`, `mon` `nov 2026`, `text`. Details in `references/data.md`.

## Never

- Never type a figure from a tool into the text or args: use a placeholder or a reference. Evokai
  refuses args that contain one.
- Never invent data, and never compute totals, shares or changes yourself: use `total`,
  `compute` and the functions (`change_pct`, `sum`...).
- Never write your own files into `output/`: the script writes the document there.
