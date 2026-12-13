# word: scripts/build.py args

```text
{
  "filename": text,              file name; placeholders allowed; ".docx" forced (default: title)
  "title": text,                 large title on page 1
  "subtitle": text?,             under the title
  "locale": "it" | "en"?,        default "it": numbers, dates, "Pagina X di Y"
  "accent": "#RRGGBB"?,          headings, table headers, key figures (default a neutral blue)
  "header": text?,               top right from page 2 (default: the title; "" for none)
  "footer": text?,               bottom left; the page number is bottom right
  "blocks": [ block ]            1 to 300
}

block:
  {"type": "heading", "text": text, "level": 1 | 2 | 3}
  {"type": "paragraph", "text": text}
  {"type": "bullets", "items": [text]}
  {"type": "numbered", "items": [text]}          numbering restarts at 1 for each list
  {"type": "table", <table spec>, "caption": text?}
  {"type": "kpis", "items": [{"label", "value", "format"?, "delta"?, "deltaFormat"?, "deltaLabel"?}]}
  {"type": "chart", "chart": {"type", "source", "category", "values", "labels"?, "format"?,
                              "categoryFormat"?, "title"?, "sort"?, "limit"?}}
  {"type": "pagebreak"}
```

Every text takes placeholders (`{{file:path|format}}`, see data.md). Paragraphs, bullets and labels
take `**bold**`; a newline is a line break, a blank line a new paragraph.

## Layout

A4 portrait, margins 2.2 cm left and right, Calibri 10.5 pt. Headings use the Word styles Heading 1
to 3 (the navigation pane and a table of contents find them). Tables fill the text width, columns
in proportion to their content (or `width` in cm), shaded header repeated on every page, banded
rows, numbers right-aligned, a totals row in bold. Key figures are cards, up to four per row.
Charts are drawn as images (matplotlib) at the text width, at most 8.5 cm tall; the chart title is
a bold line above it.

## Messages

On success the script prints the file, the number of blocks, tables, key figure rows and charts,
and how many placeholders it resolved. On error it prints every problem with the block it is in
(`blocks[4] (table): ...`) and writes nothing.
