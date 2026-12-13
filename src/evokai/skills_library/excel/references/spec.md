# excel: scripts/build.py args

```text
{
  "filename": text,              file name; placeholders allowed; ".xlsx" forced (default: title)
  "title": text?,                first row of the first sheet
  "subtitle": text?,             second row of the first sheet
  "locale": "it" | "en"?,        default "it"
  "accent": "#RRGGBB"?,          header colour (default a neutral blue)
  "notes": [text]?,              lines under the first sheet's table
  "sheets": [                    1 to 20
    {
      "name": text,              sheet tab (at most 31 characters, []:*?/\ removed, made unique)
      "title": text?, "subtitle": text?,
      "source": reference,       a list of rows (see data.md)
      "columns": [{"key", "header"?, "format"?, "compute"?, "width"?}]?,
      "sort": {"key", "desc"?}?, "limit": n?, "others": bool?,
      "total": true | [keys]?, "totalLabel": text?,
      "notes": [text]?,
      "chart": {"type": "column"|"bar"|"line"|"pie", "category": key, "values": [keys], "title"?}?
    }
  ]
}
```

`width` is in Excel character units here (the other skills use cm).

## How cells are written

| Format | Cell value | Number format |
|---|---|---|
| `eur`, `eur0` | the number | `#,##0.00 "€"` / `#,##0 "€"` (en: `"€"#,##0.00`) |
| `int`, `num`, `num1` | the number | `#,##0`, `#,##0.00`, `#,##0.0` |
| `pct` | the number / 100 | `0.0%` |
| `pct100` | the number | `0.0%` |
| `date` | a date | `dd/mm/yyyy` (en: `yyyy-mm-dd`) |
| `month`, `mon` | the first day of the month | `mmmm yyyy`, `mmm yyyy` in the locale's month names |
| `text` | the text (numbers stay numbers) | General |

A null value is written as `n.d.` / `n/a` text (formulas skip it). A text that starts with `=` is
stored as text, never as a formula.

## Formulas

- The totals row uses `=SUM(first:last)` for summed and share columns.
- A `share_of` column is `=IFERROR(B5/B$12,"")` when its column is in the sheet, summed, and every
  source row is in the sheet (no `limit` cut, or `others: true`); otherwise its values.
- A `change_pct` or `diff` column is a formula when both of its columns are in the sheet.

## Charts

Native Excel charts that read the sheet's cells: `column` and `bar` get value labels up to 12
rows with one series, `pie` shows percentages, `line` gets markers. Several `values` make several
series with a legend. The totals row is never charted.

## Messages

On success the script prints the file, its sheets and rows, and how many placeholders it resolved.
On error it prints every problem (`sheets[1]: column 'revnue': the rows of sales.json:months have
no key 'revnue' (keys: month, revenue, previous)`) and writes nothing.
