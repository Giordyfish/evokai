# Isolated code execution

An agent can run Python for analysis of data the conversation already has (a CSV a tool returned, numbers in a
message, a file attached to a server run) and show the results and charts it computed. The code never runs inside
Evokai: it runs in **Amazon Bedrock AgentCore Code Interpreter**, an AWS-managed sandbox, in the deployment's EU
region, or in an **Azure Container Apps dynamic sessions** pool in a European Azure region (see
[Azure Container Apps sessions](#azure-container-apps-sessions)).

## Availability

AgentCore built-in tools (Code Interpreter and Browser) are available in Europe (Stockholm), `eu-north-1`, as well as
Frankfurt, Ireland, London, Milan, Paris and Spain, according to the AgentCore "Supported AWS Regions" page read on
16/11/2026; a live call in `eu-north-1` confirmed it. Evokai only uses EU regions: a region outside
`eu-*` leaves the tool unavailable.

## Turning it on

Three switches, all off by default:

| Where | Setting | Effect |
|---|---|---|
| deployment | `EVOKAI_CODE_ENABLED=true` | Evokai builds the AgentCore client (region `EVOKAI_CODE_REGION`, default `EVOKAI_AWS_REGION`) |
| application | grant `code: {"*": true}` (Permissions page, `PATCH /v1/admin/grants`, `grants.code` in YAML) | the application may use it; off until granted, like A2A |
| agent | `code: {enabled: true}` in the definition (agent editor, Knowledge section) | the agent gets the `code_run` tool |

The task role needs `bedrock-agentcore:StartCodeInterpreterSession`, `InvokeCodeInterpreter` and
`StopCodeInterpreterSession` on `arn:aws:bedrock-agentcore:<region>:aws:code-interpreter/aws.codeinterpreter.v1`
(or the custom interpreter named by `EVOKAI_CODE_INTERPRETER_ID`).

| Variable | Default | Meaning |
|---|---|---|
| `EVOKAI_CODE_ENABLED` | `false` | Offer `code_run` at all |
| `EVOKAI_CODE_REGION` | `EVOKAI_AWS_REGION` | Where the sandbox runs; EU regions only |
| `EVOKAI_CODE_INTERPRETER_ID` | `aws.codeinterpreter.v1` | The AWS-managed interpreter, or a custom one |
| `EVOKAI_CODE_TIMEOUT_SECONDS` | `60` | What one call may take, start and file transfers included |
| `EVOKAI_CODE_USD_PER_SECOND` | `0.00003` | Estimated cost of a sandbox second (1 vCPU, 2 GB), recorded for the caps |

### Azure Container Apps sessions

`EVOKAI_CODE_SANDBOX=azure` runs `code_run` and `skill_run` in a Python code interpreter **session pool** of Azure
Container Apps instead of AgentCore. Each session is isolated by a Hyper-V boundary. In a conversation, every call of
that conversation uses **the conversation's own session**, one for `code_run` and another for `skill_run`: each
identifier is a keyed hash (`EVOKAI_HASH_KEY`) of the application, the person and the conversation, so it cannot be
guessed or named for anybody else's conversation, and the files and the Python state of one call are there for the
next while the conversation goes on. The two are kept apart because code the model writes keeps its Python state: in
a shared session it could change what a skill's fixed script runs. The pool's
cooldown ends a session left idle (keep it short: what a session holds lives that long after its last call);
deleting or erasing the conversation ends it at once, and so does its deletion by the time to live or with its
application (a module purge), for the conversations that used the sandbox in the last day (older sessions are long
gone), within two minutes and best effort. A call without a
conversation (a server run) takes a new session and deletes it. Each call uploads the input files under
`/mnt/data/input/` (the files API), moves what `output/` held to `delivered/` so `output/` starts empty, runs the code
as it was sent, and reads `output/` back through the files API within the caps. Evokai authenticates with a Microsoft
Entra ID token of its managed identity (audience `https://dynamicsessions.io`), which needs the **Azure ContainerApps
Session Executor** role on the pool.

| Variable | Default | Meaning |
|---|---|---|
| `EVOKAI_CODE_SANDBOX` | `agentcore` | `azure` for a session pool |
| `EVOKAI_CODE_SESSION_POOL_ENDPOINT` | none | The pool's `poolManagementEndpoint` (`https://<region>.dynamicsessions.io/subscriptions/.../sessionPools/<name>`); European regions only |
| `EVOKAI_CODE_SESSION_COOLDOWN_SECONDS` | `600` | The pool's `cooldownPeriodInSeconds`: how long a kept session may still be alive after its last call (used when the pool is full, below) |

**A full pool.** A pool allocates at most `maxConcurrentSessions` sessions at once (up to 600 for a code interpreter
pool; the cap costs nothing, only allocated sessions are billed) and answers 429 to the request that would allocate
one more. Kept sessions hold their place until their cooldown ends, so many new conversations with a sandbox within
one cooldown fill the pool. Then Evokai frees room among **the same person's own** sessions only: it ends both
sessions of their conversation that used the sandbox least recently within `EVOKAI_CODE_SESSION_COOLDOWN_SECONDS`,
and tries the call once more. Never ended: the conversation asking, one with a turn running on this replica, one that
used the sandbox in the last two minutes (or twice `EVOKAI_CODE_TIMEOUT_SECONDS`, if longer: it may be between two
calls of a turn on another replica), and a session a call of this replica is running in. A conversation whose sessions
were already gone frees nothing, and the next one is tried (at most five). The conversation freed loses its Python
state early: its next call starts in a new, empty session, and the files given to the person stay with it. No session of another person is ever ended, and isolation between
conversations is unchanged. When there is still no room, the model gets a tool error saying the service is busy and
to tell the person to try again in a few minutes; the other sandbox tool is not tried in the same turn (it would need
a new session too), the call is given back to the person's day (`max_calls_per_day`) and no usage is recorded (no
session was allocated). Size the pool for the conversations with a sandbox you expect within one cooldown.

Create the pool with network egress disabled (`az containerapp sessionpool create --container-type PythonLTS
--network-status EgressDisabled`): the pool, not Evokai, decides whether code reaches the internet. One execution runs
at most 220 seconds; `EVOKAI_CODE_TIMEOUT_SECONDS` still bounds the whole call. Set `EVOKAI_CODE_USD_PER_SECOND` to the
pool's own price, or `EVOKAI_CODE_USD_PER_SESSION_HOUR` to its price per session hour (a pool bills a session by
the hour: then a call that starts a session is recorded at that price, the later calls of a kept session at nothing;
a kept session kept busy past an hour costs more than recorded, while the pool's cooldown ends an idle one). The data protection profile judges the processor `azure-container-apps-sessions` in the pool's region.

Verified against a live pool in Italy North (13/12/2026): Python 3.12 with pandas, numpy, matplotlib, openpyxl
3.1.5, python-docx 1.2.0, python-pptx 1.0.2 and reportlab 4.4.6 installed; with egress disabled a connection out times
out and DNS fails; the files API refuses symlinks and `..`; the endpoint must be `https`; a call that writes a workbook took 0.65 s on a warm pool.
Sources: [code interpreter sessions](https://learn.microsoft.com/en-us/azure/container-apps/sessions-code-interpreter),
[the executions API](https://learn.microsoft.com/en-us/azure/container-apps/sessions-tutorial-nodejs).

## The tool

`code_run(code, files?)`: `code` is the Python source (at most 20,000 characters); `files` is a list of at most five
text files `{name, content}` (1,000,000 characters each, 2,000,000 together) written under `input/` first. pandas,
numpy and matplotlib are installed. The agent prints the numbers it needs, saves charts as PNG files under `output/`
and tables as CSV under `output/`.

What comes back:

- **to the model**: stdout and stderr (6,000 characters each), the text files of `output/` (4,000 characters each, at
  most four), the names of charts shown and of files not returned, then capped like any tool result
  (`EVOKAI_TOOL_RESULT_CHARS`);
- **to the person**: each PNG or JPEG under `output/` (at most three, 512 kB each) as a `chart` event of type
  `image`: `{type: "image", title, subtitle, mediaType, data}` with `data` in base64. `<evokai-chat>` and the console's
  playground draw it as an image; a client that does not know the type can skip it. Server runs get the text only.

A failure (a bad file name, an exception in the code, the timeout, the sandbox unreachable) is a tool error the model
reads and can recover from; it never fails the turn.

## Skill scripts: `skill_run`

A skill may ship Python scripts under `scripts/` ([configuration](configuration.md#skills-files-scripts-and-limits)).
They run in the same sandbox, behind the same three switches: only an agent that has `code_run` available
(deployment, grant and agent setting all on, and the tool policy offering `skill_run`) gets the `skill_run` tool;
everywhere else the scripts are listed to the model as unavailable and no tool is offered.

`skill_run(name, script, args?)`: the model names the skill and the script and passes `args`, a JSON object (at most
100,000 characters). It never sends code: the script is the stored one. Evokai writes the script, the skill's other
scripts and its data files (`assets/`, `data/`) into a fresh session, lays them out under `skill/` with file mode 0444
(folders 0555), and runs the script as its own process: `args` arrive as JSON on standard input, the skill folder is
in `EVOKAI_SKILL_DIR`, and the script finds its data next to it (`Path(__file__).parent.parent / "data"`). The
script gets 80% of `EVOKAI_CODE_TIMEOUT_SECONDS`, the call as a whole the full timeout. References stay out of the
sandbox.

What comes back is what `code_run` returns: stdout and stderr (6,000 characters each), the text files and images
saved under `output/` (images as charts in browser turns, text only in server runs), marked as untrusted tool output
on the way back (secrets removed, `untrusted.injection`, spotlighting). A session is recorded as usage of kind `code`
and as a tool span with `skill` and `script`.

The script's exit status decides whether the call failed. The runner never raises `SystemExit` (a notebook kernel
answers it with its own traceback): it ends with its own line, `evokai-exit-<nonce>:<status>` with a nonce of the
call, which Evokai reads and takes off stdout; without that line a call the sandbox did not already fail counts as
failed. In `code_run`, the kernel's lines about the code's own `sys.exit` become one line, `Exited: <status or
message>` (nothing for a clean exit).

## Data from tools: `fromTool`

A file of `code_run` (and of `skill_run`) may come from a tool instead of the model:
`{"name": "sales.json", "fromTool": "sales_month"}` writes under `input/` the result an application tool returned in
this turn, exactly as it returned it (`call: 2` picks the second call of that tool, the last one by default). The
figures reach the code without passing through the model's writing. Only the turn's own successful calls can be
named, so the person's permissions on those tools are the only gate on what data exists. A tool that was not called
in the turn is an error the model reads ("call the tool first").

A list that comes in pages is one file: `"calls": [1, 2, 3]` joins those calls of the tool, in that order. Each result
is a JSON list, or a JSON object whose lists are joined key by key (`rows` of every page in one `rows`, the other keys
as the last call returned them, so a next-page marker says there is none). The rows a page repeats from the end of the
page before (pages that overlap, or one read twice) are kept once; rows that repeat anywhere else are the data's own and
stay. At most 20 calls, all of the same application tool in the same turn: the provenance is the one of a single call,
and the output of `code_run` is never a source. `call` and `calls` together, results that are not JSON, have no list in
common or are too large for one file together are an error the model reads. The document skills say so in their
workflow, and their scripts refuse a list read from one page of a longer one: a reference that takes rows out of a
result that still has a next page stops the script with an error that points to `calls` (and, for a list too long for
that, to the tool's filters), so no document is written from part of a list. A next page is `nextOffset`, `nextCursor`,
`nextPage`, `nextPageToken`, `NextToken`, `continuationToken`, `nextLink` or `@odata.nextLink`; `hasMore` or
`IsTruncated` true; a later page alone (`offset` past 0 beside a `limit`, fewer rows than `total`); a `next` link in
`paging` or `pagination`, or beside a page number or count; on the list's object, on one that wraps it, or in its
`paging`, `pagination`, `links` or `meta`. A list that holds as many rows as `total`, and a cursor of 0, are the end. In
a result with several lists only the page's own list counts (the one as long as `limit`, else the longest): the result's
other figures (a list of months beside the page) can be read, and so can one item of a page (`rows[0]`) and its `total`.

When the agent gives files to the person (below), a figure an application tool returned in the turn may not be typed
into the code or into a script's `args` as a bare literal: a number of four significant digits or more (a year aside),
written as the tool wrote it (`1234567.89`), refuses the call, and the model is told to pass the tool's result with
`fromTool` instead. This is the same principle as [charts from tools](client-tools.md): a document carries what the
tools returned. A figure written for a reader, with grouped thousands or a decimal comma (`1.234.567,89`,
`1,234,567.89`), is not a literal: it is that figure shown as the person reads it (in a slide's notes, say), and is
accepted, while the pieces inside it are still checked as literals and a bare literal next to it is still refused. A
number the tools themselves wrote for a reader in their text (`"Dicembre previsto a 172.928 €"`) is accepted when it is
quoted as they wrote it (followed by a unit or a word, or ending a clause when its grouping cannot be read another way;
the cells of a CSV are not text for a reader). Escapes (`\n` before a figure in JSON) do not hide a figure, and neither
do underscores (`1_234_567.89`).

## Attached files: `fromAttachment`

An agent that takes [attachments](attachments.md) can give its code a file the person attached:
`{"name": "sales.xlsx", "fromAttachment": "Sales 2026.xlsx"}` writes that file under `input/`, byte for byte. The
model reads only the start of a long table; the code reads all of it. The name is the one the conversation shows, and
of two files with the same name the latest is meant. Only files of the person's own conversation can be named, in the
message or earlier (with external storage, only those of the message), and revoking the `attachments` grant stops it.
It works for `code_run` and `skill_run` in browser turns, on a sandbox that takes binary files (Azure sessions);
elsewhere the option is not offered. The file goes into the conversation's own sandbox session, which has no network,
and what the code prints passes the guard like any tool output, identifiers included (`pii.model`).

## Files for the person

An agent with `code.files` gives the person the documents the code saved under `output/`:

```yaml
code:
  enabled: true
  files: {enabled: true}          # types, max_file_mb, max_files, max_conversation_mb
  max_calls_per_turn: 6
  max_calls_per_day: 60
```

| Setting | Default | Meaning |
|---|---|---|
| `files.enabled` | `false` | Give the person the allowed files of `output/` (needs a sandbox that reads files back: Azure sessions; browser conversations stored by Evokai) |
| `files.types` | `xlsx, docx, pptx, pdf, csv, png` | The kinds given |
| `files.max_file_mb` | `10` | Largest file |
| `files.max_files` | `5` | Files one call gives |
| `files.max_conversation_mb` | `50` | What a conversation keeps, attachments and files together |
| `max_calls_per_turn` | `6` | Sandbox calls (`code_run` and `skill_run`) in one turn (and one server run) |
| `max_calls_per_day` | `60` | Sandbox calls of one person in a day (UTC), counted in one statement per call: turns and server runs at once never pass it together. A call that never ran (refused, sandbox unavailable) is given back; evaluations count against nobody's day |

- **Checked from the bytes.** The extension must be allowed and the bytes must be that kind, within the size (16 MB
  unpacked at most, embedded workbooks included, 4 MB for one XML part, 300 pages for a PDF, and 4 million
  characters of text). Nothing in a file may act on its
  own once opened, and the checks allow what a plain file has rather than look for what is known to be bad:
  - Office: only the parts a plain workbook, document or presentation has (no macros, embedded objects, ActiveX,
    external data, connections, web queries, add-ins or custom UI; a chart's own workbook is checked as a workbook),
    read with an XML parser (a DTD refuses the file); links only to `http`, `https` and `mailto`; Word fields for page
    numbers only; formulas (in cells, names, validation and conditional formatting) with ordinary functions only (no
    `WEBSERVICE`, `HYPERLINK`, `IMAGE`, other workbooks or DDE); pictures must be pictures, and a PNG inside keeps
    only the chunks that draw it (the file is given repacked); presentation actions only to jump between slides.
  - PDF: walked from its trailer as a reader decodes it (escaped names, object streams): not encrypted, no
    JavaScript, launch, forms, embedded files, rich media or open actions; link actions only to `http`, `https` and
    `mailto`. No stream unpacks past the 16 MB, a bound set for that check only.
  - CSV: no `sep=` line and no cell a spreadsheet would run as a formula, whatever separator it splits on.
  - PNG: only the chunks that draw the picture are kept.

  The read from the sandbox stops past the size cap even when the file grows after it was listed. Anything refused
  stays in the sandbox and the model is told which files were not given and why.
- **Read as an answer would be.** The file's text (paragraphs joined across runs, alternative texts, names, link
  targets, and for secrets and personal data also the document properties and any readable text in its pictures)
  goes through the output checks of an answer: `output.secrets`, and towards a browser `pii.browser` and
  `output.links`. An answer is filtered; a file cannot be, so when an enforced control finds something the file is not given and the control records it (`blocked`, with
  `in: file`); a control that only monitors records it and the file is given.
- **Kept with the conversation.** A file is stored with the conversation (Evokai storage) and deleted with it: time
  to live, the person's erasure, deletion. It counts towards the conversation's storage with the attachments.
- **The event.** Each file reaches the person as a `file` event, `{file: {id, name, mediaType, size, path, url,
  expiresAt}}`. The history keeps it with the message as `{file: {id, name, mediaType, size}}`, without the link
  (a credential that expires): a reloaded conversation, or a panel opened again, shows the same card, and a click asks
  for a fresh link. `<evokai-chat>` shows a download card.
- **The link.** `path` (under the API's base; `url` is absolute when `EVOKAI_PUBLIC_URL` is set) is
  `/v1/files/<id>?e=<expiry>&s=<signature>`: the signature covers the file, its application, its person, its
  conversation and the expiry, and works for `EVOKAI_FILE_LINK_TTL` seconds (default 300). The file is served as a
  download (`Content-Disposition: attachment`), with `nosniff`, a CSP that runs nothing, `no-store` and no referrer.
  A client asks for a fresh link with its session token: `POST /v1/session/files/<id>/link` (404 for any file that is
  not of that conversation). An expired conversation's files are not served.
- **The model** is told which files were given, never their bytes, and not to paste their content or a link: the
  person sees the card.
- **Usage, traces, audit.** A call is a usage record of kind `code` like any sandbox call; its span carries
  `filesGiven`, `filesFromTools`, `keptSession` and `typedFigures` besides the usual attributes.

## Standard skills for documents

Evokai ships four skills an application enables with `standard_skills` in its file
([configuration](configuration.md#skills-files-scripts-and-limits)): `excel`, `word`, `powerpoint` and `pdf`. Each
has a `scripts/build.py` that makes the document from a JSON spec in `args` and from tool results passed with
`fromTool`; the spec only *references* figures (`sales.json:totals.revenue`, or `{{sales.json:totals.revenue|eur}}`
in a text), and totals, shares and changes are computed by the script, so no figure is typed by the model. Defaults
are Italian (`1.234,56 €`, `13/12/2026`, `novembre 2026`; `locale: en` for English), A4 and 16:9, a sober palette
(`accent` to change it). `scripts/inspect_input.py` prints the structure of the input files and the paths to
reference. They need `code` (deployment, grant and agent) like any skill script, and an agent with `code.files`
for the person to get the file.

## Isolation and safety

- **One session per call, or per conversation.** On AgentCore each call starts a session, writes the files, runs the
  code, reads `output/` and stops the session; the session's own timeout is the call timeout plus 30 seconds, as a
  backstop if Evokai cannot stop it. On Azure a conversation keeps its own session (above): a conversation is one
  person's, so one person's data never meets another's, and nothing is shared between applications.
- **No network.** The AWS-managed interpreter runs in sandbox network mode: no internet (a DNS lookup fails), and with
  no execution role it reaches no AWS resource either. A custom interpreter in public network mode would change that:
  use one only on purpose.
- **Time.** Past `EVOKAI_CODE_TIMEOUT_SECONDS` the session is stopped from another thread; the call answers "did not
  finish in time".
- **Size.** Inputs and outputs are capped as above; other output files are listed by name only.
- **Guard.** The output is tool output: secrets are removed as `output.secrets` says (and recorded as security events
  with `tool: code_run`), instruction-like text is handled by `untrusted.injection`, personal data is tokenised or
  masked for the model by `pii.model` like every tool result, and the result reaches the model spotlighted. The tool
  policy applies (`tools.deny: [code_run]` removes it; `tools.args`, `tools.rate`, `tools.loop`, `tools.egress` check
  its calls). Images are bytes: they cannot be scanned and are shown as the code drew them; stored replay events keep
  them as they are.
- **What reaches the sandbox.** The arguments are restored before they leave (tokens of `pii.model` become the real
  values again, as for every tool), so the sandbox, an AWS service in the deployment's region, processes the data the
  agent passes: it is listed as a sub-processor in the GDPR pack ([compliance](compliance.md)) when it is on.

### No local fallback

Evokai ships no local sandbox. Running model-written code next to the service safely needs a separate container per
call with no network, a read-only root, seccomp and a user namespace, and CPU, memory, process and time limits, plus an
image kept patched; inside Evokai's own read-only container none of that holds. Without AgentCore the tool is simply
not offered.

## Usage, traces, costs

- Each call that used a session is a usage record of kind `code`, model `agentcore:code-interpreter`: the session time
  in `latency_ms`, the code's length in `characters`, and an estimated cost (`EVOKAI_CODE_USD_PER_SECOND` times the
  seconds, rounded up) that counts against the caps. Eval turns record it as kind `eval`. The console shows shares
  only, never the amount.
- The turn's `tool` span carries `type: code`, `sandbox: agentcore`, `region`, `interpreter`, `network: none`,
  `sessionMs`, `executionMs`, `exitCode`, `timedOut`, `filesIn`, `filesOut`, `images`, `textFiles`, `codeChars`,
  `outputChars`, `secretsFound` and `personalDataFound`; the code and the output are content, kept as
  `tracing_content` allows.

## Tests

`tests/test_code_files.py` runs the Azure session pool end to end against a pool that runs the code for real (kept
and new sessions, the files API, delivery and its caps, timeouts), and the engine with a fake interpreter (the
`file` event, links, limits, `fromTool`, typed figures, deletion); `EVOKAI_LIVE_SESSIONS=<pool endpoint>` runs one
call against a real pool. `tests/test_standard_skills.py` runs the four standard skills' scripts and opens what they
make. `tests/test_code_run.py` runs everything against a fake interpreter and a fake `bedrock-agentcore` client: the three
switches, outputs and charts, usage and traces, secrets, errors and the timeout, server runs, the grant view. One live
test calls AgentCore for real and is skipped unless `EVOKAI_LIVE_CODE=1` (with AWS credentials in the environment).
