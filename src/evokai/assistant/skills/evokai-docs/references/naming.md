# Names, ids and descriptions

Everything a person names in the console (an application, a gateway, an agent, an MCP server, a skill, a prompt or
prompt module, a knowledge base, a workflow, a channel, an eval case, a policy test, a key, a voice) has:

- a **stable id**, a uuid that never changes, a rename included;
- a **name** a person can change;
- an optional **description**: plain text, 1,000 characters at most (a skill's goes into prompts and may have
  1,024; a workflow's is part of its definition and may have 2,000). Lists show it shortened, editors in full, and the
  config file and the console's export carry it.

## Stable ids

Agents, prompts and workflows are stored one row per version. Each has a stable id shared by all its versions:
`id` in `GET /v1/admin/agents`, `/v1/admin/prompts` and `/v1/admin/workflows`. Every other resource is one row,
and that row's `id` is its stable id. A skill keeps its id when its text changes.

Wherever a route takes a name in its path, the id works too:

| Kind | Routes that take the name or the id |
|---|---|
| agent | `/v1/admin/agents/{ref}` (PUT, PATCH, DELETE, `types`, `versions`, `evals`), session tokens' `agent`, the OpenAI-compatible `model`, `/v1/agents/{ref}/run` |
| MCP server | `/v1/admin/mcp-servers/{ref}` |
| skill | `/v1/admin/skills/{ref}` |
| prompt | `/v1/admin/prompts/{ref}` |
| knowledge base | `/v1/admin/knowledge/{ref}` and its documents |
| workflow | `/v1/admin/workflows/{ref}`, `/v1/workflows/{ref}/runs`, `/v1/workflow-hooks/{application}/{ref}` |
| channel | `/v1/admin/channels/{kind}/{ref}`, `/v1/channels/{application}/{kind}/{ref}/...` |
| eval case | `/v1/admin/agents/{agent}/evals/cases/{ref}` |

The public addresses of channels and workflow webhooks also take the application's id in place of its slug. An
outside system that calls Evokai is best given ids: a rename never breaks them.

## Renaming

Every kind has `PATCH` on its own path, with its name or id, and the body `{"name"?: ..., "description"?: ...}`:

```
PATCH /v1/admin/agents/support            {"name": "help-desk"}
PATCH /v1/admin/mcp-servers/{id}          {"description": "The shop's order API"}
PATCH /v1/admin/keys/{id}                 {"name": "CI runner"}         # a key's name is its label
PATCH /v1/admin/application               {"name": "Inkwell Books", "description": "..."}
PATCH /v1/admin/gateways/{gateway_id}     {"name": "...", "description": "..."}
PUT   /v1/admin/policy/tests/{id}         {"name": "...", "description": "...", ...}
```

The answer has `id`, `name`, `description`, `before` (the old name, when it changed) and `references`: one line for
each thing that followed the new name. A rename is one transaction and is recorded in the audit log as
`<kind>.rename` with the names before and after; a new description as `<kind>.describe`. A name another resource of
the kind has is refused (409 `name_taken`, a retired agent's name included), and so is a name that breaks the kind's
rule (400 `invalid_name`): agents, MCP servers and channels take letters, digits, `-` and `_`; skills and prompts
also `.`; knowledge bases and workflows lower-case letters, digits, `-` and `_`; the others any short text.

### What follows the new name

What is part of the live configuration follows:

| Renamed | What follows |
|---|---|
| agent | every version of it (the active one gets a new version that differs only by its name, published at once); other agents' `handoff_to` and `subagents`; workflow agent steps and event triggers; channels; open conversations; eval cases and runs; memories |
| MCP server | agents' `mcp_servers`; workflow tool steps; its grants and its tools' grants (`server/tool`); knowledge base connector sources |
| skill | its files; agents' `skills` and `preload_skills`; its grant |
| prompt or module | every version of it; agents' `prompt` and `modules`; open conversations' module choices and pinned versions; its grant |
| knowledge base | its documents (they belong to its id); agents' `knowledge.bases`; its grant; e-mail channels that file attachments into it |
| workflow | every version of it (the active one gets a new version); its runs and approvals |
| channel, eval case, key, policy test, application, gateway, voice | nothing else names them |

An agent or workflow that names the renamed resource gets a new active version with the new name (a version still
waiting for its red team run is changed in place). Those versions are published at once, whatever the red team gate
says: only a name changed.

What only records the past keeps what it recorded: usage, traces, security events, the audit log, closed
conversations, eval results and older versions of a definition. Ask rules name tools, never agents or servers: they
need nothing.

### Callers that use the name

Some callers outside Evokai address a resource by its name, and must switch to the new name, or better to the id:

- **agents**: a backend minting session tokens (`agent`), a client of the OpenAI-compatible API (`model`), a server
  run (`/v1/agents/{name}/run`), an A2A client. The console warns before it renames.
- **channels**: the provider calls an address with the channel's name (the mail webhook, the Teams bot's messaging
  endpoint, the Slack app's URLs). Point it at the new address, or at the one with the channel's id.
- **workflows** with a webhook trigger: the caller's address has the workflow's name.

An application's **slug** never changes: config files, single sign-on rules (`EVOKAI_SSO_ROLES`), the gateway proxy's
default gateway, `EVOKAI_BOOTSTRAP_APPS` and public addresses use it. Its **name** is what people read, and is what a
rename changes. Gateways are the same.

An agent's **name** is what people and callers use, and what a rename changes. Its **title** is optional: the label a
chat panel or an A2A card shows instead of the name. A knowledge base's title is the same.

### Resources of the config file

The config file (`EVOKAI_CONFIG_FILE`) is applied at every start and finds what it declares by name: rename a resource
it declares in the file too, or the next start creates it again under its old name. The console marks agents saved
from the file.

## Descriptions

A description is optional, plain text, and never part of what an agent or a prompt does, with two exceptions that
come from what they are: a skill's description is how a model decides to load it (required, it goes into prompts), and
a knowledge base's tells the agent when to search it.

An agent's description is kept with the agent, not in its definition: changing it makes no new version and needs no
red team run. `PUT /v1/admin/agents/{name}` takes a `description` beside the definition; `PATCH` changes it alone. A
prompt's description is part of its versions (a new one is saved as the next version), and a workflow's is part of its
definition.

In the config file the application, MCP servers and agents take a `description` (left out, the stored one stays);
skills, prompts, knowledge bases and workflows have theirs already. The console's export writes the application's,
the MCP servers' and the agents'.
