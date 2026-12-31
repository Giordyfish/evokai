# How much personal data Evokai finds

A small, repeatable test of the three levels of [`pii.model`](security.md#levels-of-piimodel) on invented texts, Italian
first and English too. It is a way to see what each level is for and to catch a change that makes detection worse. It is
not a promise about your texts.

## Results

Version 0.24.0, 31 December 2026. **Found** means that every letter and digit of a value was covered; a value covered only
in part counts as missed. A **false alarm** is something covered that is not personal data.

| Texts | Level | Found | False alarms |
|---|---|---|---|
| Italian, held out (51 texts, 92 values) | `basic` | 13 (14%) | 0 |
| | `light` | 65 (71%) | 1 |
| | `strong` | 88 (96%) | 3 |
| English, held out (28 texts, 44 values) | `basic` | 5 (11%) | 0 |
| | `light` | 30 (68%) | 0 |
| | `strong` | 42 (95%) | 1 |
| Italian, first set (56 texts, 91 values) | `basic` | 25 (27%) | 0 |
| | `light` | 60 (66%) | 0 |
| | `strong` | 87 (96%) | 1 |
| Italian, second set (24 texts, 35 values) | `basic` | 7 (20%) | 0 |
| | `light` | 29 (83%) | 0 |
| | `strong` | 35 (100%) | 1 |
| English, first set (11 texts, 14 values) | `basic` | 4 (29%) | 0 |
| | `light` | 13 (93%) | 0 |
| | `strong` | 13 (93%) | 0 |

Read the two held-out rows first: the rules were improved while looking at the other three sets, so those numbers flatter
Evokai.

What each level covers, on all five sets together (the types with the most values):

| | `basic` | `light` | `strong` | Values |
|---|---|---|---|---|
| Names | 0 | 69 | 125 | 131 |
| Addresses | 0 | 20 | 25 | 25 |
| Dates of birth | 0 | 20 | 20 | 20 |
| Tax codes, VAT numbers, cards, IBANs, e-mails, phone numbers | 53 | 53 | 53 | 53 |
| Identity documents and health cards | 0 | 8 | 8 | 9 |
| Card expiry dates and security codes | 0 | 11 | 11 | 11 |
| Personal codes of other countries | 1 | 1 | 8 | 10 |
| Health and other sensitive facts | 0 | 0 | 0 | 2 |

- `basic` looks only for identifiers with a checkable format, and finds all of them here. It does not look for names or
  addresses: its low share of the total says what it is for, not that it fails.
- `light` finds a name when something introduces it (`my name is`, a column of a table), not a name in the middle of a
  sentence.
- `strong` adds the local model. It still misses some names, and it missed both sensitive facts.

On one laptop (Intel Core Ultra 7 255HX, 4 threads) a text took less than 1 ms with `basic` and `light`, and about
14 ms with `strong` (the median; the texts are one to six lines long).

## Method

- **Every person is invented.** Names, numbers and dates were made up and put together at random; a street or a town may
  exist, nobody was looked up there. Codes with check characters (tax codes,
  cards, IBANs) are computed by the script, so they are valid and none comes from a real document.
- **The texts** are e-mails, business letters, chat messages, tables, JSON, a log line, codes of other countries, and
  texts with nothing personal in them that look as if they had: order and batch numbers, product names, a company's
  founding date.
- **Marks** say what is personal data and what is neutral. A city, a company or a plain date is neutral: covering it or
  not changes nothing in the score.
- **Each text is read on its own**, as a new conversation, with the default types of the level and nothing declared: no
  `fields`, no `keep`, no identifiers of an application.
- **Held out**: `it-heldout` and `en-heldout` were written before the rules of 0.24.0 were changed, and their misses were
  not looked at until the rules were finished. From now on they are public and known: whoever changes the rules next
  writes new texts first and adds them as a new set.

## Limits

- **The texts were written by the project itself**, by the same hands as the rules. Real texts are longer, messier and
  different.
- **It is small**: 170 texts and 276 values. On the English held-out set one value is worth more than 2 points. Some
  types have one or two examples, too few to say anything.
- **Two languages.** The local model reads 24; the rules know Italian and English.
- **Nothing here is about pictures** ([how their text is read](security.md#text-in-pictures)), speech, or a conversation with many messages (where a value found once is covered
  everywhere).
- A score near 100% on these texts does not mean that no personal data goes out. For what must never go out, declare the
  [fields](security.md#levels-of-piimodel) that hold it.

## Run it yourself

From a clone of the repository:

```bash
uv sync --extra pii
uv run python scripts/pii_benchmark/run.py                                  # basic and light
uv run python scripts/fetch-pii-model.py models/pii                         # about 335 MB, once
uv run python scripts/pii_benchmark/run.py --model models/pii               # strong too
uv run python scripts/pii_benchmark/run.py --model models/pii --details     # what was missed, and the false alarms
uv run python scripts/pii_benchmark/run.py --model models/pii --json
```

Nothing leaves your computer. The texts and their marks are the `.txt` files in
[`scripts/pii_benchmark`](../scripts/pii_benchmark/run.py); the script's first lines explain the marks. A test keeps
`basic` and `light` from getting worse than this page says.
