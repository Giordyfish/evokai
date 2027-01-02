# Privacy and data protection

What Evokai stores about the people who talk to its agents, where, for how long, and how an application answers a
person's request to see or erase their data. Evokai is a processor for the application that runs it: the application
decides why personal data is processed, Evokai processes it on its behalf.

Evokai never authenticates people: it knows each one by the application's own opaque id, the **subject**. If the
application uses e-mail addresses as subjects, those are personal data in every table below; an opaque id is better.

## What is stored, where, for how long

| Data | Table | When | Kept | Personal data |
|---|---|---|---|---|
| Conversations: title, agent and version, storage mode, consent record, kiosk exit code (hashed) | `evokai_sessions` | Evokai storage mode | `conversation_ttl_days` after the last message (else until deleted) | subject, title (first words of the first message) |
| Conversation settings: the prompt modules a session token chose with their values (free text included), its locale, the client tools it declared | `evokai_sessions` | a session token sets them | as the conversation; with external storage until the conversation is deleted or the person erased | whatever the application wrote in a free-text value (exported with the conversation as `promptOptions`) |
| Messages: what the model saw and what the user saw, events shown (in order: the text, the names of the tools that ran and their outcome, charts, questions, confirmations, citations, errors; never a tool's arguments or result) | `evokai_messages`, `evokai_threads` | Evokai storage mode | as the conversation | everything the user and the tools wrote; identifiers are masked only when `pii.history` is set to `enforce` (default `monitor`: found and logged, stored as written) |
| Attachments: the files a person attached to a chat message (images without their metadata), with name, type, size and hash | `evokai_attachments` | Evokai storage mode, an agent that takes attachments ([attachments](attachments.md)) | as the conversation | whatever the files hold |
| Replay events (the stream as sent) | `evokai_events` | Evokai storage mode | as the conversation | as the messages |
| What an agent answers with in production and in test ([environments](environments.md)): versions, and who changed them | `evokai_agent_environments` | a version is put in use or in test | as the agent | who changed it |
| Turns: mode, outcome, timings | `evokai_turns` | always | as the conversation | subject |
| Traces: the steps of each turn and server run (model calls, tools, guard decisions, speech) with timings and counts; content only as `tracing_content` allows (masked by default, none with external storage) | `evokai_traces` | every turn and server run | `conversation_ttl_days` after the turn (else until deleted) | subject (shown only as a keyed hash); the masked content |
| Whether what was read supports an answer ([quality](quality.md)): counts, and the unsupported sentences where Evokai keeps the conversation | `evokai_answer_checks` | an answer from the knowledge bases, with `source_check` on | as the traces | subject; the sentences, masked like the conversation |
| Questions the knowledge bases could not answer ([quality](quality.md#unanswered-questions)): the question and what was searched, with their embedding; the subject they belong to, whether it is solved, a draft document a console user writes | `evokai_unanswered_questions`, `evokai_question_groups` | Evokai storage mode, with `unanswered_questions` on | as the conversation; a draft until it is published or deleted | subject; the question, identifiers always masked; who decided on the subject |
| Changes proposed for an agent ([quality](quality.md#proposed-improvements)): the difference, the model's reason, which conversations, questions and test cases are behind it | `evokai_improvements` | a console user asks for one, with `improvements` on | `conversation_ttl_days` after it was drafted (else until deleted); until it is decided, only as long as the conversations behind it | no subject and no text of the cases; what the model wrote from them, which reads them masked; who asked and who decided |
| Reviewers' notes and labels on a conversation | `evokai_review_notes` | a console user adds one | as the conversation | subject; what the reviewer wrote |
| Pending confirmations: the tool calls waiting for a yes | `evokai_pending_actions` | a change awaits confirmation | until decided; one hour with external storage | the calls' arguments |
| Calls [sent to a manager](security.md#a-managers-approval): what they do, their state, who decided and the comment; the exact call encrypted; who asked as keyed hashes | `evokai_workflow_approvals` | a rule sends a call to a manager | 90 days from the request, or until the conversation is deleted | the subject and what the call's label shows (masked with `pii.history` on enforce); `callApprovals` in the export |
| [Security alerts](security.md#security-alerts) and their deliveries | `evokai_security_alerts`, `evokai_security_alert_deliveries` | the application has alert rules | 90 days | counts, control ids and times; never a subject, a text or a tool |
| Versions of the MCP servers' tools ([new and changed tools](security.md#new-and-changed-tools)) | `evokai_mcp_tools` | `tools.changes` is on | with the server | what the server says of its tools, and who approved them; nothing of the people who use them |
| Amounts of a person's tool calls, for [limits on a total](security.md#amount-limits): tool, amount, currency | `evokai_call_amounts` | a rule limits the total of the tool | 31 days | the subject and how much their calls moved; no other argument |
| Memories: preferences, facts about the person's work, summaries of finished conversations (opt-in per agent), with their embeddings | `evokai_memories` | the agent remembers, with the person's consent per `memory_mode` ([memory](memory.md)) | until forgotten, erased, consent withdrawn, or `memory_ttl_days` after written or confirmed; superseded ones 30 days | subject, the text (with `memory.write` set to `enforce`, instructions, secrets and identifiers are kept out; the default `monitor` only records what it finds; episodes are masked) |
| What harness capabilities keep: memory files (per person and agent), plans and step logs (per conversation), spilled tool results (per conversation, a week at most), spend counters (per window, no person's data) | `evokai_capability_records` | an agent with the capability turned on ([capabilities](capabilities.md#stores)); conversation content only with Evokai storage, memory files only with the person's memory active | memory files as memories (`memory_ttl_days`, consent withdrawn, «forget everything»); a conversation's records as the conversation; spend counters until their window rolls over | subject; what the agent wrote (`memory.write` checks memory files) |
| Memory consent: the person's answer, its source and time | `evokai_memory_consents` | the person or the application answers | until erased | subject |
| Cost alerts: thresholds a forecast crossed, as shares | `evokai_cost_alerts` | a forecast crosses a threshold | kept | a person only as a keyed hash |
| Usage: tokens, model, cost per call | `evokai_usage_records` | every model call | for good (caps and invoices) | subject, tags |
| Forwarded credential (the user's token for the application's tools) | `evokai_session_credentials` | a session token asks for it | the token's life (at most 15 minutes), encrypted (Fernet) | a credential |
| Security events | `evokai_security_events` | a control finds or acts | `security_event_ttl_days` (default 180) | subject; the snippet is always masked |
| Bug reports | `evokai_bug_reports` | the user reports a problem | until deleted or erased, or `conversation_ttl_days` after the report when set | subject, description, context the client sent |
| Session revocations | `evokai_subject_revocations` | erase or sign-out everywhere | 20 minutes | a keyed hash of the subject only |
| Knowledge bases: documents, their files and chunks | `evokai_knowledge_*` | the application adds documents | until deleted, or the base's `retention_days` | whatever the documents contain: they belong to the application, not to a subject |
| Workflow runs: input, output, each step's input and output, approvals (question, summary, who decided) | `evokai_workflow_runs`, `evokai_workflow_steps`, `evokai_workflow_approvals` | a workflow runs | the workflow's `retention_days` after the run started (default 90) | the run's subject when it has one, and who asked for it as keyed hashes; what its steps read and wrote (masked when `pii.history` is `enforce`) |
| Mailboxes a workflow watches: which folder, how far it was read, when and why it failed, how many messages started nothing | `evokai_mail_watches` | a workflow with a `mail` trigger is on | until the trigger is removed or the workflow is turned off | none: positions, times and counts, no address and no text |
| Which messages a workflow has seen and what was done to them (a forward, a draft), so that nothing is done twice | `evokai_mail_actions` | a `mail` trigger reads a message; a mailbox tool forwards one or saves a draft | about 400 days | none readable: a hash of the message and, for a forward, of the address; the provider's id of the draft |
| Connections: a person's OAuth tokens for Microsoft 365 or Google Workspace, the account and the scopes | `evokai_oauth_connections` | the person connects a provider | until they disconnect, the application revokes all, nobody uses it for `EVOKAI_CONNECTION_IDLE_DAYS` (90 days), or the person is erased; tokens encrypted (Fernet) | subject, the account (an e-mail), the tokens |
| Channel threads: which conversation an e-mail thread, Teams conversation or Slack thread belongs to, and where to reply | `evokai_channel_threads` | a person writes over a channel | until the channel is deleted or the person erased | subject (an e-mail subject is a keyed hash), the reply reference (Teams conversation id, Slack channel); thread ids only as hashes |
| People and groups of the [company's directory](directory.md): user name, external id, names, work e-mail, active or not, the groups | `evokai_directory_users`, `evokai_directory_groups`, `evokai_directory_members` | the directory sends them, once an owner connects it | until the directory deletes the person (then only the external id and a keyed hash of the addresses, which keep them out) or an owner forgets the directory | as listed |
| Console users: provider's id, e-mail, name, roles of the last sign-in; Microsoft's object id and the verified e-mail, to match the directory | `evokai_console_users` | a person signs in to the console with single sign-on | kept | as listed |
| Console audit log | `evokai_audit_log` | a console or admin change | `audit_ttl_days` (default 400) | who made the change (an e-mail for SSO users, erased with `evokai audit forget`); a subject only as a keyed hash. Entries are [signed in a chain](security.md#the-audit-logs-hash-chain) |
| Gateway people: a person's gateway key with its label (a name or an e-mail) and the e-mail the gateway proxy maps accounts by | `evokai_api_keys` (`gateway` keys) | an operator adds a person to a [gateway](gateway.md) | until the person is [erased](#gateway-people) (a revoked key keeps its label for the audit log) | the label, the e-mail, and of the groups of their directory only those a [profile](gateway.md#profiles) names |
| Gateway requests: who (the key and its label at the time), provider, model, tokens, sizes, timings, outcome; never content | `evokai_gateway_requests` | every request through a gateway | the gateway's `security_event_ttl_days` (else `EVOKAI_SECURITY_EVENT_TTL_DAYS`) | the person's label |
| Apps connected to a gateway's [shared data](data-door.md): the app's name, where its sign-in goes back to, dates; tokens as hashes only | `evokai_data_clients`, `evokai_data_connections`, `evokai_data_tokens` | a person connects an app | until they or an operator remove it, the key is revoked, or 30 days without use | which apps the person uses |
| Calls of a shared tool that wait for a confirmation: person, app, tool, state; the values encrypted | `evokai_data_requests` | an app calls a tool that asks first | the values until the decision or 15 minutes; the row one day | the person's label; what the call would write |
| Gateway proxy identities: which account a desktop app's session belongs to (a digest of its credential, never the value) | `evokai_gateway_proxy_identities` | the gateway proxy sees an account | 30 days after last seen (15 minutes for an address binding) | the account's e-mail and ids |
| Computers with Evokai Desktop: version, system, when it was last seen, whether the protection is paused, the tools connected, which rules it has; the hash of its own key when the person signed in | `evokai_desktop_computers`, `evokai_desktop_logins` | a person joins with [Evokai Desktop](desktop.md#in-a-company) | until they leave, their key is revoked and the person erased, or the gateway is deleted | the person's key; no name of the computer |
| MCP servers of the AI tools on a joined computer, only while the gateway [lists them](gateway.md#the-mcp-servers-on-peoples-computers): tool, server name, program or host, whether it is blocked, first and last seen | `evokai_desktop_mcp_servers` | Evokai Desktop reads the tools' settings | the computer leaves, the list is turned off, the person is erased, or the gateway's `security_event_ttl_days` after it was last seen | which servers the person uses; never a key, an argument or a path |
| Company skills: their files, versions, note, who published each | `evokai_company_skills` | an owner publishes one for [people's coding tools](gateway.md#the-companys-skills) | the skill is withdrawn (the last 50 versions are kept), or the gateway is deleted | the owner who published; the files are the company's own text |

With **external storage** (`storage_mode: external`) the application keeps the conversation: Evokai stores no
message, event, title or memory, only turns, traces without content, usage, security events and a pending confirmation
for at most an hour.

**Never stored at a model provider.** Every request carries the history explicitly; no provider-side conversations,
threads, stored responses or memories are ever used (`evokai.llm.policy`). Bedrock prompt caching keeps a request's
prefix for 5 minutes or an hour with no id to address it and is opt-in per agent.

**Logs** carry no message content. With `pii.logs` enforced (the default) every log line has identifiers and secrets
masked, its formatted arguments, tracebacks and long values included; a subject that is an e-mail address appears masked
too. Database errors never carry a statement's values (the engine hides bound parameters).

**Encryption.** MCP server secrets, forwarded credentials and connection tokens are encrypted with the deployment's
Fernet key. Everything
else relies on the database's encryption at rest and TLS (`sslmode=verify-full`), which the deployment provides.

## A person's requests

The application relays them with its server key (its backend knows who the person is), or an operator makes them
from the console's **Privacy** page. The subject travels in the request body, never in the address, so it stays out
of access logs. Every request is written to the audit log with a keyed hash of the subject.

```bash
curl -X POST $BASE/v1/privacy/export -H "Authorization: Bearer $SERVER_KEY" -d '{"subject": "u-123"}'
curl -X POST $BASE/v1/privacy/erase  -H "Authorization: Bearer $SERVER_KEY" -d '{"subject": "u-123"}'
curl -X POST $BASE/v1/privacy/revoke-sessions -H "Authorization: Bearer $SERVER_KEY" -d '{"subject": "u-123"}'
```

- **Export** (access, portability): JSON with every conversation (messages, attachments with their content, turns,
  consent), memories (superseded ones too) and the memory consent, what harness capabilities kept, usage (with
  amounts for a server key, without for the console), traces, workflow runs with each step's input and output,
  reviewers' notes and labels (without the reviewer's name, a third party's data), pending confirmations (the calls
  waiting and the results already known), channel threads (the reply reference), security events (masked), bug
  reports and the person's connections (provider, account, scopes, dates: never the tokens). Every table the erase
  deletes from is in the export too: a test keeps the two lists paired.
- **Erase** (right to be forgotten): conversations, messages, replay events, turns, traces (server runs included),
  reviewers' notes, pending confirmations, memories, the memory consent, bug reports, connections (Google's refresh
  tokens are revoked at Google first) and channel threads are deleted at once; usage rows keep their tokens and cost under a random `erased:` pseudonym, so the
  application's monthly and daily caps stay correct (the person's own caps start again: there is no one left to
  attribute them to); security events lose the subject, the conversation and their snippet; every session token of
  the person stops working immediately. Their running turns on the instance that serves the erase are stopped
  first, and the deletion runs a second time after the first, so a turn that was still storing its last rows (on
  another instance, or slower than the wait of a few seconds) leaves nothing behind. Running it again is harmless.
  The directory's own record of the person stays while the directory sends it: delete them there.
- **Gateway people** are not application subjects: they have [their own export and erase](#gateway-people), on the
  gateway.
- Knowledge bases are the application's documents, not a person's data: erase leaves them. An application that puts
  personal data in a document deletes the document (or sets the base's `retention_days`); deleting a document removes
  its chunks and its file.
- **Sign out everywhere**: every session token minted until now is refused (the application's logout can call it).

With external storage the application erases its own copy of the conversations; Evokai's erase still removes the
rest.

### Gateway people

A [gateway](gateway.md)'s people are employees, known by their gateway key (its label and their work e-mail) and,
through the [proxy](gateway-proxy.md), by the company account the providers' answers named. A gateway's operators answer
their requests with the operator key or a console login; the person travels in the body (`key_id`, one of their keys
on the gateway as the People page lists it, and/or `email`, their work e-mail), never in the address:

```bash
curl -X POST $BASE/v1/admin/gateways/dev/privacy/export -H "Authorization: Bearer $OPERATOR_KEY" \
  -d '{"email": "ada@example.com"}'
curl -X POST $BASE/v1/admin/gateways/dev/privacy/erase  -H "Authorization: Bearer $OPERATOR_KEY" \
  -d '{"email": "ada@example.com"}'
```

- **Export**: their keys on the gateway (label, e-mail, dates; never the secret), their request rows (provider,
  model, surface, tokens, timings, outcome; never content), the gateway's security events that name them, the
  apps they connected to the [shared data](data-door.md) and the calls that waited for a confirmation, and the
  proxy's identity bindings of their e-mail (provider, e-mail, account and organisation ids, dates; never the
  credential's digest). An account the proxy let through unidentified on the gateway (`unidentified <e-mail>`) is
  found by its e-mail. Also their own rules, the directory groups kept for their profiles, what the [company's directory](directory.md) says of them, their computers with Evokai Desktop and the MCP servers of the AI tools there.
- **Erase**: their keys on the gateway are revoked (their requests are refused at once) and lose their label and
  e-mail; their request rows keep tokens, model and outcome under a random `erased:` pseudonym, so the gateway's
  totals stay right; their connected apps, waiting calls and MCP servers are deleted; the gateway's security events lose the person; the proxy's identity bindings of their e-mail
  are deleted (each proxy replica forgets its cached copy within minutes). Running it again is harmless.
- **Bindings belong to the deployment.** A gateway's operators reach the bindings of their own people's e-mails, seen since the
  key has that e-mail and only where no other gateway has a live key for it; a deployment owner (the operator key, or
  `owner` on `*`) reaches those of any e-mail, for an account the proxy saw on no gateway.
- What the company's directory says of a person, and the totals other gateways and applications count for their address, are
  exported and erased by a deployment owner only: whoever runs one gateway writes the addresses of its keys.
- Events are found by the person's label as it is now (and their e-mail): events written under a label the person
  had before a rename keep it, until the gateway's retention removes them.
- Both are written to the audit log as `privacy.export` and `privacy.erase`, on the gateway, with a keyed hash of the
  person (and the counts, for an erase).

Without a request, a person's rows go with the gateway's `security_event_ttl_days` and their proxy identities 30
days after they were last seen.

## Data residency

An application can declare where its data lives and where its models may run:

```yaml
application:
  residency:
    region: eu-north-1          # where the data is stored (a declaration for reviewers)
    model_regions: [eu]         # eu, us, apac, us-gov, ca, jp, au, global
    models: ["ollama:*"]        # further patterns allowed (self-hosted models)
```

`model_regions: [eu]` allows the models whose endpoint the provider catalog places in the EU: Bedrock's `eu.*`
inference profiles and in-region model ids when the deployment's region (`EVOKAI_AWS_REGION`) is in the EU, and the
EU endpoints of other providers (Scaleway, IONOS, STACKIT, OVHcloud, Mistral's `mistral-eu:`...); `us.*`, `global.*`
and providers whose geography is global or unknown are refused unless a pattern in `models` allows them. It is
enforced on top of the deployment allow-list (`EVOKAI_MODEL_ALLOW`), the application's `allowed_models` and the
grants: at agent save (400 `residency`), at token mint for a requested model (403 `model_residency`) and on every
model call (a fallback outside the residency is never tried). Set it with the admin API (`PATCH
/v1/admin/application`), the console's Privacy page, the YAML or `residency` in `EVOKAI_BOOTSTRAP_APPS`.

### The data protection profile

`data_protection` goes further, with three independent rules that every external processor must meet, not only the
models: where data may be processed (`residency`: geographies or countries), who may control the provider
(`jurisdiction`: `eu` for the EU or EEA, or countries) and what it may keep (`retention`: `no_training` or
`zero_retention`). A fact nobody verified never satisfies a rule. It applies to models, embeddings, guard classifiers,
the code sandbox, server speech and connections, and the GDPR pack lists every processor with its facts. See
[data protection](data-protection.md#the-data-protection-profile).

## Data protection by default

An application created from the console or the operator API starts with the settings GDPR art. 25(2) asks for:
conversations, traces and bug reports go 180 days after the last message, memory asks the person first
(`memory_mode: ask`) and memories last 365 days, and `pii.history` and `memory.write` are in `enforce` (identifiers
are masked in what is stored and kept out of memory). Every value can be changed afterwards. For personal data of people in the EU, also declare the EU
residency (`model_regions: [eu]`, [data residency](#data-residency)): it is not a default because it refuses
self-hosted and test models whose geography nobody states. Applications that
already exist, and those a configuration file declares, keep what they have: set the same values there.

In production set `EVOKAI_HASH_KEY` to its own value: the keyed hashes of subjects (audit, traces, revocations,
channel threads) are pseudonymous only while their key is kept apart from the key that signs tokens. Evokai logs
`hash_key_shared` at start until it is set (use the current signing key's value if hashes already exist).

## Retention

| What | Setting | Default |
|---|---|---|
| Conversations (Evokai storage) | `conversation_ttl_days` | kept; 180 days for an application created from the console or the operator API |
| Traces (every turn and server run) | `conversation_ttl_days` | as conversations |
| Bug reports | `conversation_ttl_days` | as conversations |
| Connections (OAuth tokens) | `EVOKAI_CONNECTION_IDLE_DAYS` from the last use (revoked at the provider, then deleted) | 90 days |
| Security events | `security_event_ttl_days`, else `EVOKAI_SECURITY_EVENT_TTL_DAYS` | 180 days |
| Audit log | `audit_ttl_days`, else `EVOKAI_AUDIT_TTL_DAYS` (also for deployment-wide entries); the assistant's application 30 days at least | 400 days |
| Forwarded credentials | the session token's life | at most 15 minutes |
| Pending confirmations (external storage) | fixed | one hour |
| Session revocations | the longest token life plus a margin | 20 minutes |
| Knowledge documents | the base's `retention_days` | kept |
| Memories | `memory_ttl_days` (and withdrawing consent deletes them at once) | kept; 365 days for an application created from the console or the operator API |
| Capability records | memory files: `memory_ttl_days`; a conversation's: as the conversation (spilled results a week at most); spend counters: their window | kept |

The service purges hourly; `evokai purge` does the same from a scheduler.

## Sub-processors

Who else may process personal data, depending on how the deployment is configured:

- **Model providers**: Amazon Bedrock in the deployment's region with EU inference profiles (for example `eu-north-1`
  with `bedrock:eu.*` only). Other providers (OpenAI, Mistral, a local Ollama) only when the deployment allow-list includes
  them; a residency declaration or the data protection profile can keep them out per application. The provider
  catalog ([data protection](data-protection.md)) states each one's legal entity, who controls it, where it processes data
  and what its API terms let it keep, with sources, and the GDPR pack lists them from it.
- **Guard classifiers**: only the one the security policy chooses, and only when the profile allows it: Amazon
  Bedrock Guardrails, Azure AI Content Safety, Google Model Armor, Mistral or OpenAI moderation, or a self-hosted
  one; the local Prompt Guard sends nothing anywhere.
- **Embeddings**: Amazon Titan Text Embeddings v2 on Bedrock in the deployment's region, for knowledge bases (their
  documents and the questions that search them) and memories (their text and the message that recalls them). The data residency applies to embedding models too.
- **Code execution**: only with `EVOKAI_CODE_ENABLED` and the application's `code` grant, Amazon Bedrock AgentCore Code
  Interpreter in the deployment's EU region processes the data an agent passes to `code_run`, in a session that ends
  with the call ([code](code.md)).
- **Speech providers**: with server voice (`EVOKAI_VOICE_ENABLED`). Browser voice runs on the device and sends no
  audio anywhere, unless the application opts in to the browser vendor's online services: `allowOnlineVoices` (the
  answers' text, to the browser's speech service, only where the device has no voice for the language) and
  `allowOnlineRecognition` (the user's audio, to the browser's recogniser, only where there is no on-device one:
  Safari and every iOS browser send it to Apple). On-device always comes first; an application that turns either on
  lists that vendor among its sub-processors. Server speech keeps, per conversation, the engine's request ids and
  the text it spoke in the instance's memory for two hours, never in the database
  ([continuity](voice.md#continuity-across-segments)).
- **The database host** (for example Amazon RDS) and the compute that runs the containers (for example an Amazon
  EC2 instance).
- **Observability**: only when OpenTelemetry is enabled (`EVOKAI_OTEL_ENABLED`), to the configured exporter (an
  OpenTelemetry Collector, Langfuse, LangSmith, Grafana): traces with the subject as a keyed hash and content only as
  the application's `tracing_content` allows; logs go to the platform's log service (for example CloudWatch), masked.
  An erase deletes the person's traces in Evokai but sends nothing to the exporter: set the exporter's retention no
  longer than `conversation_ttl_days`, delete there by the subject's keyed hash (the
  spans' `user.id` attribute) when a person is erased, or keep `tracing_content: none` when the exporter is a third
  party.
- **Shared state**: with `EVOKAI_REDIS_URL`, the Redis or Valkey that holds rate counters and sign-in codes, under
  keyed hashes only (no subject, address or code in clear), each with an expiry of minutes. With several instances it
  also carries the events of the answers being written, encrypted with the deployment's key: deleted when the turn
  ends (an erasure stops the person's turns first), and after 5 minutes in any case.
- **The identity provider** of console sign-in (SSO), for the console's users only.
- **GitHub**, no personal data: the service reads the list of Evokai's releases every few hours, with a request that
  says nothing about the install, its people or its version; `EVOKAI_UPDATE_CHECK=false` turns it off
  ([new versions](deployment.md#new-versions)).

The application lists these in its own records of processing and its privacy notice; the GDPR pack
([compliance](compliance.md)) lists them from the live configuration.

## Limits

- Masking and the export find identifiers with a recognisable format (see [security](security.md)), the built-in ones
  and those the application declares ([application identifiers](security.md#application-identifiers)); names and
  free text are erased with the conversation, not masked.
- Backups of the database follow the deployment's backup retention: an erased person disappears from backups when they
  expire.
- Usage rows of an erased person keep the agent, model, tags and time of each call (without the person).
