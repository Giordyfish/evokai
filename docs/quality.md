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

## Unanswered questions

The questions the knowledge bases could not answer, grouped by subject, with how many people asked and when. Off by
default; an owner turns it on in **Limits**, or with the application's settings:

```yaml
applications:
  - slug: bookshop
    unanswered_questions: true
```

A question is collected from then on, never from conversations that are already over, for one of four reasons:

| Reason | When |
| --- | --- |
| `no_match` | Every search of the turn found nothing. |
| `weak_match` | Passages were found and the answer cites none of them. |
| `unsupported` | The [check above](#is-the-answer-supported-by-its-sources) found a sentence no source supports. It needs `source_check`. |
| `thumbs_down` | The person gave the answer a thumbs down. Taking it back removes the reason. |

Greetings, thanks and one-word messages are left out. So are turns that stopped before an answer (waiting for a confirmation,
or at a cap), evals, the console assistant, conversations kept in external storage, and server runs without a conversation.

### What is kept

The question and what the agent searched for, with **known identifiers masked for good**, whatever `pii.history` says, and then
cut to 500 characters; when the data protection could not check the text, nothing is kept. The console never shows who asked: it links the
conversation, which opens on its own page, with that page's rules. A question goes with its conversation, with the
person's data when they are erased, and after `conversation_ttl_days`; it is part of the person's export.

### How they are grouped

With the embedding model of the application's knowledge bases, when the [data protection](data-protection.md) allows it;
the masked question is what is sent. Without one, by the words the questions share. Neither is exact: two subjects can end
up together, or one in two groups. The latest 2,000 questions are compared.

### What to do with one

In **Conversations > Unanswered** (`/v1/admin/questions`), a viewer reads; an operator can:

- mark a subject **solved**: a new question on it opens it again and says so;
- **ignore** it: new questions are counted, and it stays ignored;
- make a **[test case](evals.md)** of one of its agents, with what the right answer must contain;
- write a **document**: a draft is kept with the subject and no agent reads it; publishing uploads it to a knowledge base
  and marks the subject solved;
- delete it; the conversations stay.

Every change is audited, without the texts.

## Proposed improvements

Evokai can draft a change to an agent from what went wrong. Off by default; an owner turns it on in **Limits**, or with
`improvements: true` in the application's settings. Then, on the agent's **Evals** page, a person asks for a proposal. There
is no schedule: nothing is drafted by itself.

A model reads the agent's open [unanswered questions](#unanswered-questions), its answers of the last 90 days with a thumbs
down (where Evokai keeps the conversation), and the test cases the version in use failed in its latest run. It proposes up
to eight changes, each shown as a difference, with its reason and the cases behind it.

| It can change | It never changes |
| --- | --- |
| The agent's own instructions | A prompt shared by name, instructions saved before Handlebars |
| Which of its prompt modules are on, and their values | The text of a module: other agents use it |
| Which of the skills it may already use are always loaded | Which skills it may use, or their text |
| The starter questions | Tools, permissions, model, security, caps, anything else |

### A person decides

1. Tick the changes to keep.
2. **Run the test cases**: a version with those changes is stored aside, where nobody gets it, and the agent's
   [test cases](evals.md) run on it and on the version in use. The page says better, worse or the same.
3. **Apply** saves a new version as the editor does, with the same checks, the [red team gate](redteam.md) included.
   Restoring the version before undoes it.

Applying needs a confirmation, and is recorded as untested, when the test cases have not run on exactly those changes, or all
the checks of a case were skipped. When the agent has changed in the meantime, the proposal no longer applies: ask for a new
one. The console assistant can neither ask for a proposal nor apply one.

### A conversation cannot write an agent

What people write is untrusted. A person could dictate a rule in the hope that the model carries it into the instructions,
so the model's word is never enough:

- the cases go to the model with personal data masked, between marks they cannot know, as data;
- a case that tries to give orders is not read;
- one person is in two cases at most, and of a group of questions the model reads three at most, each of another person:
  asking the same thing again gives nobody more room;
- a change is left out when it repeats six words in a row of a case, reads like an injected order, or brings in a link, an
  address, personal data or a template field the agent did not have. The page says how many were left out, and why.

**These checks do not understand meaning.** A bad rule in other words can pass them: that is why a person reads the
difference before applying it.

The call is paid from the [eval budget](evals.md) and goes to `eval_judge_model`, or to the agent's own model, only when the
application's [data protection](data-protection.md) allows it. A proposal keeps where its cases are, not their text. Until
somebody decides, it goes when one of those conversations is deleted (one deleted while the proposal is being drafted makes it
fail); after `conversation_ttl_days` it goes in any case.
