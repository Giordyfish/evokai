# Data, references, formats and tables

This file is the same in the excel, word, powerpoint and pdf skills.

## Input files

Pass every tool result the document needs with `files: [{"name": "sales.json", "fromTool": "<tool>"}]`
(add `"call": 2` for the second call of the same tool). The script finds it under `input/sales.json`.

A list that comes in pages (the result has a total, a next offset, a cursor or a next page) goes
into the document whole: call the tool for every page first, then pass all the pages as one file
with `"calls"`: `{"name": "contracts.json", "fromTool": "<tool>", "calls": [1, 2, 3, 4]}`. Their
lists are joined in order under the same key (rows a page repeats from the one before kept once), so
`contracts.json:rows` holds every row. Only an application tool's own results can be passed this
way; the output of code you ran is never a source. A list read from one page of a longer one
(its result still has a next offset, a cursor or a next page) stops the script with an error that
says so: nothing is written from part of a list.

- `.json` (or no extension) is parsed as JSON; a text that is not JSON is kept as text.
- `.csv` / `.tsv` becomes a list of rows (one object per line, keys from the header). The delimiter
  (`,` `;` or tab) is detected; plain numbers (`1234.5`, `-12`) become numbers, and so do decimal
  commas (`1234,5`) when the delimiter is not a comma. Codes with leading zeros stay text.

Run `scripts/inspect_input.py` to see every path of a file.

## References

A reference is `<file>:<path>`. The path is a chain of steps:

| Step | Example | Meaning |
|---|---|---|
| `key` | `sales.json:totals.revenue` | a key of an object |
| `["key"]` | `sales.json:["Revenue 2026"]` | a key with spaces, dots or symbols |
| `[n]` | `sales.json:regions[0].name` | an item of a list (`[-1]` is the last) |
| `[key=value]` | `sales.json:regions[region=North].revenue` | the first item whose key equals the value (compared as text, then ignoring case) |
| key on a list | `sales.json:regions.revenue` | that key of every item: a list of values |

`sales.json` alone is the whole file. An error names the step that failed and lists the keys or the
values that exist.

## Placeholders

In any text (titles, headings, paragraphs, bullets, captions, headers, labels, the file name),
`{{<expression>|<format>}}` is replaced by the formatted value:

- `{{sales.json:totals.revenue|eur}}` gives `4.567.890,12 €`
- `{{sales.json:period|month}}` gives `novembre 2026`
- `{{sales.json:regions.region|text}}` gives `North, Centre, South` (a list is joined with commas)

Without `|format` the format is automatic (integers as `int`, decimals as `num`, years and ids as
plain text): give a format for every figure. A placeholder that does not resolve stops the script
with its name in the message; nothing is written. `**bold**` works in paragraphs, bullets and
slide text.

## Functions

An expression may compute from references (in placeholders, key figures and deltas):

| Function | Result |
|---|---|
| `sum(f:list.key)`, `avg(...)`, `min(...)`, `max(...)` | of the numbers of a list (nulls skipped) |
| `sum(f:a, f:b, f:c)` and the others | of several values or lists, in one call |
| `count(f:list)` | items of a list |
| `change_pct(f:a, f:b)` | `(a - b) / abs(b) * 100`, null when b is 0 or null |
| `diff(f:a, f:b)` | `a - b` |
| `share(f:a, f:b)` | `a / b * 100` |

Example: `{{change_pct(sales.json:totals.revenue, sales.json:totals.previous)|pct}}` gives `11,3%`.

## Formats

| Format | Value | it (default) | en |
|---|---|---|---|
| `eur` | number | `1.234,56 €` | `€1,234.56` |
| `eur0` | number | `1.235 €` | `€1,235` |
| `int` | number | `1.235` | `1,235` |
| `num` | number | `1.234,56` | `1,234.56` |
| `num1` | number | `1.234,6` | `1,234.6` |
| `pct` | number already in percent (12.3) | `12,3%` | `12.3%` |
| `pct100` | fraction (0.123) | `12,3%` | `12.3%` |
| `date` | ISO date or date-time | `13/12/2026` | `2026-12-13` |
| `month` | `2026-11`, an ISO date, or 1 to 12 | `novembre 2026` | `November 2026` |
| `mon` | same | `nov 2026` | `Nov 2026` |
| `text` | anything | as it is | as it is |

Negative numbers get a minus sign; a null value prints `n.d.` (it) or `n/a` (en). Choose the
language with `"locale": "it"` (default) or `"en"`. A change keeps its sign, so do not name its
direction before it: write «una variazione di {{x.json:changePoints|num1}} punti», not «in calo di
{{x.json:changePoints|num1}} punti» (that prints «in calo di -61,5»).

## Tables

```json
{"source": "sales.json:regions",
 "columns": [
   {"key": "region", "header": "Area"},
   {"key": "revenue", "header": "Ricavi", "format": "eur"},
   {"key": "share", "header": "Quota", "format": "pct", "compute": "share_of:revenue"},
   {"key": "change", "header": "Var.", "format": "pct", "compute": "change_pct:revenue,previous"}],
 "sort": {"key": "revenue", "desc": true},
 "limit": 10, "others": true,
 "total": true, "totalLabel": "Totale"}
```

- `source`: a reference to a list of objects. A list of plain values gives rows `{"value": v}`; an
  object of objects gives one row per key, the key under `_key`; an object of plain values gives
  rows `{"_key": k, "value": v}` (columns `_key` and `value`; `key`, `name` or `category` also
  read `_key`, and `count` or `total` read `value`).
- `columns`: `key` (a key of the rows, or a dotted path inside a row like `customer.name`),
  `header` (placeholders allowed; default from the key), `format`, `width` (optional, in cm),
  `compute` (optional). Without `columns`, the first 8 keys are shown.
- `compute`, computed by the script from the rows (never type these values):
  - `share_of:<key>`: the row's value / the column's total over all source rows * 100 (format `pct`);
  - `change_pct:<current>,<previous>`: change in percent (format `pct`);
  - `diff:<a>,<b>`: a - b.
- `sort`: `{"key", "desc"}` (a computed key works too). `limit`: keep the first n rows;
  `others: true` sums the rows cut into one row `Altri (n)` / `Others (n)`.
- `total`: `true` sums every money and number column (`eur`, `eur0`, `int`, `num`, `num1`), or a
  list of keys to sum. Shares total their rows, changes are computed from the totals, and the
  label goes in the first column that is not summed.

## Charts

```json
{"type": "column", "source": "sales.json:months", "category": "month", "categoryFormat": "mon",
 "values": ["revenue", "previous"], "labels": ["2026", "2025"], "format": "eur",
 "title": "Ricavi mensili"}
```

`type`: `column`, `bar` (horizontal, for long labels or rankings), `line` (trends over time) or
`pie` (one value key, a few parts of a whole). `values`: 1 to 6 keys of the rows; `labels`: their
names in the legend; `format`: of the values; `categoryFormat`: of the labels (`mon` for months);
`sort` and `limit` as in tables (at most 60 categories).

## Key figures

```json
{"label": "Ricavi", "value": "sales.json:totals.revenue", "format": "eur",
 "delta": "change_pct(sales.json:totals.revenue, sales.json:totals.previous)",
 "deltaFormat": "pct", "deltaLabel": "sull'anno precedente"}
```

`value` and `delta` are references or functions. The delta is shown with a sign, green when
positive and red when negative. 1 to 8 items (up to 4 per row).
