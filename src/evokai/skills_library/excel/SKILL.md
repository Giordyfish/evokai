---
name: excel
description: Make an Excel workbook (.xlsx) from tool results, with formatted tables, totals as formulas and native charts. Use it when the person asks for a spreadsheet, an Excel file or data to work on.
---
# Excel workbooks

Use this skill when the person wants a spreadsheet: data to filter, sort or reuse, an export, a
table with totals. For a report to read, use the word or pdf skill; for slides, powerpoint.

## Workflow

1. Get the data with the application's tools in this turn. Never invent data. A list that comes
   in pages (the result has a total, a next offset, a cursor or a next page) goes in whole: call
   the tool for every page, then pass all the pages as ONE file,
   `{"name": "rows.json", "fromTool": "<tool>", "calls": [1, 2, 3]}`, never one file per page.
2. If you do not know the shape of a result, run `scripts/inspect_input.py` with the result as a
   file: it prints every path you can reference.
3. Run `scripts/build.py` once with `skill_run`, passing the tool results as files
   (`files: [{"name": "sales.json", "fromTool": "<tool>"}]`) and an args spec that only
   REFERENCES figures (`sales.json:regions`, `{{sales.json:totals.revenue|eur}}`).
4. If the script prints an error, fix the spec as it says and run it again. Nothing is written
   when there is an error.
5. Answer in one or two sentences: what the file holds. Do not paste its content or a link: the
   person gets a download card.

## Example

```json
{"name": "excel", "script": "scripts/build.py",
 "files": [{"name": "sales.json", "fromTool": "sales_report"}],
 "args": {
   "filename": "Vendite {{sales.json:period|month}}",
   "title": "Vendite di {{sales.json:period|month}}",
   "subtitle": "Ricavi totali {{sales.json:totals.revenue|eur}}",
   "sheets": [
     {"name": "Aree", "source": "sales.json:regions",
      "columns": [
        {"key": "region", "header": "Area"},
        {"key": "revenue", "header": "Ricavi", "format": "eur"},
        {"key": "previous", "header": "Anno precedente", "format": "eur"},
        {"key": "change", "header": "Variazione", "compute": "change_pct:revenue,previous"},
        {"key": "share", "header": "Quota", "compute": "share_of:revenue"},
        {"key": "units", "header": "Unità", "format": "int"}],
      "sort": {"key": "revenue", "desc": true}, "total": true,
      "chart": {"type": "column", "category": "region", "values": ["revenue"], "title": "Ricavi per area"}},
     {"name": "Mesi", "source": "sales.json:months",
      "columns": [
        {"key": "month", "header": "Mese", "format": "month"},
        {"key": "revenue", "header": "Ricavi", "format": "eur"}],
      "total": true,
      "chart": {"type": "line", "category": "month", "values": ["revenue"]}}],
   "notes": ["Fonte: gestionale vendite, dati al {{sales.json:generated|date}}."]}}
```

## Args

- `filename` (placeholders allowed; `.xlsx` is added), `title`, `subtitle` (on the first sheet),
  `locale` (`it` default, or `en`), `accent` (`"#RRGGBB"`), `notes` (texts under the first table).
- `sheets`: 1 to 20, each a table spec plus `name` (at most 31 characters, cleaned), `title`,
  `subtitle`, `notes` and `chart`. The table spec (`source`, `columns`, `compute`, `sort`, `limit`,
  `others`, `total`) is in `references/data.md`.
- `chart`: `{type: column|bar|line|pie, category: <column key>, values: [<column keys>], title?}`;
  the keys are columns of the same sheet. The chart is placed to the right of the table.

What the workbook does for you: real numbers in every cell with Excel number formats (Italian Excel
shows `1.234,56 €`), percentages stored as fractions with a `%` format, dates as real dates,
totals as `=SUM()` formulas, shares and changes as formulas when their columns are in the sheet,
frozen header, filters, column widths, print setup on A4. Full schema: `references/spec.md`.

## Formats

`eur` `1.234,56 €`, `eur0` `1.235 €`, `int` `1.235`, `num` `1.234,56`, `num1` `1.234,6`,
`pct` (value already in percent) `12,3%`, `pct100` (fraction) `12,3%`, `date` `13/12/2026`,
`month` `novembre 2026`, `mon` `nov 2026`, `text`. Details in `references/data.md`.

## Never

- Never type a figure from a tool into args: reference it. Evokai refuses args that contain one.
- Never invent rows or values, and never compute totals, shares or changes yourself: use `total`
  and `compute`.
- Never write your own files into `output/`: the script writes the workbook there.
