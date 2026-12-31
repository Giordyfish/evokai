# Evals

Test cases per agent, run on demand and every time a new version is saved, compared with the version before. In the
console: an application's **Evals** tab.

## A case

An input, optionally the page the user would be looking at, and the checks its answer must pass:

| Check | Passes when |
| --- | --- |
| `contains` / `not_contains` | The answer has (or has not) a text (`case_sensitive`, default false). |
| `regex` | The pattern matches somewhere in the answer (`ignore_case`). |
| `json_schema` | The answer is JSON (the whole text, a fenced block or the first object) valid against the schema. |
| `tool_called` / `tool_not_called` | The agent called (or did not call) a tool; `args` (optional) must match one call's arguments. Client tools count: `ui_chart`, `ui_ask`, `ui_navigate`... |
| `rubric` | A judge model says the answer meets the rubric (pass or fail), or grades it (`scale: "0-2"`, below). **Off by default**: set the application's judge model (`eval_judge_model`); without one the check is skipped and does not count. A run in which all the checks of a case were skipped (`unjudged`) does not [promote a version](environments.md#promote-and-roll-back). |
| `sources` | What the tools returned supports the answer, sentence by sentence, but for `allow` sentences (default 0). Read by the same judge model ([how](quality.md#is-the-answer-supported-by-its-sources)); skipped without one, when no tool returned anything, or when a sentence could not be checked. |

A case passes when no check failed and the turn ended without an error. A case with a page sends it like a browser
does (`path`, `title`, `text`; a text alone is shown as the root page `/`).

### A conversation of several turns

The answers that go wrong are often the follow-ups: «And the margin of the same month?» after a question about
revenue against the forecast. A case can be a conversation: `turns` in place of `input`, `page` and `checks`, each turn
with its own input, optional page and optional checks.

```json
{
  "turns": [
    {"input": "How did November's revenue go against the forecast?",
     "checks": [{"type": "rubric", "scale": "0-2", "rubric": "2: the revenue, November's forecast and the gap."}]},
    {"input": "And the margin of the same month?",
     "checks": [{"type": "rubric", "scale": "0-2", "rubric": "2: the margin against November's margin forecast. 0: December's forecast used as November's."}]}
  ]
}
```

The turns run in order in **one** throw-away conversation, each seeing the ones before, as a person's would. The case
passes when every turn's checks pass; a turn that ends in an error ends the case there. A turn without checks only
leads to the next. A case has at most 10 turns. A case of one input is unchanged (`turns` is `null`).

### Graded rubrics

A presence check (`contains`, `regex`) passes an answer that mentions the right figure in the wrong place, or
December's forecast presented as November's. A graded rubric asks the judge for a score:

| Field | Meaning |
| --- | --- |
| `scale: "0-2"` | **0** wrong or misleading, **1** right but missing what was asked, **2** right and complete. |
| `pass_at` | The lowest score that passes (0 to 2, default 2). Only with a scale. |

The judge reads the rubric, the conversation so far (every earlier question and answer), the question, the text the
agent's tools returned in the conversation (the data it had, to tell right from wrong) and the answer, and returns a
score with a one-sentence reason. Write in the rubric what each score means for this question. The score is stored
with the check (`score`), each case has the mean of its graded checks (`score`), and a run has the mean of all of
them (`meanScore`) next to its pass rate. A judge that gives no score within the scale leaves the check skipped.

**The judge is blind**: it never learns which version, model or reasoning effort produced the answer. Nothing in what
it reads names them, so a comparison between versions, models or efforts grades each answer on its own.

## A run

Each case is a **real turn** of the agent, through the same engine, tools, security guard and client tools a person
gets, for a dedicated **test subject** (`eval:<agent>`) in a throw-away conversation that keeps nothing:

- read-only tools run; a tool that changes data stops the turn at its confirmation and **never runs** (the case's
  reason is `confirm`, and `tool_called` sees the call);
- MCP servers called as the user get the application's **test user's token** (`eval_credential`, stored encrypted),
  if one is set; without it their tools are simply not available;
- the conversation is deleted after the case; its usage stays, as kind `eval`.

A run compares the version under test with a **baseline**: on save, the version that was active before; on demand,
the version you pick (or none). It stores, for each case and version, every check's outcome (and score), the answer, the tools
called, latency and tokens, and for a conversation each turn's. The console shows the history (pass rate, mean score,
its change, latency change, tokens of the new version as a share of the baseline's, the share of the eval budget the
run used) and each run's cases with the answers side by side (a word diff), turn by turn. Latency is per turn: the
median (`latencyMs`) and the 90th percentile (`latencyP90Ms`).

At most 50 enabled cases run (by name); one run per agent at a time. On save the run is skipped while another one is
going, when the agent has no enabled case, or when the application turned it off (`eval_on_save: false`).

## Red team, model and effort comparisons

Three more suites run on the same machinery: the built-in attack suite of every saved version, with its security
score and the publish gate ([red team](redteam.md)), the agent's cases on the cheaper allowed models, for «the
cheapest model that passes» ([costs](costs.md#the-cheapest-model-that-passes)), and the agent's cases at each
reasoning effort of its own model, for «the lightest effort that passes»
([costs](costs.md#the-lightest-effort-that-passes)). All spend the eval budget (tags `evokai:redteam`,
`evokai:models`, `evokai:efforts`).

## Budget

Eval usage is recorded as kind `eval` (it shows up in `GET /v1/usage?groupBy=kind`). It **never counts against the
caps of the application's users nor the application's own caps**: evals have their own monthly budget per
application, `eval_monthly_usd` (2 by default, a plain number on the console's Limits page). A run that reaches it
stops with status `limit`. People see only shares of it, never an amount.

## Settings (application)

| Setting | Default | Meaning |
| --- | --- | --- |
| `eval_monthly_usd` | 2 | The evals' monthly budget, apart from the caps |
| `eval_judge_model` | none | The model that judges `rubric` checks (within the allow-lists) |
| `eval_on_save` | true | Run an agent's cases when a new version is saved |
| `promote_min_pass_rate` | none | The lowest pass rate, in percent, to [promote a version from test to production](environments.md#promote-and-roll-back) |
| `eval_credential` | none | A test user's token for MCP servers called as the user (write-only; `""` clears it) |

Set them with `PATCH /v1/admin/application` (owner) or on the console's Limits page.

## API (admin key or console)

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/v1/admin/agents/{agent}/evals/cases` | The agent's cases |
| PUT / DELETE | `/v1/admin/agents/{agent}/evals/cases/{name}` | Create or replace (`{input, page?, checks, enabled}` or `{turns: [{input, page?, checks?}], enabled}`), remove |
| POST | `/v1/admin/agents/{agent}/evals/runs` | Start a run now (`{version?, baseline?}`), 202 `{runId}`; 409 `eval_running` |
| GET | `/v1/admin/agents/{agent}/evals/runs` | History, newest first, and the budget used this month (share) |
| GET | `/v1/admin/evals/runs/{id}` | A run with every case's result per version |
| PUT | `/v1/admin/agents/{name}` | Saving a new version answers `evalRunId` when it started a run |

The TypeScript client has them as `admin.evals.cases`, `putCase`, `deleteCase`, `start`, `runs`, `run`.
