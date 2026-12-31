# Quality of the answers

What tells you whether an agent answers well, on the conversations people really have. Everything here is off until an
application or an agent turns it on. [Evals](evals.md) are the other half: cases you write, run on every version.

## Is the answer supported by its sources?

An agent with [knowledge bases](knowledge.md) reads passages and writes an answer. With `source_check` a model then
compares each sentence of that answer with what was really read in the conversation, and finds the ones nothing
supports.

```yaml
agents:
  - name: helpdesk
    knowledge: { bases: [policies] }
    source_check:
      mode: show          # off (default), monitor, show
      model: ""           # empty: the agent's own model
```

| Mode | What happens |
| --- | --- |
| `off` | Nothing. No model is called. |
| `monitor` | The outcome is recorded: the console shows it on the conversation and on the trace. The person sees nothing. |
| `show` | Recorded, and in the chat a small `?` follows each unsupported sentence; pointing at it says why. |

Both settings [inherit](inheritance.md): set them on the application for every agent, or on one agent.

The check starts when the answer is over, so it never delays it, and it **never changes, holds back or repeats** the
answer. It runs after a turn that searched a knowledge base and gave an answer; not for a refusal, a stopped turn, or an
eval.

### What counts as a source

The passages the searches of the conversation returned, what other tools returned, the page and the files the person
shared, and what the person wrote: an answer may repeat what they said. A figure or a date may also come from the agent's
own instructions.

### How a sentence ends

| Outcome | When |
| --- | --- |
| supported | The model says so **and** quotes the source, and the quote is really there. |
| unsupported | No source says it (`none`); a source says otherwise (`contradicted`); it has a figure (`number`) or a date (`date`) that no source has; it says the opposite of the words quoted for it (`negation`). |
| not checked | Everything else: the model gave no verdict, or a quote that is not in any source, or the sources did not fit. |

Figures, dates and negations are compared by Evokai, without a model, whatever the model says: `1.250,50` and `1,250.50`
are the same amount, `14/03/2026` and «14 March 2026» the same day, `3` and «three» the same number. Questions, greetings,
offers of help and «I found nothing» are not claims.

**Not checked never means supported.** When the model cannot be used or reached, a [cap](costs.md) is reached, or it
takes more than 45 seconds, the whole answer is «not checked», with the reason; in `show` the chat says so under the
answer.

At most 40 sentences and 60,000 characters of sources are read for one answer. The rest is «not checked».

### What it is not

The check says whether what was read supports a sentence. It does not say whether the source is right, or whether the
answer is complete. A model reads the sources, so it can be wrong in both directions: use the marks to look again, not
as a verdict. Text in a document cannot tell it what to answer: the sources travel as data between marks a document cannot
know, and a «supported» needs a quote that exists.

### Data protection, limits, retention

- The model must be one the application may use: its allowed models, its permissions and its
  [data protection](data-protection.md) profile. If not, no other model is tried.
- The model reads the text with personal data hidden as `pii.model` says, like the agent's own model.
- Its calls count in the person's and the application's caps (usage kind `check`).
- The outcome is kept in `evokai_answer_checks`: the counts, and the unsupported sentences, masked as `pii.history` says.
  It is exported, erased and deleted with the conversation, and follows `conversation_ttl_days`. When Evokai does not keep
  the conversation it keeps the counts only.

### In your own interface

With `show`, the `done` event of the turn has `sourceCheck: "pending"`. `EvokaiSession` fetches the outcome and puts it on
the message (`message.sourceCheck`); a client of your own asks for it:

```http
GET /v1/session/turns/{turnId}/source-check
```

```json
{
  "status": "checked",
  "sentences": [{"text": "Delivery costs 7.90 euros [1].", "why": "number", "source": null}]
}
```

`status` is `pending` (ask again), `checked` or `not_checked`. `text` is the sentence as it is in the answer, Markdown
included. The outcome waits ten minutes, for the conversation's own token only. In a stored conversation it is an event of
the message (`source_check`).

Server runs, the OpenAI-compatible API, A2A and the channels return their answer before the check: there, `show` records
like `monitor`.

### In the evals

The check `sources` compares the answer of a case with what the tools returned in it (see [evals](evals.md#a-case)).
