# Gateways for coding tools

A **gateway** lets the people of an organisation use Claude Code, Codex and other AI tools with their own company seats (Claude
Team or Enterprise, ChatGPT Business or Enterprise) through Evokai, under the organisation's controls. Evokai forwards each tool's own API to the provider
unchanged: the person's login, every header and the body go through as they came, and the answer streams back byte for
byte. Before forwarding, the gateway checks who is asking and what they send; it records one row per request (tokens,
timings, outcome), never the content.

!!! note "Preview"
    The gateway is a preview in 0.3.0. Its doors follow the providers' protocols as they are today: the Codex door
    forwards a ChatGPT login to ChatGPT's own backend (not a public API, and the provider's terms apply), and the
    Anthropic door's 451 relies on how Claude Code treats it today. Try it with a few people before rolling it out.

Gateways are the `gateway` [module](modules.md): a deployment may run them alone, without the applications, or turn
them off. A gateway is not an application. It has people, a policy, usage and events, and nothing else: no agents, knowledge,
workflows or channels. It is never listed among applications, and no application key or session token reaches it.
Each group of people ("Development", "Consultants") is one gateway with its own people and policy; a person belongs to
one gateway.

## Set it up

1. A deployment owner (the operator key, or a console owner of every application) creates the gateway: the console's
   **Gateways** page, or `POST /v1/admin/gateways` with `{slug, name, providers}` (`providers`: `anthropic` for
   Claude Code, `openai` for Codex, `google` for Gemini CLI, `mistral` for Mistral Vibe, `github` for GitHub Copilot, which only the [proxy](gateway-proxy.md)
   serves). Slugs are shared with applications.
2. An operator gives each person their **personal gateway key** on the gateway's **People** page (or
   `POST /v1/admin/gateways/{id}/people` with `{label}`, the person's name or e-mail). The key (`evk_gw_...`) is shown
   once; only its hash is stored. Revoking it (`DELETE .../people/{key_id}`) refuses the person's requests at once.
3. Each person points their tool at this deployment and sends their key. The **Connect** page has the snippets with this
   deployment's address:

   - the organisation's **managed settings** (claude.ai admin settings, or the managed settings file) set
     `ANTHROPIC_BASE_URL` to `https://<evokai>/<base>/gw/anthropic`, so every seat goes through the gateway;
   - each person's `~/.claude/settings.json` adds their key:

     ```json
     {
       "env": {
         "ANTHROPIC_BASE_URL": "https://evokai.example.com/agent/gw/anthropic",
         "ANTHROPIC_CUSTOM_HEADERS": "x-evokai-key: evk_gw_..."
       }
     }
     ```

   The person stays logged in to Claude Code with their claude.ai account: the gateway forwards their login, it has
   no provider key of its own.

   For Codex, each person adds a model provider to `~/.codex/config.toml` that keeps their ChatGPT login
   (`requires_openai_auth`) and sends their key from an environment variable (`export EVOKAI_GATEWAY_KEY=evk_gw_...`):

   ```toml
   model_provider = "evokai"

   [model_providers.evokai]
   name = "Evokai"
   base_url = "https://evokai.example.com/agent/gw/openai/v1"
   wire_api = "responses"
   requires_openai_auth = true
   env_http_headers = { "x-evokai-key" = "EVOKAI_GATEWAY_KEY" }
   ```

   Gemini CLI, Mistral Vibe, OpenCode and any tool that takes its provider's address and an extra header connect the same
   way, with the person's own API key of the provider: the **Connect** page has a snippet for each. A tool may say which
   one it is in `x-evokai-tool` (`opencode`, `gemini_cli`, `vibe`): that is what the rules by tool and the counts go by.
   It is the tool's own word, so a rule that must hold belongs on the gateway or on the person.

The addresses are the same for everyone: the key alone says who is asking and through which gateway.

The same people can also use company data and tools from Claude, ChatGPT, Claude Code or Codex: see
[Company data in people's AI apps](data-door.md).

## The door

| Route | Forwards to | Tool |
| --- | --- | --- |
| `POST {base}/gw/anthropic/v1/messages` (Claude Code adds `?beta=true`) | `https://api.anthropic.com/v1/messages` | Claude Code |
| `POST {base}/gw/anthropic/v1/messages/count_tokens` | `https://api.anthropic.com/v1/messages/count_tokens` | Claude Code (`/context`) |
| `POST {base}/gw/openai/v1/responses` with a ChatGPT login | `https://chatgpt.com/backend-api/codex/responses` | Codex |
| `POST {base}/gw/openai/v1/responses` with an API key (`sk-...`) | `https://api.openai.com/v1/responses` | Codex |
| `GET {base}/gw/openai/v1/models` | the same upstream's `/models` | Codex (its model list) |
| `POST {base}/gw/openai/v1/chat/completions` with an API key | `https://api.openai.com/v1/chat/completions` | tools that speak chat completions |
| `POST {base}/gw/google/v1beta/models/{model}:generateContent`, `:streamGenerateContent`, `:countTokens` | `https://generativelanguage.googleapis.com/...` | Gemini CLI, OpenCode |
| `POST {base}/gw/mistral/v1/chat/completions` | `https://api.mistral.ai/v1/chat/completions` | Mistral Vibe, OpenCode |

The other providers' model lists (`GET .../gw/anthropic/v1/models`, `.../gw/google/v1beta/models`,
`.../gw/mistral/v1/models`) are forwarded too. Any other path answers 404: what the gateway cannot read, it does not
forward. A chat completions stream states its tokens only when the tool asks for them (`stream_options`): without it the
request is recorded with none.

Codex's upstream is chosen from the person's token, which the gateway looks at and never verifies, logs or keeps: a
ChatGPT login's token is a JWT whose claims hold `https://api.openai.com/auth` (with `chatgpt_account_id`), and goes
to ChatGPT's Codex backend with the headers Codex sends (`chatgpt-account-id`, `originator`, `session-id`...); an API
key goes to the OpenAI API; any other token is refused (401). The body is forwarded as Codex sends it, never
translated. The model list is forwarded for a live key of a gateway with OpenAI enabled, and recorded nowhere.

`EVOKAI_GATEWAY_ANTHROPIC_URL`, `EVOKAI_GATEWAY_CHATGPT_URL`, `EVOKAI_GATEWAY_OPENAI_URL`, `EVOKAI_GATEWAY_GOOGLE_URL`
and `EVOKAI_GATEWAY_MISTRAL_URL` change the upstreams (a
test double, a proxy); `EVOKAI_GATEWAY_TIMEOUT_SECONDS` (900) is
the longest the gateway waits for the provider's next bytes.

What goes up: the body bytes as they came, the query, and every header except the hop-by-hop ones (`connection`,
`keep-alive`, `transfer-encoding`, `te`, `trailer`, `upgrade`, `proxy-*`), `host` and `content-length` (recomputed
for the same bytes), `x-evokai-key`, cookies and what a proxy in front of Evokai adds (`x-forwarded-*`, `via` and the
like); `accept-encoding` keeps the encodings whose tokens can be counted. `authorization` (the person's login), every `anthropic-*` header
(`anthropic-beta` carries the login's capability: stripping it fails the request) and `x-claude-code-*` go through
unchanged, as the [Claude Code gateway protocol](https://code.claude.com/docs/en/llm-gateway-protocol.md) requires.

What comes down: the provider's status, headers (`x-should-retry`, `retry-after`, `anthropic-ratelimit-unified-*`,
`request-id`, `content-type`, `content-encoding`...) and body, the stream relayed chunk by chunk as it arrives, its
`ping` events included. Error bodies are the provider's own, so the tool's recovery (which matches the wording) works.
Only the hop-by-hop headers, `date` and `server` (this server sets its own) are left out. If the tool goes away, the
request to the provider is cancelled at once; if the provider's stream breaks, the tool's connection ends without a
clean end, so the tool knows the answer is incomplete.

## Controls

In order, before anything is forwarded; the first that refuses ends them.

| Check | Refusal |
| --- | --- |
| A personal key, not revoked, of an active gateway | 401 `authentication_error` |
| The provider is enabled on the gateway | 400, 451 on the Anthropic door (control `gateway.provider`) |
| The model is allowed (the gateway's allowed models, globs such as `claude-sonnet-*`; none set: every model) | 400, 451 on the Anthropic door (`gateway.model`) |
| [The rules on models](#rules-on-models), when there are some: they stop a request or choose another model | 400, 451 on the Anthropic door (`gateway.route`) |
| Data protection: the gateway's profile and the system policy's both let the provider have the data | 400, 451 on the Anthropic door (`gateway.protection`, with the reasons) |
| The person's requests per minute (`abuse.requests_per_minute` of the policy, control `abuse.rate`) | 429 with `retry-after` |
| The person's token caps on this gateway, per day and per month (UTC), when set | 429 (`gateway.cap`) |
| The guard's input checks on the new text: `input.size`, `input.secrets`, `pii.model`, `scope` | 400, 451 on the Anthropic door (the control); with `gateway.action: mask`, `input.secrets` and `pii.model` [mask instead](#masking-instead-of-refusing) |

The caps count what the provider's answers say. An answer that does not say it (a stream its tool cut short, an endpoint that
leaves it out) counts as an estimate from its length. Requests under way count too, with an estimate, so several sent
together do not pass a cap that one of them uses up. The month's tokens stay counted, without a name, when the
retention of the records is shorter than the month.

A token count (`count_tokens`) is not a model call, but its body reaches the provider: it passes the key, provider, model
and data protection checks and the input checks on its new text (a refusal stops it before the provider). It has a rate of
its own, five times `abuse.requests_per_minute`, and counts for no cap. When the gateway masks, a count is masked the same
way (without events), so the provider counts the masked request, and what masking does not hide (`input.unread`, `scope`,
`input.size`) still refuses it.

Whatever `input.size` says, more than 5,000,000 characters of new text are refused.

A refusal is in the provider's error shape (Anthropic: `{"type": "error", "error": {"type": "invalid_request_error",
"message": ...}}` with `x-should-retry: false`; OpenAI: `{"error": {"message", "type", "code", "param"}}`), with a
message the person reads in their tool, for example:

```text
API Error: 451 Evokai gateway: this request was not sent because it contains what looks like a secret or credential
(aws_access_key; control input.secrets). Remove it from the prompt, or keep the file that holds it out of what the
tool reads, and try again.
```

The message names the kind of finding, never the text. A policy refusal on the Anthropic door is a **451** (refused
for legal or policy reasons): Claude Code resends a refused 400 or 422 several times with features removed (its
recovery for capabilities a gateway rejects; measured with Claude Code 2.1.332: 8 attempts, even with
`x-should-retry: false`) and puts "Failed to authenticate" before a 401 or 403, while it sends a 451 once and shows its
message as it is. Codex sends a 400 once, so the OpenAI door keeps 400. Every attempt is recorded as a request; the
security event is written once.

### Which text is checked

Only the **new text** of a request: the last turn, from the person's first message after the model's last message
before the person's newest one (what the person or their files add now), with every string of its blocks (text, tool
results, documents and their titles, search results, MCP results, and any block a tool sends), and an assistant
message the tool put after it (a prefill). For Codex: the `user` messages and the tool outputs (every `*_output` item)
since the model's last item before the person's newest one, and the model's items the tool put after it; its
`instructions` and `developer` messages are the tool's own. Signed thinking and reasoning are not read. Images,
sound and files cannot be read, whether they are in the request, at an address or known to the provider by an id: what happens to a request whose new text carries one is the `input.unread`
control's choice (below). The conversation's history was checked when it was new. A gateway that refuses remembers for
30 days, as a keyed hash, which messages went: one in the history that it never let through is checked as new text for
secrets, personal data and the person's own words, so a refused message does not go with the next one. The tool's own system prompt (and its mid-conversation reminders) is not the person's and is not checked,
and neither are the definitions of the tools a request declares.
A secret pasted early in a conversation is refused on that request, and again if a later request carries it in its history.
The person then starts a new conversation, or goes back to before that message.
Invisible characters are taken out before the checks when `input.encoding` is enforced, so they split no value in two. For OpenAI, the
variables of a stored prompt and the request's `metadata` are read and masked too. A field of a request that Evokai does
not know is forwarded as it is, and is not reported.
Masking is the exception: it replaces the values of the **whole** request on every request (see below), because the
history the tool re-sends still holds them.

### The guard's controls on a gateway

A gateway has a policy like an application's: `security` (modes and settings) and `data_protection`, with the same
[system policy](security.md#the-system-policy) floors and defaults, [versions](security.md#policy-versions),
[tests](security.md#policy-tests) and copy. The console's **Policy** page lists the controls that act on a gateway:

- `input.size`: the new text is longer than `input.max_chars`;
- `input.secrets`: API keys, tokens, private keys, passwords in URLs and the deployment's own keys (the detectors of
  `output.secrets`);
- `pii.model`: personal data, as far as its [level](security.md#levels-of-piimodel) goes: `basic` finds
  the identifiers of `pii.types`, `light` and `strong` also names, addresses, dates and documents. The
  person's own e-mail and name (their key's `email` and label) never count in their own requests: Claude Code puts
  the person's e-mail in its own context;
- `scope`: a topic of `scope.deny` (its `refusal`, when set, is the message);
- `abuse.rate`: requests per person per minute.

In `monitor` a check records a security event and the request goes on; in `enforce` it refuses the request, unless
the policy says `gateway.action: mask`: then `input.secrets` and `pii.model` [mask the request](#masking-instead-of-refusing)
instead of refusing it. The controls of [what a tool reads, does and answers](#what-a-tool-reads-does-and-answers) are
there too, off until you choose them. The injection and moderation classifiers do nothing on a gateway (their cost on
bodies of hundreds of kilobytes), nor do the agents' confirmations.

A new gateway starts with `input.max_chars: 400000` and `abuse.requests_per_minute: 120` (a coding tool and its
subagents); every control keeps its default mode (`monitor`) until the policy or the system policy says otherwise.

Policy tests of a gateway run the gateway's checks (so a test may expect `pii.model`), offline: no provider is called
and nothing is stored. A control that masks gives `flagged`, not `blocked`.

### What a tool reads, does and answers

These are the agents' controls, applied to the coding tools of a gateway (`input.unread` is a gateway's own: an
application reads what it receives whole). On a gateway they are **off**, but for `input.unread`, until its
policy, a rule of a tool or a person, or the system policy's minimums turn them on. `monitor` records and changes
nothing.

| Control | With `enforce` | Setting |
| --- | --- | --- |
| `input.unread` | a request with an image, a file or a shape Evokai cannot read is not sent; on `monitor` by default: it goes on and is recorded (`unread_content`, with the kinds and counts) | |
| `untrusted.injection` | the lines of a page, a file or a tool's result that try to command the model are taken out before it reads them | |
| `input.encoding` | invisible characters are taken out | |
| `tools.policy` | an action with a forbidden command or file is not given to the tool | `tools.commands`, one glob per entry: `git push --force*`, `rm -rf *`, `*.env` |
| `tools.egress` | an action towards an address that is not in the list is not given to the tool | `tools.egress_allow`; empty: only the computer itself |
| `tools.loop` | the same action asked too many times in a row is not given to the tool | `tools.loop_threshold` (5) |
| `output.secrets` | a password or a key in the answer becomes `[SECRET]`; those the person wrote come back as they are | |
| `output.links` | a link or an image to a site that is not in the list keeps its text and loses its address | `links.allow` |

A stopped action never reaches the tool: in its place the person reads `🪄 Evokai · ✋ Action stopped`, with the
reason, and the model is told at the next step, so it can go another way. The gateway holds an action's bytes until it
has read the whole of it; the text of the answer keeps flowing.

Commands are read as a shell reads them (bash, zsh, PowerShell and Windows' `cmd`): quotes, comments and here-documents,
`sudo`, `timeout`, `find -exec`, `bash -c`, several commands on one line, options in another order or form (`git push -f` is
`git push --force`). A rule about a file holds however the path is written (`./`, `..`, a wildcard), and `secrets/*` holds
for the folder itself. An action that cannot be read whole (a quote that never closes, more than 200,000 characters) is
stopped under `enforce` where a list of commands or addresses is set, and recorded as `action_not_read`. With
`tools.egress_allow`, so is an address nobody can read: `curl $URL`, unless the same line says what `URL` is.

What to know: only what is written is read. A command built while it runs, or a script the tool wrote earlier and now
starts, is not recognised, so this guides a tool and stops accidents: it is not a sandbox. The actions of the Claude and
ChatGPT chats are not read.

### The supervisor

`gateway.supervisor` asks a model about the actions these controls let through. It is off by default, and it can only
stop an action.

```json
{"gateway": {"supervisor": {"mode": "enforce", "when": "risky", "model": "provider:model", "rules": "Stop what touches production."}}}
```

| Setting | |
| --- | --- |
| `mode` | `off`, `monitor` (the action goes on, the answer is recorded) or `enforce` (the action waits, 20 seconds at most) |
| `when` | `risky` (deleting, publishing, sending data out, using passwords, code written in the command line) or `every` |
| `model` | one of the deployment's models. Its data protection rules hold, and so do the [rules on models](#rules-on-models) (a refusal counts as no answer), and its usage is recorded with the tag `evokai:supervisor` |
| `rules` | what to stop, in plain words, at most 4000 characters. Empty: what deletes, publishes, sends data out or uses passwords when the person did not ask for it |

The model reads the action and the person's last message, with personal data and secrets replaced by placeholders.
A long action is asked about in parts, and one answer that says stop is enough. Without an answer (no model, an error, too slow, an
action too long for eight parts) the risky actions are stopped and the others go on. The events carry
`supervisor` and `stopped` or `no_answer`, never the text. A rule of a tool or a person changes only the fields it sets.

A computer that joined asks this server (`POST /gw/desktop/judge`), which uses its own rules and keeps no text. A model
such as `ollama:name` is instead asked on the computer itself.

### Standing instructions

`gateway.instructions` (at most 8000 characters) is added to every conversation, after the tool's own instructions. A
rule of a tool or a person can have its own instead. It guides the model and forbids nothing: to forbid, use the
controls. The Claude and ChatGPT chats have no place for it.

### Masking instead of refusing

`gateway.action` (in the policy's settings, or the **Policy** page's "When input.secrets or pii.model is enforced")
says what the two checks do in `enforce`: `refuse` (the default) or `mask`. It is off by default and changes nothing in
`monitor`: a control that only records never touches the request.

```json
{"modes": {"input.secrets": "enforce", "pii.model": "enforce"}, "gateway": {"action": "mask"}}
```

With `mask`, the request goes on with every secret (the detectors of `input.secrets`) and every personal identifier of
`pii.types` replaced by a placeholder, and the placeholders the model writes are replaced by the real values in its
answer before it reaches the tool. The person and their tools work as if nothing was masked: a file the model writes
gets the real value. The provider never sees it.

- **The whole request.** Claude Code and Codex re-send the whole conversation, with the real values, on every
  request. So masking covers every string of the system prompt and the messages, whatever block or item holds it (the
  history, the new text, the tools' results and the model's earlier tool calls, documents, search results, MCP calls
  and blocks Evokai does not know yet), numbers, and the keys of a tool call's arguments, every time. Fields that name
  the request's shape (`type`, ids, names, `signature`, `encrypted_*`) are left as they are. Thinking and reasoning
  blocks are left alone, both ways: they carry a signature over their text (the model's own placeholders stay in them,
  and a person who opens the thinking sees placeholders).
- **Deterministic, so the prompt cache keeps hitting.** A placeholder is `[EMAIL_3f9a1c07]` or
  `[AWS_ACCESS_KEY_0b12cd34]`: the kind of value and 32 bits of an HMAC-SHA256 of the value, keyed with a key derived
  from the deployment's signing key, the gateway and the person's key. The same value always becomes the same
  placeholder for that person, so the same history masks to the same bytes and the provider's cached prefix still
  matches (tested: two requests' masked prefixes are byte-identical). Without the key a placeholder tells nothing
  about its value; another person's placeholder for the same value differs. Two values of one kind whose short hashes
  collide in a request get a 16-character hash instead.
- **Why per person and gateway, not per conversation.** Anthropic Messages carries no conversation id in its body,
  and a hash of the first message changes when the tool rewrites it (compaction, reminders). The person's key is in
  every request and needs no state: every instance and every restart masks the same way. The cost is that one value
  has one placeholder across that person's conversations, which the provider could link; it already knows the account.
- **Nothing is stored.** The placeholder to value map of a request is kept in memory while its answer streams (on
  Codex's WebSocket, while the connection is open, at most 50,000 placeholders), never logged, never written. The
  next request carries the real values again and is masked the same way.
- **Restored while streaming.** Text deltas and tool call arguments (`input_json_delta`, `function_call_arguments`,
  `custom_tool_call_input`) get the values back as they stream, escaped as JSON inside arguments. A placeholder split
  across chunks is held back until it is whole (at most 59 characters from its `[`, the way the guard's output filter
  holds a tail); a WebSocket message that carried only the start of one is dropped and its text goes with the next.
  The final events (`output_text.done`, `output_item.done`, `response.completed`) and non-streamed JSON answers are
  restored too. The request asks the provider for an uncompressed answer (`accept-encoding: identity`); a gzip or
  deflate answer is decompressed, and an answer in another encoding passes as it came (with placeholders).
- **The person is told.** The answer to a message with values that were touched begins with one line, in the
  gateway's language: `🪄 Evokai · 1 value hidden: 🔒 ... · 1 value reported: 👀 ...` (three values of each at most, the others
  are counted): 🔒 a value the model did not read, with its placeholder when it is the only one, 👀 a value only reported
  (`monitor`), ⚠️ one the person chose to send. A secret shows its ends only. It comes once for each message of the person, however many steps the tool takes;
  when that answer has no text, the next one that has carries it. The line is taken out of the history on the next
  request, so the model never reads it and the cached prefix is not disturbed; also out of the answer of a
  subagent. A summary the tool writes of the conversation may still quote it. A security event per control records it in
  the console (action `tokenized`, mode `enforce`, the kinds and counts, no values). `gateway.notice` in the policy is
  `on` (the default) or `off`; `full` and `mark`, the levels before 0.23, are read as `on`.
- **A value put back has a lock.** While the line is on, in the chats and in Codex a value Evokai put back in the text of an
  answer has 🔒 before it, so that it does not look like the AI's own word. Never in code blocks, tool calls, links or data (a command written in plain prose may get one), and the lock is
  taken out of the history like the line. `gateway.locks` is `on` (the default) or `off`. Claude Code draws its own
  ([Evokai Desktop](desktop.md)).
- **The model is told.** A request that holds placeholders carries a short instruction beside the tool's own: Evokai put them
  there, the person did not write them, and a placeholder is written as it is where its value is needed. The words are always
  the same, so the cached prefix changes once, on the message that brings the first placeholder. The chats, the requests
  that ask for JSON and Gemini's token counts and cached contents do not get it.
- **What it costs.** Measured on a workstation with Claude Code-like bodies: the whole-body masking adds about 2 ms
  on 127 KB, 8 ms on 528 KB without values, 13 ms on 532 KB holding 666 values and 24 ms on 1 MB holding 1,160 (the
  same RE2 detectors as the checks, linear in the text, one scan of every string of the request at once).

Limits:

- Detection is rules and checksums only (the same as the checks): names, postal addresses, and personal data in free
  text are not found and reach the provider as they are.
- A value the model writes itself (not a placeholder) is masked in the history of the next request: the model then
  sees its own answer with a placeholder in it.
- A placeholder the model changes (a typo, a translation) is not put back.
- A placeholder in the address of a link or a picture of another site is not put back: opening it would send the value
  there. Mail and phone links, addresses of this computer and code blocks get theirs.
- A name or an address that a shell would run (`$(...)`, a backtick, a `;`) is not put back in the arguments of a tool that
  runs commands.
- What the declared tools say of themselves (names, descriptions, schemas) is not masked: only the person's own words are, in
  [Evokai Desktop](desktop.md#your-words).
- PDFs and files sent as bytes (or by a provider file id) are neither read nor masked, nor are images unless
  [the text in pictures](security.md#text-in-pictures) is read: what they show reaches the provider as it is, unless `input.unread` is on `enforce`. On `monitor` (the default) the request is recorded.
- Only the formats Evokai knows are masked: the base URL door (Anthropic Messages, OpenAI Responses over HTTP), and on
  the [proxy](gateway-proxy.md#adapters-and-refusals) the adapters marked so; the others refuse, saying the
  format cannot be masked.
- The notice is stripped only while the gateway masks: if masking is turned off mid-conversation, a notice already in
  the history reaches the model.

### A person can send a stopped message

When a control in `enforce` stops a message, the person who wrote it can be asked whether to send it anyway. Nobody can until
the gateway's owner says for which controls: *Stopped messages: who decides*, on the gateway's page (`people_decide` in its
settings), among `input.secrets`, `pii.model`, `input.unread`, `input.size` and `scope`. What the system policy enforces for
everyone cannot be sent, and neither can a blocked tool, provider or model, or an action.

- **With Evokai Desktop** a window on the person's computer asks, and the message waits
  ([how it looks](desktop.md#when-a-control-stops-a-message)).
- **Without it** the refusal ends with a link to a page of Evokai, `{EVOKAI_PUBLIC_URL}/data/send/...`: the person signs in as
  on [the data page](data-door.md), chooses, and sends the message again within ten minutes. Without `EVOKAI_PUBLIC_URL`
  there is no link. Nothing written in the conversation can give the consent, so a page that commands the model cannot.
- **What is asked**: the kind of data, with a secret by its ends only. *Hide and send* is offered where the request can be
  masked, also on a gateway that refuses. *Do not ask me again about this data* holds for that value, until the person
  changes it (`{EVOKAI_PUBLIC_URL}/data/sent` lists them) or their key is revoked; otherwise a choice lasts ten minutes. It
  covers the value, the file, the text or the topics that were there: another one is asked about. A choice counts only while
  the gateway lets people decide for that control: take the control away, and what was chosen is stopped or hidden again.
- **What is recorded**: each message sent by such a choice, as a security event with the rule `sent_anyway` (or `hidden_by_choice`), who, when and the kind of data,
  never the data. What is kept of a lasting choice is the value's placeholder, a keyed digest.

### Linear-time matching

Every pattern run on a gateway body runs on RE2 (`google-re2`), whose time is linear in the text: Python's `re`
backtracks, and some detectors took seconds on an adversarial run of one character. The guard's lookarounds are
checked on each match instead, the next search starting where a new match could begin; a scope topic RE2 cannot run (a
lookaround, a backreference) is matched as a phrase. The whole scan takes about a second at most on 1 MB of adversarial
input (`tests/test_gateway.py`).

## Rules by tool and by person

The gateway's policy holds for everyone. On top of it, the nearest rule wins, first the person's, then their
[profiles'](#profiles), then the tool's; the system policy's minimums and locks hold whatever they say.

| | What it can change |
| --- | --- |
| A tool (**Policy, Rules by tool**; `tool_rules`) | `level` of the personal data (`off`, `basic`, `light`, `strong`), `secrets` on or off, and the other fields below; `blocked_tools` refuses it |
| A person (**People, Rules**; `rules` of the person) | the same, plus `tools` (`{"codex": "block"}`, or `allow` for one the gateway refuses) and their own `tokens_per_day` and `tokens_per_month` (0: no cap) |

A rule may also hold `controls` (`{"tools.policy": "enforce"}`, for `input.size`, `scope`, `abuse.rate` and the controls of
[what a tool reads, does and answers](#what-a-tool-reads-does-and-answers)), their lists `commands`, `hosts`, `links` and
`topics`, `max_chars`, `requests_per_minute` and `instructions`. What a rule does not say comes from above.

What is found is hidden or refused as the gateway's `security.gateway.action` says. A provider that the gateway does not
enable stays off for everybody.

A tool that names itself in `x-evokai-tool` can be given stricter rules by that name, never looser ones than the gateway's: anyone
who holds the key can write the header. `blocked_tools` goes by the same name, so it stops a tool that says what it is,
not a program that lies about it. On a computer with Evokai Desktop the name is Evokai's own.

Only owners write the rules of a person, and a new key at the same address keeps them. Once there are rules for single people,
an operator who adds a person gives their e-mail. An address has one live key, whether it is the key's e-mail or its
name, and an operator cannot give a key an address that would bring it other profiles. The address itself is still the word of
whoever writes it: connect the [company directory](directory.md) where that matters.

## Profiles

A profile is what holds for a role or a department, given to several people at once (**Profiles** in the gateway's page; none
at first). It can change what a person's own rules can, and also:

- `models`: the models they may use. The list **takes the place** of the gateway's `allowed_models`; an empty one allows every
  model, none at all follows the gateway;
- `mcp`: decisions about the [MCP servers](#the-mcp-servers-on-peoples-computers) of their tools (`new`, and one per server),
  over the gateway's;
- `rules.skills`: [company skills](#the-companys-skills) that are not for everyone.

What a profile does not say follows the gateway, also when the gateway changes.

**Who gets it.** People you name by hand, and people in the groups of the company's directory you name. A group is written as the
sign-in sends it in the claim of the [console's sign-in provider](configuration.md#single-sign-on) (`role_claim`, `groups` by default):
Microsoft Entra ID sends the group's object id. Upper and lower case do not matter. The groups are read when a person signs in
with their work account, to a gateway's pages or to join with Evokai Desktop; **a change in the directory, or a group you add to
a profile, counts from their next sign-in**. A person who only uses their gateway key never signs in: name them by hand. Entra
does not list the groups of who is in more than 200: such a sign-in changes nothing, and is logged
(`directory_groups_not_listed`). Only the groups that a profile of the gateway names are kept about a person. When the
[company's directory](directory.md#groups) sends its groups, those count instead, by name or external id, and a change counts at once.

**Two profiles.** Who has more than one gets them all. Where two say something about the same thing, the one that comes
**first in the list** wins, whether it was given by hand or by a group; what only one says, holds. Controls, tools and MCP
servers are compared one by one, lists (topics, commands, models) are taken whole, and skills add up.

**What holds over a profile.** The person's own rules, what the gateway's or the system policy locks, the system policy's
minimums and its data protection profile. A profile written by a newer version of Evokai cannot be read: until the server is
updated, the people who have it can use no tool.

**What applies**, on each person's row, shows what holds for them with one tool, which level it comes from, and what the
other levels say, with a note where a lock or a minimum holds something back. It is worked out from the same rules a request
meets: nobody signs in as the person. Every look is in the audit log (`gateway.person_view`).

## Rules on models

Under *Policy*, *Rules on models*: an ordered list that says which model answers a request. The first rule that fits
decides. There are none at first, and nothing changes until an owner writes one.

A rule fits when every condition it sets holds:

| Condition | Holds when |
| --- | --- |
| `data` | the request holds one of these: `personal` (any personal data), `secrets` (passwords and access keys), `unread` (images, files or a shape Evokai does not know; an image counts even when [its text is read](security.md#text-in-pictures), because these rules look at the texts only), or one type (`iban`, `health_card`...) |
| `people` | it comes from one of these people |
| `tools` | it comes from one of these tools |
| `models` | the tool asks for one of these models (`claude-opus-*`) |
| `over_chars` | its texts are longer than this, all together |

Then it does one thing:

- `send`: the request goes to another model, the first of up to five that can answer.
- `refuse`: it goes nowhere, and the person reads the name of the rule.
- `pass`: it goes to the model it asks for, and the rules below are not read (an exception).

What is looked for is looked for in the **whole request**, its history included, before anything is replaced: a tool sends
its history again with every message, so what was kept from a provider yesterday must not reach it with today's question.
The detectors are the guard's; no detector finds everything, so a rule on data lowers a risk and does not remove it.

**Where a request can be sent.** To a model this deployment allows (`EVOKAI_MODEL_ALLOW`) and is connected to, with an
endpoint of its [provider catalog](data-protection.md#the-provider-catalog) or the provider's usual variables
(`OLLAMA_BASE_URL`, `AZURE_OPENAI_ENDPOINT`, `ANTHROPIC_API_KEY`...). It goes with the deployment's own key: the person's
credentials, cookies and account headers stay behind, and so does whatever would reach something in the deployment's own account:
stored answers, conversations, prompts and files named by an id, tools the provider runs by itself (file search, web search,
remote MCP servers, code), and a router's own choices. Only the fields a model needs to answer go. Nothing is translated: the model must be served in the format the tool
speaks, Anthropic's Messages for Claude Code, OpenAI's Responses for Codex, chat completions, or Gemini's. Many servers of open
models answer more than one of them. Bedrock and Vertex are not reached this way. What a model thought in earlier turns is
signed for its own provider, so it is left out when another provider's model answers.

**What a rule never does:**

- It does not lift a control. The data protection profile is checked on the model that gets the data, and the other controls
  read the request as before: a gateway that masks still masks what goes to your own model.
- It does not take a **subscription sign-in** elsewhere. A tool signed in with a subscription (Claude Code with a Claude
  account, Codex with ChatGPT, Gemini CLI with Google) belongs to its provider. The same holds where the request does not come to
  this server's own address: a computer with Evokai Desktop, which calls the provider by itself, and the apps read by the
  [gateway proxy](gateway-proxy.md). For these a `send` rule says what happens (`subscriptions`): `refuse`, the default, or
  `pass`, to their own provider. Evokai Desktop applies the rules from version 0.24; older ones do not know them.
- It does not go back. When none of its models can be reached, the request is refused (502 when they do not answer), never sent
  to the one it was taken from.

*Try a request* shows what would happen to a text with the rules on screen, saved or not: which rule decides, what it found,
who would answer. It runs the same checks as a real request, calls no model and keeps nothing.

The agents of an application have [rules of their own](data-protection.md#rules-on-models).

A model that is throttled, down or refuses the key is [left alone](configuration.md#models-in-trouble) for a while, and the next one
of the rule is asked. When only one is left, the tool gets its answer, the error included.

The usage counts such a request under the model that answered (`ollama:qwen3:8b`), and it counts towards the person's token
caps. A rule written by a newer version that this one cannot read makes the gateway refuse every request until it is replaced.

## Computers with Evokai Desktop

A person can also join from [Evokai Desktop](desktop.md#in-a-company): the same rules, applied on their computer, with
the requests going straight to the provider. The code to join is shown once, with the new key.

| Route, with the person's key | |
| --- | --- |
| `GET {base}/gw/desktop` | `signIn`: whether a computer can join by signing in (no key needed) |
| `POST {base}/gw/desktop/enter` | the computer's own key, for the code the browser brought back and the secret only that computer has (PKCE) |
| `GET {base}/gw/desktop/rules` | with `have` (a `revision`) and `wait` (seconds) it is answered when the rules change; everything that holds for that person: the system's and the gateway's policy, the tools' and their own rules, what the gateway decides for the computers (`desktop`) |
| `POST {base}/gw/desktop/activity` | the computer's state and the counts since the last time: request rows and security events as below, never a text. The same row sent twice is kept once |
| `POST {base}/gw/desktop/mcp` | the MCP servers of the computer's AI tools, names only; nothing is kept while the gateway does not list them |
| `DELETE {base}/gw/desktop?computer=` | the computer has left |

`desktop` on a gateway: `company` (the name people read), `pause` (`true`: they may pause), `chats` (`choice`, `on`,
`off`), `version` (`latest`, `hold`, or a version).

What a computer sends is its word: whoever controls it could send less, or something else. Rows are accepted for the
last 90 days only, always under the person's own name.

## The company's skills

The **Skills** tab of a gateway publishes skills for people's coding tools: a folder with a `SKILL.md` (front matter with
`name` and `description`) and text files beside it. They reach the computers with
[Evokai Desktop](desktop.md#the-companys-skills), which installs them; nothing is offered until an owner publishes the
first one.

- **Only an owner publishes**, offers an older version again, or withdraws a skill: it is instructions for an AI agent on
  people's computers. Each change is in the audit log with the skill's hash.
- **Every file is checked** with the guard's own rules. A password or an access key is refused. Text that reads as an attack on
  the model, or hidden characters, must be looked at and accepted; what was accepted stays written on the version. The check
  is a set of rules, not a review: read what you publish.
- **For everyone, or for some**: a skill is for everyone in the gateway, or only for the people whose rules name it (`skills`).
- **How it arrives** (`install`): `ask`, the default, waits for each person's yes; `auto` installs and updates by itself, and
  tells the person. Who joined before you chose `auto` is asked once on their computer, and until then each skill waits for their yes.

A name has small letters, digits and `-`, at most 64 characters; a skill has at most 50 files besides `SKILL.md` and 1 MB in all.
Versions are never changed; the last 50 are kept. Applications' own skills are another thing: they stay on the server.

| Route | Role |
| --- | --- |
| `GET {gateway}/skills`, `GET {gateway}/skills/{name}?version=` | viewer |
| `POST {gateway}/skills/check`: `{files: [{path, content}]}`, what the check finds and what would run; keeps nothing | operator |
| `PUT {gateway}/skills/{name}`: `{files, note?, everyone?, accept?}`; `skill_secret`, `skill_findings` when refused | owner |
| `PATCH {gateway}/skills/{name}`: `{version?, everyone?}` | owner |
| `PATCH {gateway}/skills`: `{install}` | owner |
| `DELETE {gateway}/skills/{name}` | owner |
| `GET {base}/gw/desktop/skills/{name}?version=`, with the person's key: the files, only of what is offered to them | the person |

`{gateway}` is `/v1/admin/gateways/{id}`.

## All the AI in use

**Gateways, AI use** (`GET /v1/admin/ai-use?days=30`) puts on one page every way AI is used: the people's tools, through
the gateway, the proxy or Evokai Desktop, and the applications' agents. Requests, tokens, hidden values and refusals by
tool, person, gateway and agent; never a text, never an amount. Each login sees the gateways and applications it can see.

### The MCP servers on people's computers

The same page lists the MCP servers in the settings of the AI tools, on the computers with Evokai Desktop
(`GET /v1/admin/ai-use/mcp-servers`): what is read, what is never read and where a block cannot reach is in
[Evokai Desktop](desktop.md#the-mcp-servers-of-the-ai-tools). It is **off** until an owner of the gateway turns it on, because it is
one more thing recorded about people: the **Notice** page has the paragraph to give them.

`PATCH /v1/admin/gateways/{id}/mcp` (owner):

| Field | Meaning |
| --- | --- |
| `inventory` | whether the computers say which servers they have. Off, the list is deleted and the blocked servers go back |
| `new` | what holds for a server nobody decided about: `allow` (the default), `review` (it works, and is marked), `block` |
| `rules` | decisions by server: `remote:<host>`, whatever name each person gave it, or `local:<program>:<name>`; `null` removes one |

A local server is known by its program's name and its own: whoever renames it makes a new one, which `new` decides
about. A host is the same with its default port or a final dot. With `block` for the new ones, only what was allowed works:
a local server is its program and its name, not its arguments, so allowing `local:npx:docs` allows any package a person starts under
that name in their own settings. It does not allow one that a project's `.mcp.json` starts: for `npx`, `docker`, `python` and
the other programs that run what they are told, that is another server, `npx (in a project)`, with its own decision. A server no longer on any computer stays in the list with the
day it was last seen, as long as the gateway's records are kept. A person's servers are in their export and are
deleted with them.

## Records

- **One row per request** (`evokai_gateway_requests`): the gateway, the person (key id and label), the provider, the
  model, input, output and cache tokens read from the stream (Anthropic's `message_start` and `message_delta`
  usage, OpenAI's `response.completed`), the request
  and answer sizes, the time to the provider's first byte and the duration, and the outcome: `forwarded`,
  `upstream_error` (the provider answered an error), `blocked` (with the control), `failed` (the provider could not be
  reached, or its stream broke) or `cancelled` (the tool went away). **No content, and no amount**: the traffic is the
  people's own subscriptions, and the console shows tokens only. `GET /v1/admin/gateways/{id}/usage?days=30`: per
  person, per model, by outcome, and the latest requests. Rows are deleted with the gateway's security events
  (`security_event_ttl_days`, else `EVOKAI_SECURITY_EVENT_TTL_DAYS`).
- **Security events** of the gateway's checks, without a snippet (a gateway keeps no content); the person's label is
  their subject. The console's **Events** page lists them.
- **Audit**: `gateway.create`, `gateway.update` (settings and policy), `gateway.key_create`, `gateway.key_revoke`,
  `privacy.export` and `privacy.erase` (a person's data, with a keyed hash of the person), and the policy's own
  entries.

## The admin API

`/v1/admin/gateways`, with the operator key or a console login (an application's keys never manage gateways):

| Route | Role |
| --- | --- |
| `GET /v1/admin/gateways`: the gateways the caller can see | any |
| `POST /v1/admin/gateways`: `{slug, name, providers, allowed_models?}` | deployment owner |
| `GET /v1/admin/gateways/{id}` (id or slug) | viewer |
| `PATCH /v1/admin/gateways/{id}`: `name`, `status` (`active`, `disabled`), `providers`, `allowed_models`, `tokens_per_day`, `tokens_per_month` (0 removes a cap), `blocked_tools`, `tool_rules`, `desktop`, `security`, `data_protection`, `note`, `force` | owner |
| `GET`/`POST /v1/admin/gateways/{id}/people`, `DELETE .../people/{key_id}` | viewer / operator |
| `PATCH /v1/admin/gateways/{id}/mcp`: the [MCP servers](#the-mcp-servers-on-peoples-computers) of the AI tools | owner |
| `GET /v1/admin/gateways/{id}/profiles`, `PUT` (`items`, whole, in order): the [profiles](#profiles) | viewer / owner |
| `GET /v1/admin/gateways/{id}/people/{key_id}/effective?tool=`: what applies to a person, and where it comes from | viewer |
| `GET /v1/admin/gateways/{id}/model-rules`, `PUT` (`items`, whole), `POST .../model-rules/try`: the [rules on models](#rules-on-models) | viewer / owner / operator |
| `GET /v1/admin/gateways/{id}/usage?days=` | viewer |
| `POST /v1/admin/gateways/{id}/privacy/export`, `POST .../privacy/erase`: `{key_id?, email?}`, one person's data ([privacy](privacy.md#gateway-people)) | operator |

Roles on a gateway are those of an application with its slug (single sign-on roles by slug, `*` for every one). The
console edits a gateway's policy with the application routes (`/v1/admin/security`, `/v1/admin/policy/...`,
`/v1/admin/security/events`, `/v1/admin/audit`) and `X-Evokai-Application` naming the gateway: these are the only
application routes a gateway answers to (any other answers 404). A `PATCH` with `security` or `data_protection` saves a
new policy version through the same path (its tests run first).

## The notice to the people

The **Notice** page fills a template of the notice to the people who use the gateway (art. 4 of the Statuto dei
lavoratori, Law 300/1970; art. 13 GDPR) with the gateway's name, tools and retention: what is recorded and what is
not, the checks, the rights. The purpose and the legal basis are the organisation's to state, in the parts in square
brackets; the template is not legal advice.

## Sizing

Measured with a local fake provider that streams SSE with a ping a second for 40 seconds, Evokai pinned to 2 CPUs
with SQLite, 65 people: 300 concurrent streams of 515 KB requests (60 KB of new text in each, with an e-mail address
and a phone number on every line), new requests arriving at 10 per second. Once warm, the time to the first byte is
13 ms at the median and 18 to 20 ms at p99 through the gateway, against 4 and 10 ms straight to the fake provider:
about 10 ms added at both. The first run after a start is slower (p99 146 ms) while every key is verified once and
the caches fill. A burst of 300 requests at the same instant waits for the CPU (p99 2.6 s, against 0.45 s straight):
size the CPUs for the rate of new requests, not for the number of open streams. Peak resident memory was 743 MB
after the burst.
