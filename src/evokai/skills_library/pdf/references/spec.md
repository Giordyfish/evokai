# pdf: scripts/build.py args

```text
{
  "filename": text,              file name; placeholders allowed; ".pdf" forced (default: title)
  "title": text,                 large title on page 1
  "subtitle": text?,             under the title
  "locale": "it" | "en"?,        default "it": numbers, dates, "Pagina X di Y" / "Page X of Y"
  "accent": "#RRGGBB"?,          headings, table headers, key figures (default a neutral blue)
  "header": text?,               top left from page 2 (default: the title)
  "footer": text?,               bottom left; the page number is bottom right
  "blocks": [ block ]            1 to 300
}

block:
  {"type": "heading", "text": text, "level": 1 | 2 | 3}
  {"type": "paragraph", "text": text}
  {"type": "bullets", "items": [text]}
  {"type": "numbered", "items": [text]}
  {"type": "table", <table spec>, "caption": text?}
  {"type": "kpis", "items": [{"label", "value", "format"?, "delta"?, "deltaFormat"?, "deltaLabel"?}]}
  {"type": "chart", "chart": {"type", "source", "category", "values", "labels"?, "format"?,
                              "categoryFormat"?, "title"?, "sort"?, "limit"?}}
  {"type": "pagebreak"}
```

Every text takes placeholders (`{{file:path|format}}`, see data.md). Paragraphs, bullets and labels
take `**bold**`; a newline is a line break, a blank line a new paragraph.

## Layout

A4 portrait, margins 2 cm, Helvetica 10 pt (accented letters and the euro sign are fine; symbols
outside the Western European set are replaced, like an arrow by `->`). Tables fill the text width,
columns in proportion to their content (or `width` in cm), long cells wrap, the header row repeats
on every page, numbers are right-aligned, a totals row in bold. Key figures are cards, up to four
per row. Charts are vector drawings at the text width, kept on one page with their title. A heading
is never left alone at the bottom of a page.

## Messages

On success the script prints the file, its pages, the number of blocks, tables, key figure rows and
charts, and how many placeholders it resolved. On error it prints every problem with the block it
is in (`blocks[4] (table): ...`) and writes nothing.
