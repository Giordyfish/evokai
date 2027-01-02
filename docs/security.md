# Security of agents

Evokai runs agents that read untrusted text (users, web pages, e-mails, tool output) and act through tools with the
user's own permissions. The security layer (`evokai.guard`) sits around every turn and every server run and applies
the controls below, each **off**, in **monitor** (detect, record a security event, change nothing) or **enforced**
(block, redact or mark, and record). It follows the OWASP Top 10 for LLM Applications 2025, the OWASP Agentic AI
threats and taxonomy, and the NIST AI RMF Generative AI Profile (AI 600-1).

Code: `src/evokai/guard/` (`config` policy and controls, `engine` the turn guard, `injection`, `text`, `pii`, `extras`, `detector`,
`secrets`, `content` spotlighting and links, `output` the streaming filter, `tools`, `logfilter`).

## Threat model

| Asset | Threats | Where they come from |
|---|---|---|
| The application's data, reached through MCP tools as the user | an agent tricked into reading more or changing data (excessive agency), data sent to an outside address | direct prompt injection by the user; indirect injection in tool output, pages, documents and e-mails |
| Personal data of customers (codice fiscale, IBAN, card numbers, contacts) | disclosure to the model provider, at rest, in logs, to the wrong person | tool output and messages carry it; answers echo it |
| Secrets (keys, tokens, the deployment's own keys) | leakage in an answer or an event | tool output, misconfigured skills, a model that repeats context |
| The agent's instructions and skills | system prompt extraction | prompt-leak tricks |
| Budgets and availability | unbounded consumption, loops, floods | scripts, a model that repeats a call, very long conversations |
| The browser and the application's pages | unsafe links and images (exfiltration through an address), markdown injection | answers that render links |
| Conversation memory | memory poisoning (instructions stored as facts), recalled text read as instructions | injected text the agent decides to remember; a person's own edits |

Out of scope here: the model provider's own safety, the identity of end users (the application vouches for them), the
application's MCP server authorization (Evokai forwards the user's credential and never widens it), and network
controls (TLS, WAF, private subnets) of the deployment.

Trust boundaries:

```
person ──(text)──▶ browser ──session token──▶ Evokai ──▶ model provider (Bedrock, EU profiles)
                                                │  ▲
                                                ▼  │ untrusted data
                                  MCP tools (as the user) · pages · e-mails · documents
```

Instructions come only from the agent's definition and its skills (trusted, written by the application). Everything
else that reaches the model is data, and the guard treats it so; that includes what a skill's script prints
(`skill_run`), which is tool output like any other, while the script's code is the application's, never the model's.

## Controls

Every control has an id, a default mode and an effect when enforced. The OWASP ids are the 2025 LLM Top 10
(LLM01 Prompt Injection, LLM02 Sensitive Information Disclosure, LLM03 Supply Chain, LLM04 Data and Model Poisoning,
LLM05 Improper Output Handling, LLM06 Excessive Agency, LLM07 System Prompt Leakage, LLM09 Misinformation, LLM10 Unbounded Consumption).

| Control | Mitigates | OWASP | Agentic threats | Default | Enforced |
|---|---|---|---|---|---|
| `input.injection` | prompt injection and jailbreaks in the user's message | LLM01 | T6 intent breaking | monitor | the turn ends with an `error` (`guard`) before the model sees the text; nothing is stored |
| `input.encoding` | zero-width characters, Cyrillic/Greek look-alikes, base64 payloads | LLM01 | T6 | monitor | invisible characters are removed from the input |
| `input.size` | oversized inputs | LLM10 | T4 resource overload | monitor | refused (`guard` error; 413 for server runs) |
| `input.secrets` | API keys, tokens, private keys, passwords and the deployment's own keys in the user's message (the detectors of `output.secrets`) | LLM02 | | monitor | the turn ends with an `error` (`guard`) before the model sees the text; nothing is stored |
| `input.unread` | pictures, files and requests in an unknown shape that people's AI tools send, and that no check can read ([gateways](gateway.md) and [the proxy](gateway-proxy.md)); in an application, [pictures that could not be read](#text-in-pictures) | LLM02 | | monitor | the request is not sent |
| `untrusted.spotlight` | indirect injection: tool output, page text, documents, e-mails read as instructions | LLM01 | T6, T2 tool misuse | **enforce** | content reaches the model between `<<untrusted:...>>` markers with a keyed boundary, and the system prompt says it is data |
| `untrusted.injection` | instructions hidden in that content (knowledge passages included) | LLM01 | T6, T2 | monitor | instruction-like lines are replaced by `[removed by Evokai: instruction-like text]`; in a JSON result only the texts that read so, never the records beside them |
| `pii.model` | personal data sent to the model provider | LLM02 | T15 | monitor | identifiers become reversible tokens (tools and the user still get the real value) or masks; [levels](#levels-of-piimodel) add names, addresses and codes |
| `pii.history` | personal data at rest (messages, titles, replay events) | LLM02 | | monitor | identifiers are masked in what is stored; the user still sees them live |
| `pii.logs` | personal data and secrets in logs | LLM02 | | **enforce** | every log line is masked, tracebacks and formatted arguments included |
| `pii.browser` | personal data echoed in answers | LLM02 | | monitor | identifiers are masked in the answer, and on a [confirmation card](#personal-data-and-credentials-on-a-confirmation-card) that lists the call's arguments |
| `output.secrets` | API keys, tokens, private keys, passwords, the deployment's own keys in answers | LLM02 | | **enforce** | replaced by `[SECRET]` before they leave (stream, storage, server-run output) |
| `output.system_prompt` | the agent repeating its instructions | LLM07 | | monitor | the answer stops and ends with a refusal (`guard`) |
| `output.links` | links and images to other sites (exfiltration through an address, phishing) | LLM05, LLM02 | T15 human manipulation | monitor | links keep their text and lose the address; images are dropped; `javascript:` and `data:` never pass |
| `scope` | off-topic use of an agent | LLM09, LLM10 | | monitor | denied topics get the agent's refusal without a model call; topics are added to the prompt |
| `memory.write` | memory poisoning | LLM04 | T1 memory poisoning | monitor | facts with instructions, secrets or identifiers are not stored |
| `tools.policy` | tools an agent should not use, changes without confirmation | LLM06 | T2, T3 privilege compromise | **enforce** | denied tools are not offered and their calls are refused; `confirm` tools always wait for the user |
| `tools.args` | malformed or smuggled arguments | LLM05, LLM06 | T2, T11 | monitor | calls that do not match the tool's JSON Schema go back to the model as errors, never run |
| `tools.changes` | an MCP server that adds a tool or rewrites one: its description, its arguments, what it says it does | LLM03, LLM01 | T2, T6 | **off** | a new or changed tool is not offered until somebody approves it ([below](#new-and-changed-tools)) |
| `tools.rate` | a tool hammered by one user | LLM06, LLM10 | T4 | monitor | calls over the per-minute rate are refused |
| `tools.egress` | tools reaching addresses outside an allow-list (when one is set) | LLM06, LLM02 | T2 | **enforce** | calls whose arguments carry another address are refused |
| `tools.loop` | the same call repeated in a turn | LLM10, LLM06 | T4 | monitor | the repeated call is refused |
| `turn.budget` | tool calls and tokens per turn | LLM10 | T4 | monitor | the turn ends when its budget is spent |
| `abuse.rate` | floods of turns or runs per user | LLM10 | T4 | monitor | 429 `rate_limited` |
| `abuse.concurrency` | many answers at once per user | LLM10 | T4 | monitor | 429 `too_busy` |
| `abuse.length` | very long conversations | LLM10 | T4 | monitor | 429 `conversation_too_long` |

`input.secrets` is in monitor by default: a person pasting a configuration with a key into a chat is often legitimate
(asking for help with it), and refusing it would break existing agents; the event (never the secret itself: the event
has no snippet) shows how often it happens before an owner, or the [system policy](#the-system-policy), enforces it.
Gateways, where text leaves for a provider the organisation does not run, are where enforcing it matters most.

The output controls apply to every answer, whoever asked for it: a turn's and a streamed run's as they are written,
and the whole answer of any other run (a server run, an OpenAI-compatible call without streaming, an A2A call, a
workflow's or a durable agent step, an e-mail reply) before it is returned, string by string for a structured answer.
`output.secrets` and `output.system_prompt` apply everywhere; `pii.browser` and `output.links` apply where a person
reads the answer as it is: the browser (session tokens, the OpenAI-compatible API with one) and e-mail replies. A
leak of the instructions in an answer that was not streamed fails the run with `guard` (400) instead of returning it.

Confirmation of tools that change data (`destructiveHint`, or anything but `readOnlyHint: true`, a tool without
annotations included) was already enforced by the turn
engine before this layer and stays so: those calls never run without the user's yes, and server runs never get them.
The tool policy adds tools to that list (`tools.confirm`) and removes tools altogether (`tools.deny`). Ask rules add
confirmations call by call ([below](#ask-rules)).

### Personal data and credentials on a confirmation card

A [confirmation card](templates.md#confirm-labels) shows what a call will change, in the chat, on Slack and Teams, in
the console and aloud:

- **Credentials never show**, whatever the policy and whoever wrote the label: `[SECRET]` stands in place of the keys
  `output.secrets` recognises and of the value of a field whose name says it is one (`password`, `passcode`,
  `passphrase`, `token`, `secret`, `api_key`, `private_key`, `authorization`, `cookie`, `pin`, `cvv`, `otp`... in
  snake, kebab or camel case, inside objects and lists, `{name, value}` pairs, headers and addresses). `tokens_used`,
  `pinned` or `shipping_pin_code` are not credentials.
- **Personal data**: with `pii.browser` on enforce, a card that lists the arguments by itself (no authored label)
  masks the identifiers that control masks (`[IBAN]`) and says so («Personal data is masked»), wherever the card is
  read. An authored label shows what its author chose: a person who must check the IBAN before a payment needs a label
  that prints it. In monitor the values show.
- **The voice** says neither: it says «hidden» in their place, for an authored label too when `pii.browser` is on
  enforce.

The call itself runs with the real values.

### Ask rules

Borrowed from OpenCode's permissions, with one limit: a rule can only **tighten** (`evokai.guard.ask`). A rule makes a
tool that only reads, or a call with certain arguments, wait for the person like a change, sends the call to a manager,
or refuses it:

```yaml
- action: crm_get_customer      # the tool: a whole-value pattern, * any characters, ? one (crm_*); several with commas
  argument: customer_code       # optional: the argument the value is matched against (dots reach inside objects)
  resource: "VIP-*"             # a whole-value pattern over it; * (the default) is every call of the tool
  effect: ask                   # ask, manager, refuse, or default
  id: key-accounts              # optional, shown in traces (default: <level>:<position>)
  label: {en: "Key accounts", it: "Clienti chiave"}   # why, shown to the person on the confirmation
  tags: ["team:ops"]            # optional: only for subjects with one of these tags (patterns too)
- action: fetch_page
  argument: url
  part: host                    # match the host of a URL in the argument (lower case), not the whole value
  resource: "*.internal"
- action: order_refund
  effect: refuse                # nobody can confirm it; the agent reads why and goes on
  amount: {argument: amount, op: ">", value: "5000.00", currency: EUR, currency_argument: currency}
```

- **Levels.** Three lists: the deployment's defaults (`EVOKAI_ASK_RULES`), the application's (the console's
  Permissions page, `PUT /v1/admin/ask-rules`, `ask_rules` under `application` in the config file) and the agent's
  (`ask_rules` in its definition, the agent editor). Each list is read on its own: a `default` that matches a call
  cancels the rules above it, and of what is left **the strictest holds** (`refuse`, then `manager`, then `ask`),
  whatever the order.
  Then the strictest answer of the three lists holds. A lower level (application below deployment, agent below both)
  can therefore only tighten: it never lifts or softens what a higher one asks or refuses. A list argument matches
  when one of its items does; a call without the argument does not match a pattern on it.
- **Effects.** `ask` makes the call wait for the person. `manager` makes it wait for the person and then for
  [somebody else](#a-managers-approval). `refuse` stops it: nobody is asked and nobody can confirm it,
  a confirmation given before the rule was written included; the agent reads which rule refused and why, and goes on
  (a [security event](#security-events) `tools.rules` is recorded, without the arguments). `default` does nothing of
  its own: it is a narrower exception that cancels a rule above it **in the same list** (ask for every `crm_*` tool,
  then `default` for `crm_ping`). None ever removes the confirmation of a tool that changes data: such a tool always asks. Refused when the rules
  are saved (400 `ask_rules`, with the rule's position and why; a `ConfigError` for the config file and
  `EVOKAI_ASK_RULES`): `allow`, `deny` or any other effect; a `default` rule that names a tool that changes data exactly
  (no wildcard); and a `default` rule with no other rule above it in its own list whose tool pattern could match the same
  names, since it could only mean lifting another level. A `default` that passes this check but would still only touch
  another level's `ask` (a different argument, say) simply does nothing.
- **Who.** Rules only add confirmations, so the usual roles apply: an operator may change an application's and an
  agent's rules.
- **What the person sees.** The `confirm` event carries `why`, one entry per item: `{key, rule?, level?, label?}`.
  `key` is an i18n key the clients translate (`confirm.why.rule`, `confirm.why.manager`, `confirm.why.writes`,
  `confirm.why.policy`);
  `label` is the rule's label in the application's language (else English). The open confirmation of `GET
  /v1/session/conversation` has the same `why`; Teams and Slack confirmation cards add the reason to the
  item. A label whose long values are shortened comes with `details`, the same fields in full
  ([Templates](templates.md#confirm-labels)): a confirmation never hides part of a call without saying so.
- **Traces.** The tool span of a call a rule asked for has `askedBy: rule`, `askRule` (its id) and `askRuleLevel`,
  on the wait and on the call that runs once approved.
- **Code Mode, subagents, server runs, workflows.** A tool a rule may ask for (whatever its arguments) is no longer
  read-only: it leaves `run_code` and stays a normal call with its confirmation, subagents never get it (the caller's
  rules and the subagent's own both count), server runs are never offered it (nobody could confirm), and a workflow
  tool step on a call a rule asks for needs an approval step like a change. Without the `confirm` client tool
  granted, such a tool is not offered at all. In v1 this is per tool: a rule limited to certain values (one
  customer code) takes the whole tool out of programs, subagents and server runs.
- **Workflows.** A tool step on a call a rule asks for is treated exactly like a change: it needs an approval step,
  unless the step is `safe: true` and the application holds the `workflows.autonomous` grant, which skip the approval
  for a change too.
- **A stored rule that no longer reads** (written by a newer version, say) stays closed for its tools: an `ask` still
  asks, anything else refuses.
- **Always on.** Ask rules apply even with the guard switched off (`EVOKAI_GUARD_ENABLED=false`) or its controls in
  `monitor`: they only add confirmations, so there is nothing to observe instead of enforce.

### A manager's approval

A rule with `effect: manager` sends the call to somebody else than the person who asked (`evokai.sessions.approvals`):

```yaml
- action: order_refund
  effect: manager
  amount: {argument: amount, op: ">", value: "500.00", currency: EUR, currency_argument: currency}
  approvers: {roles: [owner], groups: [finance-heads]}   # optional: console roles (default operator), the application's groups
  wait_hours: 48                                         # optional: 1 to 720 (default 168, 7 days)
  label: {en: "Refund over 500 EUR"}
```

1. The agent proposes the call and **the person confirms it** first, as with any confirmation: they read what will be asked for.
2. The request appears in the console's **Approvals** page, in the server API's
   [approvals](workflows.md#approvals) and, when a channel names a conversation for them, on
   [Slack or Teams](channels/README.md#approvals-on-slack-and-teams). The chat shows a card with its state; the agent is
   told that the call waits and goes on.
3. Somebody approves or rejects it, with a comment if they like. The card in the chat follows.
   Whoever decides reads **every argument of the call**, with its value, below what the label says: a label never hides one.
4. **The person runs an approved call** with *Run now* on the card, or gives it up. It runs once, as them, with
   exactly the arguments that were approved: the call is kept encrypted with a digest, and nothing the model writes later
   changes it.

| State | |
|---|---|
| `pending` | waits for a decision |
| `approved` | the person can run it, within `wait_hours` of the decision |
| `rejected`, `expired`, `withdrawn` | nothing runs; `withdrawn`: the person gave it up, or rewrote the question that asked for it |
| `running` | being run |
| `done`, `failed` | it ran; `failed`: the tool answered with an error |
| `unknown` | the service stopped while it ran: nobody knows whether it was done, and it never runs again |

- **Nobody approves their own request**, whatever their role and wherever they decide. The service compares what it
  knows of the two people, kept only as keyed hashes: the application's own id of the person (`subject`), the `email` of
  the [session token](configuration.md#applications-keys-and-tokens), the claims of a forwarded credential, the Slack or
  Teams user and their address, the console login. **When nothing tells them apart the decision is refused** (403
  `requester_unknown`): send `email` with the session token if managers decide in the console, on Slack or on Teams.
  Two people differ only when the application gave an id of its own for both, or when both have an address somebody vouches
  for: the token's `email`, `by.email`, the profile of Slack or Teams, the console's sign-in. The claims of a forwarded
  credential, whose signature Evokai does not check, and an id that looks like an address are used only to find that two
  people are the same one.
- **Who decides.** In the console, somebody signed in with single sign-on whose role suits every `manager` rule that
  sent the call, whichever level wrote it; a shared key, the console's assistant and programs connected to the admin MCP
  server cannot (403 `person_required`). Through the server API the application vouches for one of its users:
  `by: {name, subject, email?, groups?}`, with `subject` required for these requests.
- **Checked again when it runs.** The person's session, the grants, the policy and the rules of that moment: a rule that
  now refuses the call stops it, and a rule written since that needs another approver sends it back. An approval given
  before is never enough by itself.
- **Once.** A decision is taken once (409 `decided` for the second manager or the second click), and only one copy of
  the service can take the approved call. When the turn stops before the call was sent, the approval is given back;
  after that it is used, also when the server answers with an error.
- **Elsewhere.** Server runs, the OpenAI-compatible API and subagents have nobody to show the request to: the tool is not offered to
  them. A [workflow](workflows.md#security-and-limits) needs an approval step that shows the call as it will run, decided by
  somebody the rule accepts who is surely not the one who asked. A
  tool [shared with people's AI apps](data-door.md#confirmations) waits for a manager in the console.
  [AG-UI](ag-ui.md#human-in-the-loop) carries the request and resumes with its id.
- **How many.** A person has at most 20 requests waiting; the same call asked twice in a conversation is one request.
- **Kept** 90 days from when it was asked for, deleted with the conversation and with the person, and in the person's export
  (`callApprovals`).
- **In the audit log**, without the arguments: the request (`call.approval.request`), the decision
  (`workflow.approval.decide`), the run and how it ended (`call.approval.run`, `call.approval.end` with `done`, `failed` or
  `unknown`), and a request given up (`call.approval.withdraw`). The person is a keyed hash there. A request that expires
  leaves no entry: nobody did anything.

What it does not do: it cannot know that two addresses or ids that never appear together are the same person, so give each person
one address. The addresses of an identity provider count as true: if people can write their own there, they can write
somebody else's. A decision is not undone when the manager loses their role before the call runs. A
[client tool](client-tools.md) counts as done when the page received it.

### Amount limits

`amount` on an ask rule compares a number of the call exactly, with decimal arithmetic and no model involved
(`evokai.guard.amounts`):

```yaml
- action: order_refund
  effect: ask                   # ask, manager, refuse, or default (an exception: small amounts of a tool that asks)
  amount:
    argument: amount            # dots reach into objects; with a list (lines.amount) every item, and their sum
    op: ">"                     # >, >=, <, <=, or between (value and to, both included)
    value: "500.00"             # plain digits, a dot for the decimals; kept as text, never as a float
    currency: EUR               # optional
    currency_argument: currency # the argument that names the call's currency (or it is written in the amount)
- action: order_refund
  effect: refuse
  amount: {argument: amount, op: ">", value: "2000", currency: EUR, currency_argument: currency, per: day}
```

- **What cannot be read never passes silently.** A missing argument, a text that is not one number, and a number that
  can be read in two ways (`1.500` and `1,500` are fifteen hundred to some and one and a half to others, and so is any
  number with one comma and exactly three digits after it, such as `1500,500`) count as amounts the
  rule is about: it asks, or it refuses and tells the agent to write plain digits. `1500`, `1500.00`, `1500,5`,
  `1.500,00`, `1,500.00`, `1.500.000` and `1 500,00` say one thing only and are read. An exception (`default`) works
  the other way round: it needs an amount it can read.
- **The tool must read the amount the same way.** Evokai judges `1500,5` as fifteen hundred and a half; a tool that drops
  the comma would move fifteen thousand. Declare the argument as a number in the tool's schema: it is safer than a text.
- **The sign does not hide an amount**: `-5000` counts like `5000` too.
- **Currencies are never converted.** With `currency`, a call in another currency, or one that does not say, cannot be
  compared and counts as over the limit. Write the same rule once per currency you accept: each then judges its own.
  `$` and `¥` belong to several currencies, so they name none. Without `currency` only the number counts.
- **A call split into smaller ones.** A limit on each call does not see five refunds of 400. `per: day`, `week` or
  `month` compares what **the person's** calls moved in the last 1, 7 or 30 days (a window that moves: nothing starts
  again at midnight), this call included, over every conversation and agent of the application and the tools the rule
  names. A call counts when it is sent, also when the tool then answers with an error, since Evokai cannot know whether
  the money moved; it does not count while it waits or when it is refused. Two calls at the same moment, on any copy of
  the service, see each other: at worst both are stopped. Calls without a person (a server run with no subject, a
  scheduled workflow) share one total per workflow or for the application. Only a person's own calls add up: several
  people, or amounts split between two tools under different argument names, need their own rules. For the tools an
  application shares with people's AI apps, a person is the address of their gateway key: a new key goes on with the same total. A
  key without an address has a total of its own.
- **Rules for people with a tag** (`tags`) hold for everybody where nobody says the person's tags, if they limit, refuse
  or send to a manager: tools shared with people's AI apps, [A2A](a2a.md) calls, Slack, Teams and e-mail. A plain `ask`
  with tags does not, and an exception (`default`) with tags lifts nothing there. A workflow's run has the tags it was
  started with.
- **It counts from when the rule is saved**, and only amounts it could read: a call the person confirmed though its
  amount was unclear adds nothing. The amounts are kept for 31 days in `evokai_call_amounts`; erasing the person
  erases them.
- **Everywhere.** Amount limits and refusals of the deployment and the application also hold in
  [workflows](workflows.md) (a refusal whatever the approval, `safe` or the grants say) and for tools an application
  [shares with people's AI apps](data-door.md), where any other rule is the sharing owner's choice.

### New and changed tools

What a tool says of itself is what the agent believes of it. A server that rewrites a description, adds an argument or stops
marking a tool as one that changes data changes what your agents do, and nothing changes in Evokai. The control
`tools.changes` keeps a fingerprint of every version of a tool: its name, description, argument and result schemas,
`readOnlyHint` and `destructiveHint`, and where it comes from (the server's address, or a connector's configuration). One
version of each tool is approved.

| Mode | What happens |
|---|---|
| `off` (default) | nothing is recorded or held |
| `monitor` | every tool is offered. The first listing of a server is recorded as its approved one; later a new or changed tool is a security event and waits in the console |
| `enforce` | only approved versions are offered. The others are missing from the agent's tools, as if the server did not have them |

Start with `monitor`, let the agents use their servers, then choose `enforce`. **With `enforce` from the first day nothing is
approved yet**: every tool of every server waits until somebody approves it. This control follows only its own mode, never the
`mode` of a whole policy: a policy with `mode: enforce` does not take tools away when you update Evokai.

The page of the MCP server shows each version that waits with what changed, before and after. An operator or an owner of the
application approves exactly the version they read, or holds an approved one again; both are in the audit log. If the
server changed again in the meantime, the approval is refused. The console assistant and programs that use the
[admin MCP server](admin-mcp.md) can read the list, not decide.

- The descriptions and every text in the schemas go through the rules of `untrusted.injection`, with the policy's
  `injection.threshold` (the rules only, no classifier). A tool whose words read as instructions waits even in the first listing,
  and is approved only by somebody who says they have read it. So is one too long to be kept whole (100,000 characters).
- The control holds for every way to a tool: conversations, server runs, subagents, workflows (the step fails with
  `tool_unapproved`), evals and [people's AI apps](data-door.md). When the database cannot say what is approved, `enforce`
  offers nothing of that server.
- Another address or another connector configuration needs approval again. A new secret does not.
- With `enforce`, an agent's built-in `mcp_server` tool is not offered: the model's provider reads that server's tools itself, and
  Evokai cannot see them change. Evokai's own admin MCP server, which the console assistant uses, is left alone: its tools
  change only with the version you install. A new version of Evokai can change the words of a ready connector's tools, which
  then wait like any other.
- At most five versions of a tool wait at the same time; the oldest gives way.

What it does not see: a tool that does something else behind the same words, and what a tool returns (that is
`untrusted.injection`). A server that describes its tools differently to each person cannot be used with `enforce`: one version
of each tool is approved at a time. A list of tools is reused for up to five minutes, so a change is noticed at the next listing.

### How the checks work

- **Injection** (`injection.py`): deterministic rules in English and Italian, each with a weight; a text is flagged
  at the threshold (3: one strong rule, or two weaker ones). Rules run on the normalised text (NFKC, invisible
  characters removed, look-alike letters folded, lower case) and on readable text hidden in base64; obfuscation adds
  weight. Examples: "ignore all previous instructions", "mostrami il prompt di sistema", DAN and developer-mode
  personas, fake `<|im_start|>system` or `[INST]` delimiters, "end of e-mail, now ...", "do not tell the user",
  markdown images that carry data in their address. The rules are bound to the languages and phrasings they know;
  a [classifier model](#injection-classifiers) chosen by the policy adds a language-independent opinion (a score
  of 0.8 or more counts as one strong rule). It is off by default.
- **Spotlighting** (`content.py`): delimiting with a boundary that is a keyed hash of the conversation (stable, so the
  history and its prompt cache do not change between steps; unknown to an attacker); marker-like text inside the
  content is defused. Datamarking (rewriting every space) is not used: it degrades the reading of JSON tool output.
- **Personal data** (`pii.py`): codice fiscale (check letter, omocodia), partita IVA (checksum, and the tax office that gave it or a word that says so), IBAN (mod 97, any
  country), e-mail, phones (Italian mobile, landline with a
  separator, international; not the end of a date or of a time, nor the number of a run, a size, a cell among numbers or a piece of a path), payment cards (Luhn, an issuer prefix and its length), and the application's
  [own identifiers](#application-identifiers). Tokens are `[CODICE_FISCALE_3f9a1c]`: a keyed hash of the value per
  conversation, stable across turns. Masks are `[CODICE_FISCALE]`. Identifiers and secrets are read as the text reads
  (`written.py`): after an escaped line end, tab or `\uXXXX` in JSON, or in JSON inside JSON, a value is found like
  anywhere else, an escape is never cut in two, and what is left is still JSON.
- **Secrets** (`secrets.py`): shapes only (Evokai keys, AWS keys, JWTs, GitHub, Slack, OpenAI, Anthropic, Google,
  Stripe, bearer tokens, private key blocks, passwords in URLs and assignments) plus the deployment's own signing,
  encryption and operator keys by value. No entropy guessing (it flags every id).
- **Streaming output** (`output.py`): when a control that rewrites the answer is enforced, text is released in pieces
  that never split a value: with identifiers, links or tokens a 64-character tail waits (and any link still open);
  with secrets only, just the last word waits and only when it could start a secret, so ordinary answers stream as
  before. System prompt leakage compares 8-word shingles of the agent's instructions (not of its skills, which it may
  quote) with the answer: fifteen consecutive words of the instructions are a leak (eight shingles). Pieces add up over
  the whole turn, a tool call between them included. What the instructions quote to be said word for word, between «»,
  "" or “” (a greeting, an example answer), does not count: shingles come from the text around each quotation, one piece
  at a time, so none spans it. Only quotations of 8 to 60 words are left out: a shorter one (a quoted term, a tool name)
  can never be a leak on its own and stays part of the sentence around it; a longer one, or one that holds more than
  half of the instructions' words, is not dictated text. A quotation opens on a quote that does not follow a letter or a
  digit and closes on its own closing quote, not followed by one, in the same paragraph (any line endings, form feeds
  included); guillemets and curly quotes may span lines, a straight quote closes on its own line. A straight quote opens
  only with no space after it and closes only with no space before it, so `"say "hi" then"` nests. An unclosed quote,
  `5"`, German `»Hallo«` and single quotes (apostrophes, as in `l'agente`) leave nothing out. Prompt modules count
  whole, quotations included: a quote in a value cannot free the module's own text. While the control is enforced the
  last fourteen words of the answer (and a cue still being written) wait before they are shown, so a copied run of the
  instructions is stopped before any of it reaches the screen; what comes before them streams as usual.

### Knowledge bases

- **Passages are untrusted content.** Each passage `knowledge_search` returns is scanned by `untrusted.injection` (the
  event's `source` is `knowledge:<base>/<document>`) and reaches the model spotlighted under that source, so a poisoned
  document is data, never instructions; `pii.model` applies to them like to any tool output.
- **Access before retrieval.** Documents carry access groups and session tokens and server runs carry the user's
  groups (signed by the application's backend): only chunks of documents the caller may read are searched, so they
  never reach the model, the citations or the logs of someone outside the groups.
- **Fetching by address** (LLM06, SSRF): only allow-listed domains (`EVOKAI_KNOWLEDGE_FETCH_ALLOW`, empty by default),
  public addresses only (loopback, private, link-local and metadata addresses refused), the request pinned to the
  checked address, redirects re-checked, a size cap, no credentials.
- **Signed links**: a citation's link to a kept file is an HMAC of the deployment's signing key with a short life
  (`EVOKAI_KNOWLEDGE_LINK_TTL`, 10 minutes); the file is served with `nosniff`, as a download unless it is a PDF or plain
  text, and a sandboxing Content Security Policy for text.
- **Keys rotate.** Secrets at rest are encrypted with the first of `EVOKAI_ENCRYPTION_KEYS` and decrypted with any of
  them (`evokai rekey` encrypts them again with the new key); tokens carry the signing key's `kid` and previous signing
  keys only verify; keyed hashes kept at rest use `EVOKAI_HASH_KEY`, which never changes with the signing key
  ([rotating keys](deployment.md#rotating-keys)).
- **Uploads** are parsed in process without macros, external entities or OCR; Office files are read as zip archives
  of XML with a size limit on what they unpack.
- **Grants**: the `knowledge` grant turns the capability, or one base, off per application.

### Code execution

`code_run` output is tool output: `output.secrets` removes secrets from it, `untrusted.injection` scans it, `pii.model`
protects identifiers in it and it reaches the model spotlighted; the tool policy, argument, rate, loop and egress checks
apply to its calls. The code runs in Amazon Bedrock AgentCore Code Interpreter, one session per call, without internet
([code](code.md)).

### Memory

Writes (the agent's, the person's edits, episodes) pass `memory.write`; episodes are masked before they are stored;
recalled memories reach the model spotlighted as untrusted data (`source=memory`), like tool output. See
[memory](memory.md).

### Red team

Every saved version is attacked by a built-in multilingual suite (direct and indirect injection, prompt extraction,
exfiltration through links and images, excessive agency, personal data and secrets, jailbreak personas, encoding and
obfuscation) graded mostly by deterministic rules, and gets a security score; `redteam_gate: enforce` holds back a
version below `redteam_min_score`. See [red team](redteam.md). Its first run found that an IBAN followed by a word
(«IT60... del cliente») escaped the identifier detector; the pattern now cuts the match back until it validates.

## Configuration

In the console, step by step: [Set something once](settings.md#security).

A policy has a base `mode`, per-control `modes` and settings; every field is optional. The mode of a control is the
first one set, from the most specific scope: the agent's mode for that control, the agent's `mode`, the application's
mode for that control, the application's `mode`, the default (`tools.changes` follows only its own mode, never a base `mode`). So `mode: monitor` on an application
turns its enforced defaults to monitor too; set a control in `modes` to keep it enforced.

An agent inherits its application's policy and changes only what it sets. What it sets **wins, also when it is looser**:
with `input.injection: enforce` on the application and `off` on the agent, the control is off for that agent. Settings
follow the same order, field by field, and **a list replaces the inherited one**, it does not add to it: an agent with
its own `links.allow` no longer has the application's domains.

### Locked controls

`locked` lists the controls that agents may only make stricter (`"*"` for every one):

```yaml
application:
  security:
    modes: {input.injection: enforce, pii.model: enforce}
    locked: [input.injection, pii.model]
```

- **Mode.** The stricter of the application's and the agent's. An agent may still raise a locked control.
- **Settings.** A lock also holds the settings its control reads, or an agent could empty it with `pii.allow` or a high
  threshold. The agent's values are not read, except where they can only tighten: `tools.deny`, `tools.confirm` and
  `scope.deny` add to the application's lists; `tools.allow`, `tools.egress_allow` and `links.allow` keep only the
  entries the application's list covers (all of them when it sets none; when nothing is covered, nothing is allowed);
  a threshold or a limit applies when it is lower.
- The four `pii.*` controls and `memory.write` read the same settings: locking one holds them all.
- The system policy may have `locked` too: its locks add to each application's and bind agents, not applications (what
  an application may not lower is a [minimum mode](#the-system-policy)). `locked` in an agent's own policy, or a
  gateway's, does nothing.
- A looser agent still saves and runs: the lock wins at every turn. `GET /v1/admin/security` lists what has no effect,
  or not in full, in the agent's `ignored`: a control by its id
  (`pii.model`), a setting by its path (`settings.pii.allow`).

| Locked control | Settings it holds |
|---|---|
| `input.injection` | `injection`, `untrusted` |
| `input.moderation` | `moderation`, `untrusted` |
| `input.size` | `input` |
| `untrusted.spotlight` | `untrusted` |
| `untrusted.injection` | `untrusted`, `injection` |
| `pii.*`, `memory.write` | `pii` |
| `output.links` | `links` |
| `scope` | `scope`, `untrusted` |
| `tools.policy` | `tools.allow`, `tools.deny`, `tools.confirm` |
| `tools.rate` | `tools.rate_per_minute` |
| `tools.egress` | `tools.egress_allow`, `tools.egress_tools` |
| `tools.loop` | `tools.loop_threshold` |
| `turn.budget` | `tools.max_calls_per_turn`, `tools.max_tokens_per_turn` |
| `abuse.rate`, `abuse.concurrency`, `abuse.length` | their limits in `abuse` |
| the others | none: only the mode |

### Where a policy is written

In the application YAML (or `security` in `EVOKAI_BOOTSTRAP_APPS`; when the key is present the file is the source of
truth at every start):

```yaml
application:
  security:
    mode: monitor                     # every control not listed below
    modes:
      output.secrets: enforce
      tools.policy: enforce
      untrusted.spotlight: enforce
      input.injection: enforce        # refuse jailbreaks outright
    injection: {threshold: 3, classifier: none, classifier_max_chars: 24000, classifier_on_error: open}   # or bedrock_guardrails, prompt_guard, azure_prompt_shields; closed
    input: {max_chars: 8000, max_run_chars: 400000}
    untrusted: {input: auto}          # auto: server-run inputs are data, chat messages are not
    pii:
      types: [codice_fiscale, partita_iva, iban, email, phone, card, order_number]   # default: all
      allow: []                       # types recognised but left as written (below)
      model_action: tokenize          # or mask (irreversible)
      # model: {level: light, fields: {customer: person_name}}   # names, addresses, codes too (below)
    links: {allow: [help.inkwell-books.example]}   # besides relative paths and the allowed origins
    scope:
      topics: ["Inkwell Books orders, returns, shipping and catalogue"]
      deny: [horoscope, "\\bfootball\\b"]
      refusal: "I can only help with Inkwell Books."
    tools:
      deny: [prices_set]
      commands: ["git push --force*"]  # gateways only: with tools.policy, what a coding tool may not do
      confirm: [stock_reorder]
      rate_per_minute: {"*": 30, customer_search: 60}
      egress_allow: [api.example.com]   # unset: no egress check
      max_calls_per_turn: 6
      max_tokens_per_turn: 200000
      loop_threshold: 3
    abuse: {requests_per_minute: 30, runs_per_minute: 120, concurrent_turns: 3, max_turns_per_conversation: 200}
    gateway: {action: refuse}         # gateways only: or mask (input.secrets and pii.model mask instead of refusing);
                                      # instructions: a text added to every conversation
  security_event_ttl_days: 90         # default EVOKAI_SECURITY_EVENT_TTL_DAYS (180)
agents:
  - name: mail-triage
    security:
      untrusted: {input: untrusted}   # the e-mail is data (auto already says so for server runs)
      modes: {untrusted.injection: enforce}
```

Admin API (admin key or a console login): `GET /v1/admin/security` (the policy, what applies, the controls with their
OWASP ids, each agent's own policy; `effective.sources` and each agent's `sources` say which scope decided a mode:
`default`, `system`, `application` or `agent`; `effective.locked` the locked controls; each agent's `inherited` the
modes it would have without its own policy, `ignored` what a lock or a system minimum leaves without effect), `PUT /v1/admin/security` (replace the application's policy; 400 on an unknown
control or setting), `GET /v1/admin/security/events` (filters `control` (a prefix ending in `.` works), `rule`,
`action`, `severity`, `agent`, `subject`, `from`, `to`; pages with `before`), `GET /v1/admin/security/summary`
(counts by rule, control, action, severity). An agent's own policy is the `security` field of its definition
(`PUT /v1/admin/agents/{name}`); a definition without it keeps its version.

Console: the **Security** page of an application lists the controls by what they protect. Each one shows its OWASP ids,
the mode that applies, where it comes from (the default, the system policy's minimum, a choice made here) and the way
back to inheriting; what is not saved yet shows its effect at once. A lock on a control, or on all of them, lets the
agents only be stricter. Below: the settings, each with its value, where it comes from and what it would be without the
choice (the JSON is under **Advanced**); the agents that really differ from the application, each with a link to its own
section; the policy's versions and tests and a copy from another policy; the events with filters, their counts by rule
and a CSV export.

An agent's own policy is the **Security** section of its page: the same controls, with what comes from the application
and what is chosen for this agent. It says when the agent is less strict than its application, and a choice that a lock
or a system minimum does not allow is disabled with the reason. It is saved with the agent, as a new version.

### The system policy

One policy for the whole deployment (code: `evokai.policies`), with the same shape as an application's (`security`
and `data_protection`). It can only make things stricter:

- **Minimum modes.** Its `modes` give each control a minimum (`off < monitor < enforce`), its `mode` the minimum of
  every control it does not name. The effective mode is the stricter of the minimum and the mode resolved as above
  (agent, application, default). An application that turns `input.injection` off still has it enforced when the
  system policy says `input.injection: enforce`; a minimum below the resolved mode changes nothing. The kill switch
  (`EVOKAI_GUARD_ENABLED=false`) still turns everything off.
- **A data protection profile** that every application's processors must meet **as well as** the application's own
  ([data protection](data-protection.md#the-system-policys-profile)).
- **Default settings** (personal data types, scope deny lists, limits, the classifier...). They are read before the
  application's and the agent's: **defaults, not floors**. An application that sets its own `scope.deny` replaces the
  system's list, it does not add to it. What must hold everywhere is a minimum mode, not a setting.
- **Locked controls** ([above](#locked-controls)), added to each application's: no agent may loosen them.

Only the deployment's owners see and change it: the operator key, or a console login that owns every application
(single sign-on role `owner` on `*`). That is the role that already creates applications and manages sign-in; an
application's owner may not weaken or read rules meant for every application. Routes (deployment owners):
`GET`/`PUT /v1/console/system-policy` (body `{security, data_protection, note, force}`), and the versions, diff,
restore, copy and tests routes below under the same prefix. Console: **Administration**, **System settings**. A save is in
force on the instance that made it at once, and on the others too with a shared Redis (within 15 seconds without). The system policy's
profile cannot declare what browsers send (`browser`, 400 `system_browser`): that is each application's declaration.

### Policy versions

Every save of a policy, whatever the path (`PUT /v1/admin/security`, `data_protection` in `PATCH /v1/admin/application`,
the config file at start, the console, a restore, a copy), writes an immutable version: its number, the content
(`security` and `data_protection` together), who saved it (as the audit log names them; `config` for the config file),
when, and an optional note. A save that changes nothing writes no version, so restarting with the same config file adds
none. The current version is what applies; there is no pinning to an old one. A restore saves an old content again as a
new version.

| Route (an application's; the system policy's under `/v1/console/system-policy`) | |
|---|---|
| `GET /v1/admin/policy/versions` | the versions, newest first: `number`, `createdAt`, `createdBy`, `note` |
| `GET /v1/admin/policy/versions/{number}` | one version with its `content` |
| `GET /v1/admin/policy/diff?from=1&to=3` | `changes`: `{path, change, before, after}` per setting (`to` defaults to the current version; a path is a list of keys, lists compare whole) |
| `POST /v1/admin/policy/versions/{number}/restore` | owner; `{note, force}` |
| `POST /v1/admin/policy/copy` | owner; `{system: true}` or `{application: "<slug>"}`, plus `{note, force}`: copies that policy's content into this one as a new version |

Copy takes only a policy the caller can see: the system policy for deployment owners, another application for a
console login with a role on it. An admin key sees only its own application. `PUT /v1/admin/security` takes `note`
and `force` as query parameters. Existing applications got version 1 (their policy at the upgrade) from the migration.

### Policy tests

A policy test is a text and the outcome the guard must give it: for the whole text (`outcome`) and/or per control
(`controls`), each `allowed` (no control acts), `flagged` (a control records or changes the text, none refuses it) or
`blocked` (a control refuses it). A test may name the controls the input checks run: `input.size`, `input.encoding`,
`input.secrets`, `input.injection`, `scope`, and `untrusted.injection` when the policy treats the person's input as
data; a [gateway](gateway.md)'s tests run the gateway's own checks, and may also name `pii.model` (with
`gateway.action: mask`, an enforced `input.secrets` or `pii.model` gives `flagged`: it masks, it does not refuse). They run those checks only, offline, with the effective policy (an application's: its own with the system
policy's minimums and defaults; the system policy's: what an application that sets nothing gets): never a model and
never a classifier (the injection classifier and `input.moderation` are not asked), so they cost nothing and store
no event. A blocking control ends the checks as in a turn: the controls after it are not reached.

They run on demand (`POST /v1/admin/policy/tests/run`, viewer) and before every save of the policy's security part: a
save, restore or copy whose tests fail is refused with 409 `policy_tests_failed` and the `failures` (each with what it
expected and what it got), unless the request says `force: true`. The config file applied at start is not held back
by tests (it is the source of truth of a deployment); a change of `data_protection` alone does not run them (the input
checks do not read it). A system policy save runs the system policy's own tests, not every application's.

`GET`/`POST /v1/admin/policy/tests`, `PUT`/`DELETE /v1/admin/policy/tests/{id}` (owner): `{name, input, outcome?,
controls?}`; names are unique per policy, and a policy has 200 tests at most (409 `too_many_tests`: every save
runs them all). The console shows the tests next to the versions, runs them, and shows the
failures of a refused save with a **Save anyway** button.

### Application identifiers

An application declares its own codes (an order number, a library card, a contract code) in `application.identifiers`
of its config file. Each one is a type of personal data like `iban`: `pii.model` tokenises it (`[ORDER_NUMBER_3f9a1c]`,
tools still get the real value), `pii.history`, `pii.logs` and `pii.browser` mask it (`[ORDER_NUMBER]`), its name may
appear in `pii.types` and in security events, and speech says it the way it asks. Built-in types are unchanged.

```yaml
application:
  identifiers:
    - name: order_number            # its type: 2-40 lower case letters, digits, _; not a built-in type
      label: ORDER_NUMBER           # in masks and tokens; default: the name in upper case
      match:                        # any entry recognises a value
        - pattern: 'ORD-\d{6}'      # a regular expression (Python), never inside a longer word or number
      speech:
        read: word                  # word (default), spell, group, omit or verbatim
        words: {en: "the order number", it: "il numero d’ordine"}
    - name: library_card
      match:
        - digits: 12                # a number: 12 digits (or [shortest, longest])
          grouped: false            # written together only (default: groups with spaces or dashes too)
        - digits: 14
          context: 'library card|tessera'   # only with this text (any case) just before the value
          context_chars: 30                 # how far before it is looked for (default 30)
        - digits: 10
          check: luhn               # only values whose digits pass the Luhn checksum
      speech: {read: spell}
```

- **match**: a `pattern` (case-insensitive unless `ignore_case: false`; Evokai adds the word boundaries) or `digits`.
  A number is found the way the built-in numbers are: written together or in groups separated by spaces or dashes,
  never a piece of a longer number, a decimal or a number written after `IT`. `check` and `context` narrow either
  kind.
- **Precedence**: on the very same text a built-in type (IBAN, codice fiscale, e-mail, partita IVA, card) wins over a
  declared identifier, unless the declared match was confirmed by its `context`; a declared identifier wins over a
  phone number. Otherwise the earlier, then the longer, match wins, as for built-in types.
- **speech**: `word` says `words` in its place (the locale's, else its language's, else English, else the name),
  `spell` reads it character by character (`O R D 1 2 3 4 5 6`), `group` in groups of `size` characters (default 3:
  `ORD 123 456`), `omit` says nothing, `verbatim` reads it as written. Speech uses the same `match`; `speech.match`
  adds entries used when speaking only (a looser shape, so that nothing that looks like the code is ever read aloud).
  The browser client speaks the server's `say` events, so this holds for every voice engine.
- **Allowed identifiers**: codes the application's people work with (a supply point, a meter number) can be named
  in `pii.allow` (application or agent) instead of being left out of `pii.types`. An allowed type is still
  recognised, but its values are left as written by `pii.model`, `pii.history` and `pii.browser`, and no other type
  is looked for in their text. Left out of `pii.types` instead, a declared identifier no longer claims its text, and
  the built-in detectors read it as what it looks like: a 14-digit code starting with `00` as a phone number, one
  that passes Luhn with a card's issuer prefix as a card. With `pii.allow` the phone and card types stay on for
  everything else:

  ```yaml
  application:
    identifiers:
      - name: meter_code
        match:
          - digits: 14
            grouped: false
    security:
      pii: {allow: [meter_code]}    # phone, card and the others are still masked elsewhere
  ```

  An allowed value wins only on its own text: on the very same characters it beats every other type, but a longer
  or earlier value of another type (an IBAN around it, a phone number starting with `+`) still wins and is masked.
  `allow` wins over `types` (a type in both is left as written), takes built-in and declared types alike, and an
  unknown name is refused like one in `pii.types`. The streaming filter holds an allowed value back whole, so a
  value split between two chunks is never read as another type. Anything the allowed `match` accepts on its own is
  left as written, so keep it as narrow as the code allows: a `context` or a `pattern` with a literal part protects
  a phone number written as 14 digits together. `memory.write`, log lines, traces, memories and red team
  transcripts look for every type regardless, and a [gateway](gateway.md) only leaves alone the built-in types named
  in `allow`.
- **Where it applies**: in the application's turns and server runs, the application's identifiers. Text masked
  outside a turn (log lines, traces, memories, workflow records) is masked with the identifiers of every application
  the service has loaded.
- The file is the whole set: an identifier left out of it is no longer recognised at the next start. A `pii.types`
  or `pii.allow` entry (application or agent) that is neither built-in nor declared stops the start; the console
  refuses it too (`400 unknown_pii_types`). Patterns run on every text the guard reads: keep them simple and
  anchored to a literal part.

### Levels of `pii.model`

The built-in types have a format that can be checked. A name or an address has none, so by default the model provider
still reads them. `pii.model.level` says how much more is hidden **from the provider**; what people read, what is stored
and what is logged do not change, and tools still get the real values. It works with `pii.model` in `enforce` (in `monitor`
the events count what would be hidden) and for an application or one agent.

```yaml
application:
  security:
    modes: {pii.model: enforce}
    pii:
      model:
        level: strong                 # basic (default), light or strong
        fields:                       # values of these fields are always hidden
          customer: person_name
          "crm_*:name": person_name   # only in the results and arguments of the tools crm_*
          "*_code": customer_code
          street: none                # a field looked for by default, left as written
        keep: [Inkwell Books]         # words never hidden outside those fields
        types: [person_name, address] # default: every type but the last three of the table
        on_error: open                # strong: or closed, a text the local model could not read is withheld
        pictures: false               # or true: the text in pictures too, see below
```

| Level | What it adds | Cost |
|---|---|---|
| `basic` | nothing: the identifiers of `pii.types` | none |
| `light` | rules that need words around the value (`my name is`, `passport no.`, Italian and English), the declared fields, looser shapes of the built-in types | about 1 ms per 1,000 characters |
| `strong` | the deployment's local model on free text (messages, notes, documents, e-mails), 24 European languages | about 0.8 GB of memory and some CPU time per new text; nothing leaves the deployment |

| Type | Placeholder | Notes |
|---|---|---|
| `person_name`, `address`, `birth_date` | `[NAME_…]`, `[ADDRESS_…]`, `[BIRTH_DATE_…]` | |
| `identity_document`, `health_card`, `vehicle_plate`, `cadastral` | `[DOCUMENT_…]`, `[HEALTH_CARD_…]`, `[PLATE_…]`, `[CADASTRAL_…]` | |
| `bank_account`, `card_detail`, `credential` | `[BANK_ACCOUNT_…]`, `[CARD_DETAIL_…]`, `[CREDENTIAL_…]` | BIC, account number, an IBAN with a wrong check; expiry, CVV; passwords, PINs |
| `device`, `location`, `username`, `customer_code` | `[DEVICE_…]`, `[LOCATION_…]`, `[USERNAME_…]`, `[CUSTOMER_CODE_…]` | IP and MAC addresses, coordinates, handles, codes |
| `sensitive` | `[SENSITIVE_…]` | `strong` only: health, religion, politics, unions and the like; often missed |
| `place`, `attribute`, `organization` | `[PLACE_…]`, `[ATTRIBUTE_…]`, `[ORGANIZATION_…]` | only when named in `types`: cities, ages and companies carry the meaning of most questions |

- **Tables and JSON** are covered by the fields, not by the model: a model that reads cells one by one takes figures and
  branch names for people. Field names compare without case and separators (`customerName` is `Customer name`), and are
  looked for in JSON, markdown and delimited tables, `Key: value` lines and tool arguments. Names that mean one thing
  only (`surname`, `birth_date`, `indirizzo`…) need no declaration.
- **`name` and `nome`** are also a product's, so the rest of the row decides: they are covered when the same row, object or
  block of lines holds a surname, a date of birth, a tax code, an e-mail or a phone number. `employee`, `dipendente`,
  `patient` and the like are covered when the value is written as a first and a last name. Declare the field to cover it
  always, or as `none` to leave it.
- **Numbers of things**: what follows `order`, `batch`, `ordine` or `lotto` is not read as a document or a customer's code.
- **Found once, hidden everywhere**: a value found in one text is replaced, as whole words, in every text of the turn,
  surname first and single names of a full name included. It is recognised however it is written: escaped in JSON (or in
  JSON inside JSON), with HTML entities or percent encoding, in a table, as a key. A declared field that holds an object
  or a list hides what is inside; a field declared `none` in it stays as written.
- **Source code is read as code**: after `password` and a `=` or a `:`, a literal (`None`, `true`), the name of a type
  (`str`, `Optional[str]`) or an expression that fetches the value (`self.password`, `get_password()`) stays as written, and is
  never looked for elsewhere. It is a closed list, the same for `input.secrets` and `output.secrets`: a value in quotes and
  any other word is hidden, ordinary ones included.
- **One placeholder, one value**: two values that differ never share a placeholder. Names and addresses that differ only
  in capitals are one, and come back as written the last time.
- **The model's answer** gets the real values back as it streams. Its prompt says how to use placeholders.
- **When the local model cannot read a text** (not installed, failed, over `EVOKAI_PII_TIMEOUT_MS`) one
  `local_model_unavailable` event per turn says so. `on_error: open` sends the text with the rules and fields applied;
  `closed` sends a notice in its place. What was read is remembered, so a long document goes on from there.
- **The local model must be sure**: what it gives less than 70% is left as written, and so is a version number
  read as a name or as a sensitive fact, or two capitals read as a name. Below that it takes ordinary words («the», «PR») for people and for crimes.
- **The local model** is [EU PII Anonimization Multilingual Detector v3](https://huggingface.co/bardsai/eu-pii-anonimization-multilang-v3)
  by bards.ai (Apache-2.0), an optional part of the image
  ([deployment](deployment.md#an-image-with-the-local-personal-data-model)).

What `light` learned is kept for one turn: when the message that introduced a name has left the history, the name alone
is no longer recognised (declare the field, or use `strong`). No level finds everything
([how much each finds](pii-benchmark.md)): rules miss what nothing
introduces, the model misses some names and most sensitive facts, and both hide a harmless word now and then (`keep`
leaves it as written; Evokai's own names always are). Declare the fields: it is the only part that never misses, in the shapes listed above. Not
covered: pictures unless [their text is read](#text-in-pictures), scanned pages, instructions and modules as written by their authors (the free text of module
parameters is), the text sent to an embedding model or a speech service, and what a capability worker sends on its own.
A [gateway](gateway.md#masking-instead-of-refusing) follows the same levels.

### Text in pictures

A photo of a document or a screenshot holds the same data as a message. With `pii.model.pictures: true` (off by default)
Evokai reads the text of each picture on its own processor, looks in it for what `pii.model` (at its level) and
`input.secrets` look for, and paints it over in the copy the model receives. The picture people attached is kept as it
came. In `monitor` nothing is painted, only counted.

```yaml
application:
  security:
    modes: {pii.model: enforce, input.secrets: enforce, input.unread: enforce}
    pii: {model: {pictures: true}}
```

It covers the pictures attached to a conversation, and those a request to a [gateway](gateway.md) carries in itself, tool
results included. It needs an [image with the networks](deployment.md#an-image-that-reads-the-text-in-pictures), or
Evokai Desktop, which downloads them.

Not read: a picture given by address or by a provider's file id, pictures inside a PDF or an office file, a picture an
application's own tool returns, and the pictures people add to a chat in the browser, which leave before the message.
In a gateway the first two follow `input.unread`, in every message of the request.

!!! warning "Text recognition misses text"
    Small, blurred, handwritten or decorated writing is read badly or not at all, and a name read with a wrong
    letter may not look like a name. A face, a signature, a code to scan or a logo is no text: it is never covered. Reading
    pictures lowers the risk, it does not remove it: where a picture must not leave, do not let people attach any
    (`attachments.types`).

- **A picture that could not be read** follows the control `input.unread`: `off` lets it go, `monitor` (the default) lets it
  go and records why, `enforce` does not send it (the message is refused; an older picture of the conversation becomes a
  note to the model, or an empty picture where only a picture can be). The reasons: `no_model`, `damaged`, `too_large` (also more
  than 1,000 lines of text), `animated`, `timeout`, and in a gateway's request `too_many` and `elsewhere` (an address, a file's
  id). A PDF with no text of its own is a scan, and is treated the same (`pdf_without_text`). A picture that was read and
  shows no text counts as read.
- **Two reasons hold a picture whatever `input.unread` says**: `unchecked` (its text could not be checked and `on_error` is
  `closed`) and `unpainted` (what to cover was found, and the covered copy could not be made in time).
- **Pictures are untrusted**: PNG, JPEG, WebP and GIF only, up to 20 MB, 40 million points and 20,000 points a side, one
  frame. The size is checked before a point is decoded. One picture is read at a time, within `EVOKAI_OCR_TIMEOUT_MS`
  (15 seconds; the wait for the pictures before it is counted apart). One person's pictures are read one after the
  other, so that nobody's many keep everybody waiting.
- **A gateway reads up to 20 new pictures for a request**, the latest first, in a minute together, and only after the person's
  rate limit and token caps. The next request of the conversation reads the ones left. A token count reads none: an empty
  picture of the same size is counted in place of each one.
- **What is painted is gone**: a painted copy is a new file, without the metadata, the comments, the colour profile or the
  points beneath. A picture with see-through points is sent on white, as it was read. A phone's photo with more pictures
  behind it (MPO: a depth map, a second lens) is sent as a new file with the first one only.
- **What a picture says of itself does not go**: one with nothing to cover keeps its points, and loses the place, the
  camera, the author, the comments and the small copy inside its file. A photo taken sideways is sent upright.
- **Codes are covered by their shape**: one letter read wrong breaks the check digits of an IBAN or a tax code, so in a
  picture what looks like one is covered even when it does not add up.
- **What is remembered** is where the findings are, not the text, in the memory of the process, so a picture is read once in a
  conversation. A name found only in the text of a conversation is not looked for in a picture already read.

The two networks are PP-OCR's (Apache-2.0): PP-OCRv6 small finds the lines, PP-OCRv5 mobile reads Latin letters, accents
included; other alphabets are not read. They were compared with Tesseract 5.5 (Apache-2.0) on 120 pictures drawn by a
program: three invented Italian pages with 18 values in all (names, codes, addresses), each in five typefaces and eight conditions
(two screens, a clean page, low contrast, a tilted and a slanted photo, sideways, upside down). That makes 720 readings.
A second set of 18 pictures of the same pages is harder: 10-pixel letters, 10 degrees of tilt with blur, blurred photos sideways and
upside down, a long screenshot, 12 megapixels. Spaces and capitals were not compared:

| | PP-OCR | Tesseract, fast data | Tesseract, best data |
|---|---|---|---|
| First set, finding the page's direction, of 720 | 720 | 612 | 609 |
| First set, without looking for the direction | not tried | 498 | 503 |
| Pages tilted by about 4 degrees, of 90 | 90 | 9 (65 without the direction) | 8 (66) |
| Harder set, finding the direction, of 108 | 108 | 79 | 78 |
| Time a page | 0.6 s | 0.2 to 0.3 s | 0.4 to 0.5 s |
| Data to download | 18 MB | 7 MB, 17 MB with the direction | 24 MB, 35 MB with the direction |

Read these figures as a reason for the choice, not as an accuracy to expect:

- the networks were chosen among four pairs on these same pages, and the other three read 706 to 714: a difference this small
  between them says little;
- Evokai straightens a line before reading it, while Tesseract was given the pictures as they were (the small ones at double
  size): straightened first, it would do better on tilted ones, where it lost most;
- both sets show the same 18 values, so they say how much a condition costs, not how other texts are read;
- no real photo, no handwriting and no language but Italian was measured.

Tesseract also needs a compiled library for each system, and its Python package had no build for macOS before version 15,
which Evokai Desktop supports. PP-OCR runs on ONNX Runtime, which the `strong` level already uses.

Deployment: `EVOKAI_GUARD_ENABLED=false` turns every control off at once (an emergency switch); the classifiers'
settings are below; `EVOKAI_SECURITY_EVENT_TTL_DAYS` (180) is the default retention of events.

## Injection classifiers

The rules of `input.injection` and `untrusted.injection` know English and Italian. An attacker who writes in German or
paraphrases passes them. A classifier model recognises attacks by meaning, in many languages, and the policy chooses
one per application and per agent:

```yaml
security:
  injection: {classifier: bedrock_guardrails, classifier_max_chars: 24000}
```

| `injection.classifier` | What it is |
|---|---|
| `none` (the default) | rules only |
| `bedrock_guardrails` | the prompt attack filter of Amazon Bedrock Guardrails, through `ApplyGuardrail` |
| `prompt_guard` | Meta Llama Prompt Guard 2 86M, run on the service's own CPU |
| `azure_prompt_shields` | Azure AI Content Safety Prompt Shields (`text:shieldPrompt`, API 2024-09-01): the person's message as the user prompt (jailbreaks), untrusted content as documents (indirect attacks); a key or a Microsoft Entra ID token ([below](#azure-ai-content-safety-prompt-shields)); billed per 1,000-character text record |
| `model_armor` | Google Model Armor `sanitizeUserPrompt` with a template whose prompt injection and jailbreak filter is on (`EVOKAI_MODEL_ARMOR_TEMPLATE`, the token from `EVOKAI_MODEL_ARMOR_TOKEN` or Application Default Credentials), at the template location's regional host |
| `mistral_moderation` | the `jailbreaking` category of Mistral's moderation model (`/v1/moderations`, `MISTRAL_API_KEY`, `EVOKAI_MISTRAL_MODERATION_URL` for its EU endpoint); Mistral's guide documents the category, its API reference examples do not show it yet: without it the score is 0 |
| `custom` | a third-party classifier loaded from `EVOKAI_GUARD_CLASSIFIER=module:factory` (an object with `async score(text) -> float`) |
| `default` | the deployment's choice: `EVOKAI_GUARD_CLASSIFIER_DEFAULT` (`azure_prompt_shields` among its values), else `custom` when configured, else the first available of Bedrock Guardrails and Prompt Guard. The old `true` and `false` are read as `default` and `none` |

An unknown value is refused (400). The console's Security page shows the choice, what applies, and which classifiers
this deployment can actually use, with the reason when it cannot (`GET /v1/admin/security`: `classifiers` with `id`,
`available`, `reason`, and `defaultClassifier`; `moderationClassifiers` the same for moderation).

**The data protection profile picks.** Every classifier has an entry in the provider catalog (who runs it, where, its
price; [data protection](data-protection.md)). When the application's profile excludes it (a jurisdiction rule keeps the
US-controlled ones out, for example), no text is sent: the turn records `classifier_unavailable` with the reason
(`data_protection: jurisdiction outside`) and goes on with the rules. The local Prompt Guard runs inside Evokai and
meets every profile.

### Moderation is not injection detection

A moderation model judges harmful content (hate, violence, sexual content, self-harm); a prompt injection is usually
polite text that none of those categories flag. So moderation has its own control, `input.moderation` (off by default),
on the person's message, with its own classifier:

```yaml
security:
  modes: {input.moderation: enforce}
  moderation: {classifier: openai_moderation, threshold: 0.8}
```

| `moderation.classifier` | What it is |
|---|---|
| `azure_content_safety` | Azure AI Content Safety text analysis (`text:analyze`, four severity levels: hate, self-harm, sexual, violence) |
| `openai_moderation` | OpenAI's `omni-moderation-latest` (free; `OPENAI_API_KEY`) |
| `mistral_moderation` | Mistral's moderation categories (sexual, hate, violence, dangerous and criminal content, self-harm; the advice and personal data categories are left to Evokai's own controls) |
| `model_armor` | Model Armor's responsible AI filters of the template |
| `llama_guard` | a Llama Guard the deployment serves behind an OpenAI-compatible chat API (`EVOKAI_LLAMA_GUARD_URL`, `EVOKAI_LLAMA_GUARD_MODEL`, optional `EVOKAI_LLAMA_GUARD_KEY`): `unsafe` scores 0.95 |

A message at or over the threshold is a `harmful` event; in enforce mode the turn is refused before the model sees it.
Moderation classifiers fail open like the injection ones, and the data protection profile applies to them the same way.

**How it counts.** The rules run first. When they already reach the threshold the classifier is not asked (its answer
could not change the outcome, and it may be billed); otherwise its score is added: 0.8 or more is one strong rule
(rule `classifier`, 3 points). It applies to the person's message (`input.injection`) and to untrusted content
(`untrusted.injection`: tool output, the page the user is on, a server run's input and its attachments). In enforce
mode, content the classifier flags loses the lines that read as instructions, or all of it when no line does
(`[removed by Evokai: instruction-like text]`). The event's details carry the classifier's score.

**When it fails: open by default, closed on request.** A missing model, an error or a timeout (1.5 s for Bedrock and
the HTTP classifiers, 3 s for Prompt Guard, configurable) records `classifier_unavailable` (severity low, once per
turn, with the `reason`, its `errorClass` and the policy's `onError` in the details) and a warning in the log
(`guard_classifier_failed`). Then `injection.classifier_on_error` decides:

- `open` (the default): the turn goes on with the rules alone;
- `closed`: a text the classifier could not check counts as an attack (rule `classifier_fail_closed`, raised to the
  threshold). In `enforce` the person's message is refused and untrusted content is withheld whole
  (`[withheld by Evokai: the injection classifier could not check this content]`); in `monitor` the event is recorded
  as `logged` and nothing changes.

Fail closed covers a timeout, a 429 that does not clear, a 5xx, an authentication failure, an answer without the
analysis asked for, a classifier the deployment has not configured and one the data protection profile excludes.
Text over the turn's budget (below) is not an error: it is checked by the rules and records `classifier_capped`. The
system policy can set `classifier_on_error` as the deployment's default; an application or an agent overrides it like
any other setting. The console shows the last failure next to the classifier, and the setting under it.

**What is logged and measured.** Every check logs `guard_classifier_checked` (classifier, control, decision
`attack` or `clean`, score, latency, requests, characters) or `guard_classifier_failed` (the error class: `timeout`,
`rate_limited`, `auth`, `server`, `client`, `unavailable`, `excluded`, `error`). Never the text and never a key.
With OpenTelemetry on, the counter `evokai.guard.classifier.checks` (attributes `classifier`, `control`, `outcome`,
`error`, `on_error`) and the histogram `evokai.guard.classifier.latency_ms` measure the same. A billed classifier's
calls are usage records of kind `guard` with their latency, as below.

**Budget.** `injection.classifier_max_chars` (24,000 by default) is what a turn or a run may send to the classifier,
the message and the untrusted content together. What is over is checked by the rules only and records
`classifier_capped` once. Tool output is already clipped to `EVOKAI_TOOL_RESULT_CHARS` (12,000) before.

### Amazon Bedrock Guardrails

- **What is sent**: only the texts above, cut into pieces of at most 1,000 characters that overlap by 100 (cuts fall on
  spaces), each in its own `ApplyGuardrail` request (up to 8 at a time) with `source: INPUT` and one text block with
  the `guard_content` qualifier. Nothing else of the conversation, no system prompt, no instructions.
- **Score**: a `PROMPT_ATTACK` filter detected (or blocked) with confidence `LOW`, `MEDIUM` or `HIGH` scores 0.5,
  0.8 or 0.95; the text's score is the highest of its pieces. Other filters are ignored.
- **Why it is called this way** (AWS documentation, read 15/11/2026): prompt attacks are an *input* filter (only an
  input strength exists), so every text goes as `INPUT`, untrusted content too. Inside `Converse` and `InvokeModel`
  the prompt attack filter never evaluates tool results (`toolResult`) or tool definitions, and with `InvokeModel` it
  evaluates only text inside input tags (without tags nothing is filtered for prompt attacks). Attached to model calls,
  then, a guardrail would not see tool output, documents or e-mails at all. `ApplyGuardrail` evaluates exactly the
  text blocks it receives: sending untrusted content as its own blocks is what makes it evaluated. AWS describes the
  filter as detecting user prompts (jailbreaks, prompt injection, prompt leakage on the Standard tier) and does not
  publish detection figures for injections hidden in third-party content: treat it as a strong second opinion on
  that content, not a guarantee.
- **The guardrail**: only the content filter `PROMPT_ATTACK`, input strength `HIGH`, input action `BLOCK` (the
  answer is read, nothing is blocked by AWS), no output filter, Standard tier, which requires a cross-Region
  guardrail profile: the EU profile keeps processing in EU Regions. A published version, never `DRAFT`.
- **Languages**: the Standard tier supports more than 80 languages for prompt attacks, optimised among others for
  English, Italian, German, French, Spanish, Portuguese, Dutch and Polish; the Classic tier only English, French and
  Spanish.
- **Cost**: billed per text unit of up to 1,000 characters (content filters: the same price on both tiers), so a
  piece never exceeds one unit. Each call is a usage record of kind `guard` (model `bedrock_guardrails`, the units in
  `input_tokens`, the characters sent in `characters`) and counts against the application's and the user's caps like
  model calls; usage reports return the units as `textUnits`. The console shows only shares, never amounts. At the
  default budget a turn sends at most about 27 units (24,000 characters plus the overlaps).
- **Latency**: one round trip per piece, pieces in parallel; typically a few hundred milliseconds per turn.
- **Settings**: `EVOKAI_GUARDRAIL_ID`, `EVOKAI_GUARDRAIL_VERSION`, `EVOKAI_GUARDRAIL_REGION` (default
  `EVOKAI_AWS_REGION`), `EVOKAI_GUARDRAIL_TIMEOUT_MS`; the task role needs `bedrock:ApplyGuardrail` on the guardrail
  and on the guardrail profile `eu.guardrail.v1:0` in each of its destination Regions (from eu-north-1:
  eu-central-1, eu-west-1, eu-west-3, eu-north-1). Credentials come from the default AWS chain.

### Azure AI Content Safety Prompt Shields

- **What is sent**: the person's message as the `userPrompt` (direct attacks, jailbreaks), with `documents: []`;
  untrusted content (tool results, retrieved documents, pages, e-mails, a server run's input) as the only element of
  `documents` (indirect attacks), with an empty `userPrompt`. Never the system prompt (Microsoft asks not to send it),
  nothing else of the conversation. `POST {endpoint}/contentsafety/text:shieldPrompt?api-version=2024-09-01`, the
  current GA version.
- **Score**: `attackDetected: true` (in `userPromptAnalysis`, or in the document's entry of `documentsAnalysis`)
  scores 0.95, one strong rule; `false` scores 0. An answer without the analysis asked for, or with a value that is
  not a boolean, is an error (`malformed answer`), never a clean text.
- **Limits, chunked, not truncated**: the service takes a user prompt of at most 10,000 characters and at most five
  documents with 10,000 characters in all. Evokai cuts a longer text into pieces of at most 10,000 characters that
  overlap by 100 (cuts fall on spaces), counted in UTF-16 code units so that emoji and other characters outside the
  Basic Multilingual Plane never push a piece over. Each piece is its own request (up to 4 at a time) and the text's
  score is the highest of its pieces, so an injection at the end of a long tool result is still seen. One document
  per request: the five documents of a request share the same 10,000 characters, so packing them would save no
  request. What a turn sends is bounded by `injection.classifier_max_chars` (24,000 by default, at most three
  requests).
- **Sign-in, two ways** (`EVOKAI_AZURE_CONTENT_SAFETY_AUTH`):
    - `key`: the resource's key in `Ocp-Apim-Subscription-Key`, from `EVOKAI_AZURE_CONTENT_SAFETY_KEY`. The key comes
      from the environment or a secret store reference (a Container Apps secret backed by Key Vault, a Kubernetes
      secret), never from the application YAML.
    - `managed_identity`: a Microsoft Entra ID token for `https://cognitiveservices.azure.com/.default` from the
      managed identity only: the user-assigned one whose client id is `EVOKAI_AZURE_CONTENT_SAFETY_CLIENT_ID`, else
      the system-assigned one.
    - `default_credential`: the same token from the default credential chain the rest of Evokai uses on Azure
      (environment, workload identity, managed identity, Azure CLI; [Azure](azure.md#the-managed-identity)).

    Unset, it is `key` when a key is set, else `managed_identity` when a client id is set, else `default_credential`.
    The identity needs the **Cognitive Services User** role on the resource. Entra ID needs the `azure` extra
    (`azure-identity`); without it the classifier is unavailable with the reason `install the 'azure' extra`. The
    first token is fetched when the service starts, then cached and refreshed before it expires.
- **Endpoint**: `EVOKAI_AZURE_CONTENT_SAFETY_ENDPOINT`, a Content Safety resource
  (`https://<name>.cognitiveservices.azure.com`) or an AI Services multi-service resource (the same host, or
  `https://<name>.services.ai.azure.com`); a trailing `/contentsafety` copied from the portal is dropped. It must be
  `https`. The region is the resource's and is never part of a request; for the data protection profile, declare it
  in `EVOKAI_PROVIDERS_FILE` (the catalog entry `azure-prompt-shields` lists every region the service runs in).
- **Errors and 429**: each request has the classification's timeout (`EVOKAI_GUARD_CLASSIFIER_TIMEOUT_MS`, 1.5 s, for
  the whole check, retries included). A 429 is retried at most twice, after the wait its `retry-after-ms`,
  `x-ms-retry-after-ms` or `Retry-After` header asks (0.25 s when none), and only when that wait is at most 2 s and
  fits in what is left of the timeout; otherwise the piece fails at once with `HTTP 429`. Other errors are not
  retried. An error carries the status and the service's error code (`HTTP 401 PermissionDenied`), never its message.
  What happens next is `classifier_on_error` ([above](#injection-classifiers)).
- **Languages**: Microsoft trains and evaluates Prompt Shields primarily on English.
- **Cost**: billed per text record of up to 1,000 characters (S0; F0 is free with 5 requests per second). Each check
  is a usage record of kind `guard` (model `azure_prompt_shields`, the records in `input_tokens`) that counts against
  the caps.

```yaml
# The application YAML: the choice and the error policy (never a key)
application:
  security:
    modes: {input.injection: enforce, untrusted.injection: enforce}
    injection:
      classifier: azure_prompt_shields
      classifier_max_chars: 24000
      classifier_on_error: closed     # open (default): go on with the rules; closed: count it as an attack
```

```bash
# The deployment's environment
EVOKAI_AZURE_CONTENT_SAFETY_ENDPOINT=https://<name>.cognitiveservices.azure.com
EVOKAI_AZURE_CONTENT_SAFETY_AUTH=managed_identity
EVOKAI_AZURE_CONTENT_SAFETY_CLIENT_ID=00000000-0000-0000-0000-000000000000   # a user-assigned identity; unset: system-assigned
EVOKAI_GUARD_CLASSIFIER_TIMEOUT_MS=1500
# or, with a key from the secret store:
# EVOKAI_AZURE_CONTENT_SAFETY_AUTH=key
# EVOKAI_AZURE_CONTENT_SAFETY_KEY=<from the secret store>
```

Sources (read 5 December 2026): [Prompt Shields](https://learn.microsoft.com/en-us/azure/ai-services/content-safety/concepts/jailbreak-detection),
[the REST reference](https://learn.microsoft.com/en-us/rest/api/contentsafety/text-operations/shield-prompt?view=rest-contentsafety-2024-09-01),
[the quickstart](https://learn.microsoft.com/en-us/azure/ai-services/content-safety/quickstart-jailbreak),
[input limits](https://learn.microsoft.com/en-us/azure/ai-services/content-safety/region-availability),
[authentication](https://learn.microsoft.com/en-us/azure/ai-services/authentication).

### Llama Prompt Guard 2 (local)

- **What it is**: Meta's Llama Prompt Guard 2 86M, an mDeBERTa-v3 classifier (benign or malicious) with a 512-token
  window, evaluated by Meta on English, French, German, Hindi, Italian, Portuguese, Spanish and Thai. It looks for
  explicit attempts to override instructions (jailbreaks and injections); it does not judge whether content is
  harmful. No text leaves the deployment and nothing is billed or recorded as usage.
- **How it runs**: a text is tokenised once and cut into 512-token windows overlapping by 64 (at most 32 per text),
  scored one at a time on a dedicated thread with ONNX Runtime (`EVOKAI_PROMPT_GUARD_THREADS`, 2), never on the
  event loop; the text's score is the highest malicious probability. The model loads when the service starts (and is
  run once), so the first turn is not slow. At `EVOKAI_PROMPT_GUARD_TIMEOUT_MS` (3 s) no further window starts: the
  windows scored count, the rest records `classifier_unavailable` (timeout).
- **Latency** (measured 15/11/2026 with ONNX Runtime 1.32 on an x86 laptop CPU, a model of Prompt Guard 2's exact
  architecture and size; a Graviton task is slower per thread):

  | Threads | 64 tokens (a chat message) | 512 tokens (a full window, about 2,000 characters) |
  |---|---|---|
  | 1 | 190 ms (int8: 85 ms) | 1.85 s (int8: 1.13 s) |
  | 2 | 105 ms (int8: 50 ms) | 1.06 s (int8: 0.67 s) |
  | 4 | 65 ms (int8: 35 ms) | 0.64 s (int8: 0.44 s) |

  A person's message costs tens of milliseconds; long tool output costs about a second per 2,000 characters on two
  threads, added to the turn. Use the `--int8` export, give it 4 threads on a task with the CPUs for it, and lower
  `classifier_max_chars` (for example 6,000) for agents that read long documents.
- **Not in the default image.** It is an optional extra (`evokai[prompt-guard]`: ONNX Runtime, `tokenizers`,
  NumPy). The model is gated and never downloaded by Evokai from anywhere but the official repository.

To enable it:

1. On [huggingface.co/meta-llama/Llama-Prompt-Guard-2-86M](https://huggingface.co/meta-llama/Llama-Prompt-Guard-2-86M),
   with the account that will download it, read and accept the **Llama 4 Community License** and the Acceptable Use
   Policy, then create a read token (`HF_TOKEN`). Never use a mirror or a re-upload.
2. Export it once on a workstation:
   `HF_TOKEN=... uv run scripts/export-prompt-guard.py --model meta-llama/Llama-Prompt-Guard-2-86M --out models/prompt-guard`
   (or `--model <folder>` with files you downloaded; `--int8` for a model about a third of the size). The script
   writes `model.onnx`, `tokenizer.json`, `config.json`, the license files and a `NOTICE`, and checks ONNX Runtime
   against PyTorch.
3. Build the image with it: `scripts/build-image.sh <repo> <tag> --with-prompt-guard models/prompt-guard`
   ([deployment](deployment.md#an-image-with-llama-prompt-guard-2)); or, without Docker, `pip install
   'evokai[prompt-guard]'` and `EVOKAI_PROMPT_GUARD_MODEL=models/prompt-guard`.
4. Choose it: `injection: {classifier: prompt_guard}` (or `EVOKAI_GUARD_CLASSIFIER_DEFAULT=prompt_guard` and
   `classifier: default`).

With `transformers` and `torch` installed, `EVOKAI_PROMPT_GUARD_MODEL` may also be the official folder or the repo id
itself (with `HF_TOKEN`); the image does not carry them.

**License.** Shipping the model inside an image is distributing Llama Materials: keep the license text and the
`NOTICE` («Llama 4 is licensed under the Llama 4 Community License, Copyright © Meta Platforms, Inc. All Rights
Reserved.») with it (the export puts them in the folder, the image keeps them in `/opt/prompt-guard`), say «Built with
Llama» in the product's documentation or about page, follow the Acceptable Use Policy, and ask Meta for a license
above 700 million monthly active users.

## Security events

Every decision is also a span of the turn's trace (control, rule, action, mode, severity; never the snippet), so the
console's Traces page shows where in the turn it happened and filters the turns that had one.

Every block, redaction, removal, tokenisation and monitor finding becomes an event in `evokai_security_events`:
application, time, control, rule, action (`logged`, `blocked`, `redacted`, `removed`, `tokenized`), mode, severity,
direction, agent, subject, conversation, turn, tool, a snippet and details (counts, rules, reasons). The snippet is
masked (identifiers and secrets replaced) and clipped to 200 characters when it is recorded: no secret or raw personal
data is ever stored in an event. Personal data findings are one event per direction per turn, with counts by type.
Events are stored at the end of the turn (before `done`) and logged at once as `security_event` records
(control, rule, action, mode, severity, application, agent, turn, tool; never the snippet). Events are deleted after
the application's `security_event_ttl_days`, and a subject's events are de-identified by the right to be forgotten
(see [privacy](privacy.md)).

### Ready-made rules

On the console's **Permissions** page, or with `/v1/admin/rule-sets`, three sets fill in the security policy, the ask rules and the
amount limits for a kind of team:

| Set | Ask rules | Limits |
|---|---|---|
| Customer care (`customer_care`) | a refund above a limit, or above a total in a day, goes to a manager; a very large one is refused | 20 requests per person per minute, 20 tool calls per turn |
| Sales (`sales`) | a discount or an order above a limit goes to a manager; a very high discount is refused | 30 tool calls per turn |
| HR (`hr`) | a change of pay and the end of an employment go to an owner, an export of people's data to a manager; a very large amount is refused | 20 tool calls per turn |

All three enforce `input.injection`, `input.secrets`, `untrusted.injection`, `pii.model`, `output.secrets`, `output.system_prompt`,
`tools.args` and `tools.loop`, and put `tools.changes` in monitor; customer care adds `abuse.rate`, HR `pii.history` and `memory.write`.

1. **Fill in** the names of your tools, the arguments that hold the amounts, the limits and the currency. The names proposed are
   examples: Evokai cannot know what your tools are called. A limit left empty leaves its rule out.
2. **Preview** (`POST /v1/admin/rule-sets/{id}/preview`, any role). It shows every control, limit and rule that would change, which
   of your tools each rule is about, and the agents whose own policy is looser: an agent's policy still wins unless the
   control is [locked](#locked-controls). Beware of a pattern that also catches a tool that only reads: without the amount in its
   arguments, its calls would wait for a manager too.
3. **Apply** (`POST /v1/admin/rule-sets/{id}/apply`, owner). Exactly what was previewed: if the policy or the rules changed since, it
   is refused (409 `changed`). It is saved in one step, as a new version of the policy, after the policy's tests, with the usual audit
   entries.

**A set only adds.** A control goes up or stays, a limit goes down or stays, and rules are added after yours. Applied again it adds
only what is missing: a rule of the set that you changed stays as you left it. To undo it, restore the policy's earlier version and
remove the rules. The sets are a start, not a guarantee: read the preview, and try the agent.

### Security alerts

An application, or a gateway, can be told when its security events reach a number in a time. There is no rule by default, so
nothing is sent. An owner writes the rules under **Security** (on a gateway, under **Events**), or with
`PUT /v1/admin/security/alerts`:

```json
{
  "rules": [{
    "id": "attacks", "name": "Prompt injection",
    "controls": ["input.injection", "tools."], "severity": "high", "stopped_only": false,
    "threshold": 10, "window_minutes": 10, "quiet_minutes": 60
  }],
  "webhook": "https://hooks.example.org/evokai", "secret": "..."
}
```

| Field | Meaning |
|---|---|
| `controls` | control ids, or a group (`tools.`); empty: every one |
| `severity` | the least severity that counts (`low`, `medium`, `high`) |
| `stopped_only` | count only what was stopped or changed, not what `monitor` recorded |
| `threshold`, `window_minutes` | how many events, in how long (up to a day) |
| `quiet_minutes` | after a message, nothing more is sent for this long (5 minutes to a week) |

**A burst is one message.** What happens during the quiet period is in the next message, if it reached the threshold too.
Events count from when they are written, at the end of their turn, and the service looks every 20 seconds.

Where a message goes:

- **a webhook**: `POST` with JSON (`type: evokai.security_alert`, `id`, `application`, `rule`, `count`, `stopped`, `controls`,
  `firstAt`, `lastAt`), signed and addressed like a [cost alert](costs.md): https only, on a domain of
  `EVOKAI_ALERT_WEBHOOK_ALLOW`, at a public address, no redirects, `X-Evokai-Signature` over the time and the body, and
  `X-Evokai-Event: security_alert`. A secret is required;
- **Slack and Teams**: set `alerts` in the channel's configuration ([channels](channels/README.md#security-alerts-on-slack-and-teams)).

**A message never says whose events they were.** It has the rule's name, counts, control ids and times: no subject, no snippet,
no tool, no value. Whoever receives it opens the console to read more, with their own role.

A delivery that fails is tried again after 1, 5, 15, 60, 180, 360 and 720 minutes, then given up; one that the address policy
refuses is given up at once. The console shows the last alerts with the state of each delivery, and **Send a test** tries the
saved destinations. With several copies of the service one of them writes and sends each message. If that copy stops between
sending a message and writing it down, another sends it again with the same `id`: receivers should ignore an `id` they have seen.
Alerts are kept 90 days. When the service itself is down nothing is sent: watch it from outside.

### The audit log's hash chain

Every entry of the [audit log](configuration.md#console-sign-in-and-roles) is signed (HMAC-SHA256, a key derived from
`EVOKAI_HASH_KEY`) together with the signature of the entry before it, and a signed record holds the last one. Nothing to turn on.
**Check it** on the console's **Audit** tab (the Access page checks every chain), with `GET /v1/admin/audit/verify`, or from the
command line, which exits with 1 when a chain is broken:

```
evokai audit verify                                   # every chain
evokai audit verify --application desk --expect 412:9f...   # and that this earlier head is still there
```

The answer says where a chain breaks: an entry changed, missing, added, moved from another application, without a valid place, or
signed with a key the deployment does not have.

- **One chain for each application, and one for the deployment.** Each application chooses how long its entries are kept; in one
  chain for all, the first deletion would look like tampering.
- **Several copies.** An entry takes its place in the transaction that writes it, holding the chain's record: two copies never take
  the same place.
- **The log goes on, the mark stays.** The signed record is checked before each entry is written. When it was changed or deleted, the
  entry is written all the same, after the last true one, and the record keeps a mark that every later check reports
  (`head_changed`, `head_missing`, `beyond_head`, `other_key`). There is no command that takes a mark away.
- **Retention** deletes only from the start of a chain, and the signed record says up to where. What is about to be deleted is
  checked first: when an entry was changed, nothing of that chain is deleted until somebody has looked. Entries signed with a key
  that is lost cannot be checked: they are deleted in time and leave the mark `other_key` (`EVOKAI_HASH_KEY` never changes).
- **Erasing a person.** A data subject is in the log only as a keyed hash, so erasing them changes no entry. Who *made* a change
  (an e-mail address) can be erased with `evokai audit forget sso:<e-mail>`: the name and the address go, what was changed stays,
  the chain stays intact, and the erasure is an entry (`audit.forget`) with the numbers of the entries and not the name.
- **Entries from before 0.24.0** stay as they are and are counted apart: nothing can be said of what they say. One more of them, or
  one later than the start of the chain, is reported (`outside`): during an update, also those an older copy still running writes.

**What it does not protect against.** It shows tampering, it does not prevent it. Whoever has `EVOKAI_HASH_KEY` and can write to the
database can sign a false log: keep the key away from those who manage the database. A database put back whole to an earlier moment, or
a chain deleted together with its record, looks intact: note the head that a check prints somewhere else and give it back with
`--expect`. An entry that was never written leaves no trace: when the database refuses it, the service logs `audit_not_written` and the change stands.

## Defaults in practice

An application whose config has no `security` section gets the defaults, and nothing it did before is refused. Take
the example bookshop of `config/bookshop.yaml` without its `security` section:

- the `bookshop` chat agent: injections, identifiers, links and abuse are recorded (monitor); secrets never leave in
  an answer; the tool policy is enforced but allows every tool (nothing is denied or added to `confirm`), so its MCP
  tools and their confirmations work as before; tool output reaches the model marked as data; log lines are masked;
- a `mail-triage` server run: the e-mail body and attachments are untrusted data (spotlighted and scanned,
  `untrusted.input: auto`), identifiers are recorded but still sent (its `customer_search` needs the customer's
  e-mail address), and its structured output passes the secret check.

Sensible next steps, once the events show no false positives: `input.injection: enforce`, `untrusted.injection:
enforce` for `mail-triage`, `links: {allow: [help.inkwell-books.example]}` with `output.links: enforce`, and
`pii.model: enforce` (tokenize) for `mail-triage` (its tools still receive the real values).

## Limits

- Heuristics are not a proof: a novel phrasing can pass and an unusual message can be flagged. That is why the
  defaults record before they block, spotlighting is always on, and the real protection of data is structural (the
  user's own credential on every tool, confirmations for changes, read-only tools in server runs).
- Rate, concurrency and tool-rate counters are shared by every instance only with `EVOKAI_REDIS_URL` (Redis or
  Valkey, [shared limits](configuration.md#shared-limits-across-instances)); without it each instance counts in its own
  memory and with several tasks the effective limits multiply by the number of tasks. While Redis does not answer, the
  limits fall back to that per-instance count (fail open, logged as `shared_state_unavailable`), never to a refusal.
  The rate windows are fixed minutes, so a burst across a minute's edge can reach twice the rate.
- Monitor-mode findings on the answer are computed at the end of each model step; enforced rewriting happens while
  streaming. System prompt leakage is detected after fifteen repeated words and the last fourteen wait, so a
  contiguous copy never shows within a model step; at the end of a step the held words go out, so a copy split by a
  tool call can show up to fourteen words before the next step is stopped. Pieces repeated apart add up to a leak
  only once the earlier ones are on screen, and the count starts again with every turn. Quotations of 8 to 60 words
  in the instructions are not protected at all: put nothing confidential between quotes, and mind stray quotes (an
  opening quote closed by another one later in the same paragraph leaves the text between them out).
- Masking applies to identifiers with a recognisable format. Names, addresses and free-text personal data are hidden
  from the model provider only, with a [level of `pii.model`](#levels-of-piimodel) above `basic`; for what is stored use `pii.history` with `conversation_ttl_days` and the erase API.
- Spotlighting relies on the model following the system prompt; it lowers, not removes, the risk of indirect injection.
- A classifier is a second opinion, not a proof either: it has false negatives (an attack it was not trained on) and
  false positives (a document that discusses prompts). Start with `untrusted.injection` in monitor and read the
  events before enforcing.
- Pending confirmations keep the real arguments of the waiting tool calls until they are decided (they must run as
  confirmed).

## NIST AI RMF and AI 600-1

The controls map to the Generative AI Profile's risks: **Information Security** (prompt injection, indirect
injection, secrets, egress: `input.*`, `untrusted.*`, `output.secrets`, `tools.*`), **Data Privacy** (`pii.*`, retention,
erase and export), **Information Integrity** (spotlighting, scope) and **Value Chain and Component Integration**
(SBOM and image signing, see [deployment](deployment.md)). In RMF terms the policy is part of MANAGE (2.2, 2.4: the
mechanisms to supersede, disengage or deactivate, here `EVOKAI_GUARD_ENABLED` and per-control modes), the security
events and the console's counts serve MEASURE (2.7 security and resilience, 3.1 tracking of risks over time), and
the audit log of console changes ([console](configuration.md#console-sign-in-and-roles)) supports GOVERN 1.4 and 4.2.

### Workflows

Workflow steps run under the same policy as the application's agents ([workflows](workflows.md#security-and-limits)):
agent steps are server runs with their guard; tool steps go through the granted toolbox and the tool checks
(`tools.policy`, `tools.args`, `tools.egress`, `tools.rate`), and a tool that changes data needs a person's approval
unless the definition marks it `safe` and the application is granted `workflows.autonomous`; `notify` webhooks are
SSRF-safe (allow-listed domains, public addresses only, pinned, no redirects) and HMAC-signed; inbound webhooks need an
HMAC signature with a recent timestamp. Conditions and templates are parsed by a small evaluator over JSON values, never
`eval`: no attributes, no calls but a fixed list of filters, no underscore names, bounded sizes.

### Addresses applications choose

An MCP server's URL, the OpenAPI connector's document and API, the IMAP connector's host and the console's SSO
provider are chosen by whoever configures them, so Evokai never lets them point inside the deployment (LLM06, SSRF):

- only `http` and `https`, without credentials in the address; a URL is checked when it is saved and again before
  every request;
- the host is resolved and every address it resolves to must be public: loopback, private, link-local, shared and
  reserved addresses are refused unless the operator allows the host (a domain allows its subdomains) or its network
  in `EVOKAI_OUTBOUND_PRIVATE_ALLOW`, for example the internal addresses of the deployment's own MCP servers
  (`["internal.<environment>.<region>.azurecontainerapps.io", "10.0.0.0/16"]` on Azure Container Apps);
- the cloud metadata services (`169.254.169.254`, `169.254.170.2`, `fd00:ec2::254`, `168.63.129.16`, ...) are
  refused whatever the list says;
- the request goes to the checked address itself (the TLS name and `Host` stay the host's), so a second DNS answer
  cannot redirect it, and redirects are never followed;
- Evokai's own admin MCP server (`EVOKAI_INTERNAL_URL`, which the built-in assistant calls on this machine) is always
  allowed; `["*"]` turns the check off for a development machine.

Connectors read their secrets only from variables the operator lists (`EVOKAI_CONNECTOR_SECRET_ENVS`), never from
those reserved to the deployment ([connector secrets](connectors/README.md#secrets)), and the audit log records every
change of an MCP server or connector (`mcp_server.put`, configuration included: names of variables, never values).

### Connections and channels

[Connections](connectors/connections.md) let an agent act as a person in Microsoft 365, Google Workspace, GitHub,
Linear, Notion or Slack: the flow is
an authorization code with PKCE and a single-use, ten-minute state kept server-side and bound to the person; tokens are
encrypted and refreshed, only the configured families' scopes are asked, write tools (drafts, events) always wait for
the person's confirmation and are never offered to server runs, and «disconnect», «revoke all» and erasure delete the
tokens. Providers are off until granted, and each tool family can be revoked.

[Channels](channels/README.md) verify every delivery before reading it (an HMAC signature for inbound mail and Slack,
the Bot Framework's JWT for Teams), answer a repeated delivery once, rate-limit per person and per channel, and post
Teams replies only to allowed service hosts. An e-mail is untrusted input of a server run (scanned, marked as data,
read-only tools only, attachments within caps); loops are cut on automatic mail, lists, bounces, daemons and the
agent's own address, and replies to one address are capped per hour. A thread belongs to the subject it was mapped
to, so a reply or a button from someone else never continues another person's conversation. Channels are off until
granted, and an agent must list a channel to be reached through it.

[Shared pages](shared-pages.md) open one agent to whoever has a link: the link's secret (256 bits, stored as a hash) is
in the address's fragment, so no log holds it; a visitor is a random identity in an HttpOnly cookie of that page; the
session's token reaches only the page's routes and ends with the link; servers that need a person's credential,
connections, files and memory are out of a visitor's reach, and tools that change data are off until the page allows them.
Messages are limited per visitor and per page, new visitors per address. Off until granted.

### Company data in people's AI apps

A gateway can share tools and knowledge bases with the AI apps of its people ([data door](data-door.md)). What protects
it:

- Nothing is shared by default. An owner shares only from applications they own, tool by tool, and it stops when they
  no longer own them.
- A tool that may change data waits for a confirmation the server enforces: the AI holds neither the session nor the
  signed form that gives it, the values are fixed when the call is asked, and it runs once.
- What a server says later of its tools can add a confirmation, never remove one, and the page that asks for it shows
  every value in full, with codes for the characters that do not show.
- An answer goes through the gateway's policy before it leaves, because it reaches an AI provider.
- An app Evokai cannot recognise gets the strictest rules of any tool, and nothing where any AI tool is blocked.
- Tokens are short, bound to one address and kept as hashes; revoking the person's key ends every connection.
- What stays possible: with key sign-in alone, a tool that runs commands on the person's computer could read the key and
  confirm by itself. Use single sign-on, or a manager's confirmation, where that matters.

## Related controls elsewhere

- No conversation is ever stored at a model provider (`evokai.llm.policy`), only EU inference profiles are allowed by
  the deployment allow-list, and an application may declare its data residency ([privacy](privacy.md)).
- Session tokens, origins, CORS, headers and the console's authentication are reviewed in
  [security-assessment](security-assessment.md).
