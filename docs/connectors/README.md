# Ready connectors

An application gives its agents tools through MCP servers. When the data lives in a database, a REST API, Google
Drive, SharePoint or a mailbox, it does not need to write a server: Evokai ships **connectors**, MCP servers it runs
itself, enabled by configuration.

| Connector | Reads | Writes (opt-in) | Guide |
| --- | --- | --- | --- |
| `sql` | Rows and grouped figures of allowed tables, named queries | Insert and update in `write_tables` | [sql.md](sql.md) |
| `openapi` | The GET operations you select from an OpenAPI document | The other selected operations | [openapi.md](openapi.md) |
| `google_drive` | Search and read files in allowed folders | None | [google-drive.md](google-drive.md) |
| `microsoft_files` | Search and read files in allowed SharePoint or OneDrive folders | None | [microsoft-files.md](microsoft-files.md) |
| `imap` | Search and read messages in allowed folders | File, flag and forward a message, save a draft reply | [imap.md](imap.md) |
| `microsoft_mail` | The same for a Microsoft 365 mailbox, as the application | The same | [microsoft-mail.md](microsoft-mail.md) |
| `microsoft_365` | The connected person's Outlook mail, calendar, OneDrive and SharePoint files | Mail drafts, calendar events | [connections.md](connections.md) |
| `google_workspace` | The connected person's Gmail, Google Calendar and Drive | Gmail drafts, calendar events | [connections.md](connections.md) |

The last two are **delegated**: each person connects their own account (OAuth with PKCE) and the tools act as them,
with their permissions; the others act with the application's own credentials.

### One credential for everyone

`sql`, `openapi`, `google_drive`, `microsoft_files`, `imap` and `microsoft_mail` act with the application's credential, the same for every
person who talks to the agent. They do **not** narrow what they return to that person: anyone who may use the agent can
ask for every row of an allowed table, every allowed operation, every file of an allowed folder, every message of an
allowed mailbox folder. Give them only data every user of the application may see, or limit them:

- `sql`: `subject_columns` limits a table to the rows of the person the turn is for (the session's subject), on every
  read and write, and refuses tables without one unless they are in `shared_tables` ([sql.md](sql.md#rows-of-one-person)).
- The others have no per-person filter: point them at data that is not personal, or use a delegated connector or your
  own MCP server called with the person's credential (`auth: forward_user`).

## Enable one

In the application's config file, a connector is an MCP server with `connector` and `config` instead of `url`:

```yaml
mcp_servers:
  - name: crm
    connector: sql
    config:
      dsn_env: CRM_DATABASE_URL            # the URL comes from this environment variable
      tables: [public.customers, public.invoices]
      hidden_columns: {public.customers: [email, phone]}
      row_limit: 100

agents:
  - name: assistant
    model: eu.anthropic.claude-haiku-4-5-20251001-v1:0
    mcp_servers: [crm]
    instructions: Answer from the CRM. Never invent figures.
```

The same with the admin API (`PUT /v1/admin/mcp-servers/crm` with `{"connector": "sql", "config": {...}}`), or in
the console: **MCP servers**, **Add server**, kind **Ready connector**. `GET /v1/admin/connectors` lists the kinds
with the JSON Schema of their configuration; `evokai connectors list` prints the same.

## The rules every connector follows

- **Read-only by default.** Tools that change data exist only with `writes: true`. They are annotated destructive,
  so a turn stops with a `confirm` event and runs them only on the user's approval; server runs never get them.
- **Grants apply.** A connector is an MCP server of the application: the console's Permissions page grants or
  revokes it and each of its tools (`crm/query`), and without the `confirm` client tool its write tools are not
  offered at all.
- **Secrets only from the environment.** Keys ending in `_env` name environment variables of the service (from your
  secret store, e.g. ECS secrets). A configuration with a secret in clear (`password`, `token`, `secret`, `dsn`,
  `api_key`...) is refused, by the API and at start. Which variables a connector may read is the operator's choice:
  see [secrets](#secrets).
- **Addresses.** Every address a connector calls (an OpenAPI document and API, an IMAP host) must resolve to a
  public address unless the operator allows it, the same rule as MCP servers' URLs
  ([addresses applications choose](../security.md#addresses-applications-choose)).
- **Bounded.** Each connector reaches only what you list (tables, operations and hosts, folders) and returns at most
  `max_result_chars` (12,000 by default) per call.
- **Fail soft.** A connector that cannot reach its system answers the model with an error message; the turn goes on.

## Secrets

A connector's configuration names environment variables; the operator decides which of them a connector may read:

- **`EVOKAI_CONNECTOR_SECRET_ENVS`** lists them, by name or pattern (`["CRM_DATABASE_URL", "ORDERS_*"]`). A
  configuration saved through the admin API (the console, `PUT /v1/admin/mcp-servers/{name}`) may name only listed
  variables, and with an empty list none. Once the list is set, a connector reads nothing else at run time either,
  whichever way its configuration was saved.
- **Say whose each variable is** when the deployment has several applications: `crm:CRM_API_KEY` is only for the
  application `crm` (checked when a connector is saved), and `crm:CRM_API_KEY@api.crm.example` also goes only to that
  host (the OpenAPI and IMAP connectors, whose host is in their configuration; checked at every call). A plain name can
  be used by every operator of every application, and sent to any host their connector names.
- **Reserved variables are never given**, whatever the list says: Evokai's own settings and keys (`EVOKAI_*`), cloud
  credentials (`AWS_*`, `AZURE_*`, `ARM_*`, `MSI_*`, `IDENTITY_*`, `ECS_*`, `GOOGLE_APPLICATION_CREDENTIALS`), model
  and speech providers' keys (`OPENAI_*`, `ANTHROPIC_*`, `GEMINI_*`, `MISTRAL_*`, `HF_*`, `ELEVENLABS_*`, ...),
  telemetry, `DATABASE_URL`, `REDIS*`, `POSTGRES*` and the like (`RESERVED_ENV_PREFIXES` in
  `evokai/connectors/base.py`). A connector can therefore never send the signing key to an API of the application's
  choice, nor read Evokai's own database.
- **Upgrading**: without a list, connectors that the operator's config file declares keep working (a warning
  `connector_secret_env_unlisted` names each variable read); set the list to the variables your connectors use, and
  rename any that falls under a reserved prefix.

## Try a configuration outside Evokai

```bash
# connector.yaml: {connector: sql, config: {dsn_env: CRM_DATABASE_URL, tables: [customers]}}
evokai connectors check connector.yaml          # validates it and lists its tools
evokai connectors serve connector.yaml --port 8790 --token-env CONNECTOR_TOKEN
                                                # a standalone MCP server (Streamable HTTP) at /mcp
```

`serve` is for another agent runtime or a quick test; inside Evokai connectors run in process.
