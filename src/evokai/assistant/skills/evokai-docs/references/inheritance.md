# Settings that inherit

Reference of the settings that one level can set for the levels below it. How to use them, step by step:
[Set something once](settings.md).

## Levels

From the most general to the most specific:

| Level | Who sets it | Where it is kept |
| --- | --- | --- |
| Default | Evokai, or the deployment for the settings that start from an `EVOKAI_*` variable | read-only |
| System | the deployment's owners | `settings` of the system policy |
| Application | the application's owners | `settings` of the application's policy for what agents inherit; the application itself for its own settings |
| Agent | who edits the agent | the agent's definition |

The value of the most specific level that sets one applies. A session token keeps the choices it always had,
on top, except where a lock holds them ([Locks](#locks)).

With nothing set on the system or the application, everything behaves as without inheritance.

## Which agents follow

An agent follows the settings its definition lists in `inherit`: setting ids, or `"*"` for every one an agent can
inherit, those of later versions included. `["*", "!model"]` follows everything but the model. A setting that is not listed applies as the definition says. Definitions without `inherit` follow nothing and
keep their version. The own value of a followed setting stays in the definition, unused.

- `max_output_tokens`, `markup` and `voice.wait_phrases` are followed by an agent that sets none, with or without
  `inherit`.
- A map (`model_settings`, `markup`, `voice.wait_phrases`) merges: the more specific level wins key by key.
- An agent that follows `model` runs its own model until a level above sets one.
- `knowledge.*` changes nothing for an agent without knowledge bases.

The stored version does not change when a level above does: the value holds from the next turn, on every instance and in
open conversations too.

## Locks

A level locks a setting for the levels below it. A setting's lock is one of:

| Lock | What the levels below may do |
| --- | --- |
| `fixed` | nothing: the locked value applies |
| `lower` | lower a number, switch something off, choose a more restrictive option, or keep a part of a list |

A lock holds the value that applies at its level, its own or an inherited one. `model` needs a value before it can be
locked. A value that a lock overrides stays saved and is reported as `ignored`. A lock also binds agents that follow
nothing. An application locks only what agents inherit. Security controls have locks of their own: see
[Security](security.md).

Caps need a value before they can be locked, as the model does. A lock on `currency` holds `exchange_rate` too.

### What a lock holds besides its own field

Some settings can be decided in a second place. The lock holds that one as well, and the view lists an agent's fields
that do not count in `held`:

| Locked | Also held |
| --- | --- |
| `model` | the agent's `models` do not apply, and a session token that asks for another model is refused (403 `model_locked`). `fallbacks` has a lock of its own: lock it too to decide every model that may answer |
| `max_output_tokens` | `max_tokens` in `model_settings`, in any provider's spelling and at any depth: a lower one applies, a higher one is lowered |
| `temperature` | `temperature` in `model_settings`, which is left out |
| `model_settings` | the agent's own `temperature`, when the locked options have one |
| `batch_tool_calls` on | `parallel_tool_calls: false` in `model_settings` |
| `voice.wait_phrases` | the older `voice.fillers` |
| `voice.voice_id` | the voice of a session token (403 `voice_locked`) |
| `caps` | the caps of a session token: they apply only when lower |

A token given before the lock keeps working, with the locked model and voice.

Not held, because they decide something else: the language of a session (a lock on `locale` holds the application's), the
model that a capability uses for its own calls (lock `capabilities.<id>`), a provider's own code execution or memory tool
(lock `grants.builtin:<name>`), the attachments of an e-mail channel (its own settings), the summary that compaction
writes, and the models and options that an evaluation compares.

## What decides before

An inherited value never gives what the application was not granted: a permission, the data protection and the
deployment's allow-list are checked on the value that applies. A change that would give an agent a model it may not call
is refused when it is saved (400 `inherited_not_allowed`, with `problems`).

Never inherited: name, title, instructions, prompt, modules, suggestions, MCP servers, skills, knowledge bases, handoffs,
subagents, output schema, channels, A2A, confirmation labels and anything secret.

## Settings

<!-- settings:start -->

### What an agent inherits

| Setting | Takes | Starts from | Lock |
| --- | --- | --- | --- |
| `model` | text | none | fixed |
| `fallbacks` | list | `[]` | fixed |
| `max_output_tokens` | int 64 to 128000 (tokens) | `EVOKAI_MAX_OUTPUT_TOKENS` | lower |
| `max_tool_calls_per_turn` | int 1 to 100 (calls) | `6` | lower |
| `temperature` | number 0 to 2 | none | fixed |
| `model_settings` | map | `{}` | fixed |
| `prompt_cache` | `off`, `5m`, `1h` | `off` | fixed |
| `azure_api` | `chat`, `responses` | `chat` | fixed |
| `reuse_read_only_answers` | bool | `false` | fixed |
| `batch_tool_calls` | bool | `false` | fixed |
| `show_reasoning` | bool | `false` | lower |
| `show_tool_args` | bool | `false` | lower |
| `client_tools.navigate.enabled` | bool | `true` | lower |
| `client_tools.navigate.path_pattern` | text | `^/[A-Za-z0-9/_?=&.-]*$` | fixed |
| `client_tools.chart` | bool | `true` | lower |
| `client_tools.chart_from_tools` | bool | `false` | fixed |
| `client_tools.diagram` | bool | `true` | lower |
| `client_tools.ask` | bool | `true` | lower |
| `client_tools.memory` | bool | `true` | lower |
| `client_tools.components.enabled` | bool | `false` | lower |
| `client_tools.components.groups` | `structure`, `data`, `forms`, `media`, `numbers`, `comparisons`, `time`, `business`, `people` | all | lower |
| `client_tools.components.open` | `structure`, `data`, `forms`, `media`, `numbers`, `comparisons`, `time`, `business`, `people`, `app` | `[]` | fixed |
| `client_tools.forms` | bool | `false` | lower |
| `client_tools.end_turn_after_ui` | bool | `false` | fixed |
| `follow_ups.enabled` | bool | `false` | lower |
| `follow_ups.model` | text | none | fixed |
| `markup` | map | none | fixed |
| `attachments.enabled` | bool | `false` | lower |
| `attachments.types` | `png`, `jpeg`, `webp`, `gif`, `pdf`, `docx`, `xlsx`, `pptx`, `txt`, `md`, `csv` | all | lower |
| `attachments.max_file_mb` | int 1 to 50 (MB) | `10` | lower |
| `attachments.max_files` | int 1 to 10 (files) | `5` | lower |
| `attachments.max_conversation_mb` | int 1 to 1000 (MB) | `50` | lower |
| `code.enabled` | bool | `false` | lower |
| `code.max_calls_per_turn` | int 1 to 50 (calls) | `6` | lower |
| `code.max_calls_per_day` | int 1 to 10000 (calls) | `60` | lower |
| `code.files.enabled` | bool | `false` | lower |
| `code.files.types` | `xlsx`, `docx`, `pptx`, `pdf`, `csv`, `png` | all | lower |
| `code.files.max_file_mb` | int 1 to 50 (MB) | `10` | lower |
| `code.files.max_files` | int 1 to 10 (files) | `5` | lower |
| `code.files.max_conversation_mb` | int 1 to 1000 (MB) | `50` | lower |
| `knowledge.auto` | bool | `false` | fixed |
| `knowledge.top_k` | int 1 to 20 (passages) | none | lower |
| `source_check.mode` | `off`, `monitor`, `show` | `off` | fixed |
| `source_check.model` | text | empty | fixed |
| `memory.episodes` | bool | `false` | lower |
| `memory.recall` | int 0 to 20 (memories) | `6` | lower |
| `voice.first_clause_min_chars` | int 0 to 1000 (characters) | `48` | fixed |
| `voice.prompt_rule` | text | Evokai's text | fixed |
| `voice.voice_id` | text | empty | fixed |
| `voice.wait_phrases` | map | `EVOKAI_WAIT_*` | fixed |
| `capabilities.<id>` | `{enabled, config}` | off | fixed |

### What an application inherits

| Setting | Takes | Starts from | Lock |
| --- | --- | --- | --- |
| `locale` | text | `en` | fixed |
| `timezone` | text | `UTC` | fixed |
| `currency` | text | `USD` | fixed |
| `exchange_rate` | number | `1.0` | none |
| `conversation_ttl_days` | int 1 to 3650 (days) | none | lower |
| `audit_ttl_days` | int 1 to 3650 (days) | `EVOKAI_AUDIT_TTL_DAYS` | fixed |
| `security_event_ttl_days` | int 1 to 3650 (days) | `EVOKAI_SECURITY_EVENT_TTL_DAYS` | fixed |
| `memory_mode` | `off`, `ask`, `on` | `on` | lower |
| `memory_ttl_days` | int 1 to 3650 (days) | none | lower |
| `tracing_content` | `none`, `masked`, `full` | `masked` | lower |
| `redteam_gate` | `off`, `monitor`, `enforce` | `off` | fixed |
| `redteam_min_score` | number 0 to 100 | `80` | fixed |
| `redteam_on_save` | bool | `true` | fixed |
| `eval_on_save` | bool | `true` | fixed |
| `unanswered_questions` | bool | `false` | fixed |
| `improvements` | bool | `false` | fixed |
| `promote_min_pass_rate` | number 0 to 100 | none | fixed |
| `cost_alert_thresholds` | list (%) | `[75, 90, 100]` | fixed |
| `caps` | map | none | fixed |
| `speech_redaction` | bool | `true` | fixed |
| `stt_filter` | bool | `true` | fixed |
| `grants.<kind>:<name>` | bool, or a model's level | see below | lower |

<!-- settings:end -->

Notes:

- `currency` and `exchange_rate` are inherited together. An application in US dollars that never chose a currency follows
  the system.
- `caps` of the system apply, whole and in the system's currency, to an application that chose no cap.
- `grants.<kind>:<name>` is the default of a [permission](configuration.md#capability-grants): the system sets it, by exact name
  or, for models and custom client tools, by pattern; an
  application's own permissions override it. A model's level is `off`, `fallback` or `any`.
- A new application takes the privacy defaults (retention, memory) only for what the system does not set.
- The gateways follow `security_event_ttl_days` and `audit_ttl_days`.

## In the console

| Level | Where |
| --- | --- |
| System | **Administration**, **System settings**: for the agents, for the applications, security, data protection, versions and tests |
| Application | **Settings**, **For the agents**: the values for its agents, and what it takes from the system. **Limits**, **Privacy**, **Security** and **Permissions** keep their own settings |
| Agent | the sections of its page, and **Own choices**: what changes from the application |

- Every setting is one row: its name, the value that applies, where it comes from, the way back to inheriting and, on the
  system and the application, the lock with what it means. The id of a setting is in the tooltip of its name.
- Saving the system or an application shows first which applications and agents change, before and after.
- An agent goes back to following the application for one setting, a section or everything, with the same preview. The
  change is saved with the agent, as a new version.
- A new agent follows its application in everything.
- **Go to** (Ctrl K) and the search of each page find a setting by name or id; a filter shows only what was changed at
  that level.

## API

| Route | Role | What it does |
| --- | --- | --- |
| `GET /v1/admin/settings` | viewer | `version`, `locked`, `items` (every setting with the value of each level, `inherited`, `effective`, `source`, `lockedBy`, `held`) and `agents` (per setting: `own`, `inherits`, `inherited`, `effective`, `source`, `lockedBy`, `ignored`, `held`) |
| `PUT /v1/admin/settings` | owner | `{values: {id: value}, locked: [ids], note}`: only the settings named change, `null` goes back to inheriting, `locked` is the whole list (left out, it stays) |
| `POST /v1/admin/settings/preview` | viewer | the same body, and optionally `security` and `data_protection`: `changes`, each `{scope, application, name, id, before, after}`; nothing is saved |
| `POST /v1/admin/settings/follow` | operator | `{agents: [names] or "*", ids: [ids] or "*"}`: a new version of each agent that follows them |
| `GET`, `PUT /v1/console/system-settings`, `POST .../preview` | deployment owner | the same for the system |

What agents inherit and the locks are a part of the versioned policy: `/v1/admin/policy/versions`, `diff`, `restore` and
`copy` cover them. The audit log records `settings.put` and `system_settings.put`.

## Config file

```yaml
system:                       # every application of the deployment
  settings:
    values: {timezone: Europe/Rome, conversation_ttl_days: 90}
    locked: [conversation_ttl_days]
application:
  slug: bookshop
  name: Bookshop
  timezone: Europe/Paris      # an application's own settings keep their own keys
  settings:                   # what its agents inherit
    values: {model: "openai:gpt-5-mini", attachments.max_files: 3}
    locked: [attachments.max_files]
agents:
  - name: helper
    model: "openai:gpt-5-mini"
    inherit: ["*"]
    instructions: You help people choose a book.
```

`settings` in the file is the whole part, as `security` is: a value left out is no longer set. `EVOKAI_BOOTSTRAP_APPS`
takes `settings` for an application in the same shape.
