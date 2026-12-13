# powerpoint: scripts/build.py args

```text
{
  "filename": text,              file name; placeholders allowed; ".pptx" forced (default: title)
  "title": text,                 deck title (title slide, footer of every slide)
  "subtitle": text?,             title slide
  "locale": "it" | "en"?,        default "it"
  "accent": "#RRGGBB"?,          bars, table headers, key figures, first chart series
  "slideCount": number?,         the slides the person asked for, title slide included: the
                                 script refuses a deck of another length (nothing written)
  "slides": [ slide ]            1 to 80
}

slide (every one takes "notes": text, the speaker notes):
  {"type": "title", "title"?, "subtitle"?}
  {"type": "section", "title"}
  {"type": "bullets", "title", "items": [text], "numbered"?: bool}     at most 10 items
  {"type": "text", "title", "text"}
  {"type": "kpis", "title", "items": [{"label", "value", "format"?, "delta"?, "deltaFormat"?, "deltaLabel"?}]}
  {"type": "table", "title", <table spec>}
  {"type": "chart", "title", "chart": {"type", "source", "category", "values", "labels"?,
                                       "format"?, "categoryFormat"?, "sort"?, "limit"?}}
```

Every text takes placeholders (`{{file:path|format}}`, see data.md) and `**bold**`.

## Layout

16:9 (13.33 x 7.5 in), drawn on the blank layout: an accent mark and the title at the top left,
content between 1.45 and 6.75 in, the deck title and the slide number in the footer (not on the
title and section slides). Font sizes shrink to fit: bullets from 24 to 16 pt, text from 22 to
14 pt; when even the smallest does not fit, the script asks you to split the slide.

- Key figures: cards with the same value size, up to four per row (5 to 8 items make two rows).
- Tables: at most 12 rows per slide (more continue on the next slides, the totals row on the
  last), column widths from the content, numbers right-aligned.
- Charts: native PowerPoint charts the person can edit; value labels on single-series column and
  bar charts up to 12 categories, percentages on pies, a legend for several series. Bar charts
  list the first row at the top.

## Messages

On success the script prints the file, the number of slides, how many placeholders it resolved
and whether tables were split. On error it prints every problem with the slide it is in
(`slides[3] (bullets): 12 points: at most 10 per slide, split them into two slides`) and writes
nothing.
