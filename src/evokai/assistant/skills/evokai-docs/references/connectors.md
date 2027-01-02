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

# Per-user connections: Microsoft 365, Google Workspace, GitHub, Linear, Notion, Slack

With a **delegated connector** the agent acts as the person in a third-party system: it reads *their* mail, *their*
calendar, *their* files, with *their* permissions, and drafts or creates only after they confirm. Each person connects
their own account once (OAuth 2.0 authorization code with PKCE); Evokai keeps their tokens encrypted, refreshes them,
and deletes them when the person disconnects, when the application revokes all of them, or when the person is erased.

| Connector | Provider | Families and tools | Writes (`writes: true`, always confirmed) |
| --- | --- | --- | --- |
| `microsoft_365` | Microsoft Graph | `mail`: `mail_search`, `mail_read`; `calendar`: `calendar_events`; `files`: `files_search`, `files_read` (OneDrive and SharePoint) | `mail_draft` (a draft in the person's Drafts folder, never sent), `calendar_create_event` |
| `google_workspace` | Gmail, Google Calendar, Google Drive | `mail`: `mail_search`, `mail_read`; `calendar`: `calendar_events`; `files`: `files_search`, `files_read` (Docs, Sheets and Slides exported as text) | `mail_draft` (a Gmail draft, never sent), `calendar_create_event` |

GitHub, Linear, Notion and Slack have no connector of their own: their tools are the harness integrations of the same
name ([capabilities](../capabilities.md)), which act as the signed-in person with that person's connection. They have
no tool families: the provider is the whole grant, and the scopes are the read scopes, plus the write scopes when the
application's OAuth app has `writes: true`.

Every provider is a data definition in `evokai.connections.providers` (endpoints, scopes per family, extra
parameters, how a token is revoked, how the account is named); the flow, the vault and the refresh are the same code
for all of them.

| Provider | Authorization server | PKCE | Client auth at the token endpoint | Tokens | Revocation |
| --- | --- | --- | --- | --- | --- |
| `microsoft365` | Microsoft identity platform (per tenant) | S256 | secret in the form | expire in about an hour, refreshed | none per token (the refresh token ages out) |
| `google` | Google OAuth 2.0 | S256 | secret in the form | expire in an hour, refreshed (`access_type=offline`) | `oauth2.googleapis.com/revoke` |
| `github` | `github.com/login/oauth` (a GitHub App) | S256 | secret in the form; JSON only when asked, and a refusal is a 200 with `error` | a GitHub App's user tokens expire after 8 hours and refresh for 6 months; an OAuth App's never expire (no refresh: a 401 asks to reconnect) | `DELETE api.github.com/applications/{client_id}/grant` with the app's Basic auth (removes the whole authorization) |
| `linear` | `linear.app/oauth` | S256 | secret in the form | expire after 24 hours, refreshed (the refresh token rotates, 30 days) | `api.linear.app/oauth/revoke` |
| `notion` | Notion MCP's own server, `mcp.notion.com` (not the REST API's public integrations, whose tokens the MCP server does not take) | S256 (required) | secret in the form; tokens bound to `resource=https://mcp.notion.com/mcp` | expire after about 8 hours, refreshed (rotating, 180 days at most) | `mcp.notion.com/token` (RFC 7009, with the client's credentials) |
| `slack` | Slack's user-only flow, `slack.com/oauth/v2_user/authorize` and `oauth.v2.user.access` | S256 | secret in the form; a refusal is a 200 with `ok: false` | user tokens (`xoxp-`), never bot tokens; with token rotation on they expire after 12 hours and refresh, without it they last until revoked (a 401 asks to reconnect) | `auth.revoke` with the access token |

## Enable one

```yaml
mcp_servers:
  - name: m365
    connector: microsoft_365
    config:
      client_id: 11111111-2222-3333-4444-555555555555   # the Entra app registration
      client_secret_env: M365_CLIENT_SECRET              # its secret, from the environment
      tenant: contoso.onmicrosoft.com                    # or the tenant id; "organizations" for any work account
      families: [mail, calendar, files]                  # what is offered (and the scopes asked)
      writes: true                                       # mail_draft and calendar_create_event
  - name: google
    connector: google_workspace
    tool_prefix: google_                                 # two providers expose the same tool names
    config:
      client_id: 1234567890-abc.apps.googleusercontent.com
      client_secret_env: GOOGLE_CLIENT_SECRET
      families: [mail, calendar]

agents:
  - name: assistant
    mcp_servers: [m365]
    ...
```

GitHub, Linear, Notion and Slack are configured by the **application's OAuth app**, one per provider: the client id,
the client secret (encrypted with the deployment's key, write-only: never shown again, kept when omitted) and
`writes`. Set it on the console's **Connections** page, with `PUT /v1/admin/connections/{provider}/app`
(`{clientId, clientSecret?, writes}`, `DELETE` to remove; audited without the secret), or in the application file:

```yaml
oauth_apps:
  github: {client_id: Iv23liExample, client_secret_env: GITHUB_OAUTH_SECRET}
  linear: {client_id: "${LINEAR_CLIENT_ID}", client_secret_env: LINEAR_OAUTH_SECRET, writes: true}
  notion: {client_id: "${NOTION_MCP_CLIENT_ID}", client_secret_env: NOTION_MCP_SECRET}
  slack: {client_id: "1234.5678", client_secret_env: SLACK_OAUTH_SECRET}
```

The file's secret (`client_secret_env`, or `client_secret` with a `${VAR}`) is read at bootstrap and stored encrypted;
without a value the stored secret stays.

Then **grant the provider** (connections are off until granted): console **Permissions**, or

```yaml
grants:
  connections: {microsoft365: true, google: true, "microsoft365/files": false, github: true}
```

Grants are per provider (`microsoft365`, `google`, `github`, `linear`, `notion`, `slack`) and, for the two office
providers, per tool family (`microsoft365/mail`, `microsoft365/calendar`, `microsoft365/files`, and the same for
`google`); a family follows its provider. The MCP server and tool grants apply
as for any connector, and without the `confirm` client tool the write tools are not offered at all.

Set **`EVOKAI_PUBLIC_URL`**: the redirect URI is `{EVOKAI_PUBLIC_URL}/v1/oauth/callback` (for example
`https://<your host>/evokai/v1/oauth/callback`). The console's **Connections** page shows it, ready to copy.

## How a person connects

- **In the chat panel** (`@evokai/evokai-ui`): when a tool needs a provider the person has not connected, the turn shows
  a «Connect Microsoft 365» card (a `connect` event: `{provider, title, server}`); the button opens the provider in a
  new window, and the panel confirms the connection with its own session when the provider sends the person back. The panel's **Connections** view lists every provider with its state, account and last use, and a
  **Disconnect** button.
- **From the application's own interface**, with the session token:

  ```http
  GET    /v1/session/connections                       → {connections: [{provider, title, status, account, scopes, families, connectedAt, lastUsedAt}]}
  POST   /v1/session/connections/{provider}/start      {returnTo?} → {provider, authorizeUrl, expiresAt}
  POST   /v1/session/connections/{provider}/complete   {code} → {provider, title, account}
  DELETE /v1/session/connections/{provider}            → 204
  ```

  Open `authorizeUrl` in a window your page opens. After the provider, the browser comes back to the callback, which
  trades the code for the tokens and **holds them**, for ten minutes, under the person who started: they become the
  person's only when the session that started confirms with `complete`. The code reaches only that browser:

  - without `returnTo`, the callback page posts `{type: "evokai.connection", provider, code}` to the window that
    opened it (`postMessage`, to the application's allowed origins only). Check that the message's origin is
    Evokai's, then call `complete` and close the window. The browser client does it with
    `session.connectionCode(event)` and `session.completeConnection(provider, code)`;
  - with `returnTo` (one of the application's allowed origins), the browser goes back there with
    `#evokaiConnection=<provider>:<code>` in the fragment; `connectionCodeFromUrl()` reads it and takes it out of the
    address; confirm it with `session.completeConnection(...)`.

  Five wrong codes drop the held tokens. Then refresh `GET /v1/session/connections`.
- **From Teams or Slack** ([channels](../channels/README.md)): the card is a button with the authorize link, made for
  the person the channel mapped. After the provider, the page shows an eight-digit code that the person sends in
  their own conversation with the assistant; that message confirms the connection (no turn runs for it).
- **The application's backend** (server key): `GET /v1/connections?subject=` and
  `DELETE /v1/connections/{provider}?subject=`.

`status` is `connected`, `expired` (the provider refused a refresh, or refused the token with a 401: the person
connects again) or `not_connected`.

### The harness integrations

The `github`, `linear`, `notion`, `slack` and `google_workspace` integrations act as the signed-in person by default
(`acts_as: person`): they take the person's token from `ConnectionService.person(app, subject, provider)`, which
answers `{connected, token, title, server}` (refreshing the token when it is about to expire), or None when nobody is
signed in or the provider is not configured and granted. A person who has not connected gets the same `connect` card
as with Google; nobody else's token stands in. A 401 from the provider on a tool acting as the person (found in the
error or anything it wraps) goes to `ConnectionService.expired(...)`, which asks the person to connect again at their
next turn; the tool's span records `connection: expired`. A 401 through a shared account marks nobody's connection. `acts_as: application` (the application's own credential, a shared account) stays
the explicit opt-in.

## Security

- **State**: random, single use, valid ten minutes, kept server-side (in the shared state, Redis with several
  instances) together with the application, the subject, the provider, the session's conversation and the PKCE
  verifier. The browser never sees the verifier; a callback cannot be replayed.
- **The person who finishes is the person who started.** The callback carries no session, so whoever opens a link
  completes the provider's page. Its tokens therefore wait for a one-time code that only the returning browser holds,
  confirmed by the session (or the channel conversation) that started the flow: a link sent to someone else connects
  that person's account to nobody.
- **PKCE S256** on every flow, and the client secret on the token request (confidential client). The client secret
  of a connector comes from the environment; the OAuth app's secret is encrypted in the database.
- **Tokens** are encrypted with the deployment's Fernet key (`EVOKAI_ENCRYPTION_KEY`), like MCP secrets; the client
  secret is read from the environment at each use and never stored. Access tokens are refreshed 90 seconds before they
  expire, once per person even with concurrent turns; a refused refresh marks the connection `expired`. A token the
  provider refuses (401) does the same.
- **Least privilege**: only the scopes of the configured families are asked, and write scopes only with `writes`.
  Tools act within what the person can see at the provider.
- **Confirmation**: `mail_draft` and `calendar_create_event` are annotated destructive: the turn always stops for the
  person's confirmation, and server runs (e-mail channel, back-office) never get them. Drafts are never sent by Evokai.
- **Revocation**: «Disconnect», the console's **Revoke all** and the person's erasure delete the tokens, and revoke
  them at the provider its way (the table above): Google, GitHub (the whole authorization of the app), Linear,
  Notion and Slack. Microsoft has no per-token revocation for delegated tokens, so the deleted refresh token simply
  ages out (90 days of inactivity), and an administrator can revoke the person's sessions in Entra if needed. A
  failed revocation is logged and never keeps the tokens.
- **Tokens without expiry** (a GitHub OAuth App, Slack without token rotation) stay usable until revoked; the first
  401 marks the connection `expired`.
- **Erase and export**: the export lists the person's connections (provider, account, scopes, dates; never tokens);
  the erase deletes them.

## What the owner must register

These registrations can only be made by the owner of the tenant, the Google Cloud project, or the GitHub, Linear,
Notion and Slack workspaces. Evokai is fully tested against fakes; nothing works against the real providers until they
exist. Every provider gets the same redirect URI, `{EVOKAI_PUBLIC_URL}/v1/oauth/callback` (the console's
**Connections** page shows it), one per environment (staging, production).

### Microsoft Entra (for `microsoft_365`)

1. **Entra admin center → App registrations → New registration**
   - Name: e.g. «Inkwell Books Assistant».
   - Supported account types: **Accounts in this organizational directory only** (single tenant; set `tenant` to the
     tenant id or domain), or **Accounts in any organizational directory** for several customers' tenants (set
     `tenant: organizations`).
   - Redirect URI: platform **Web**, `{EVOKAI_PUBLIC_URL}/v1/oauth/callback`
     (e.g. `https://inkwell-books.example/evokai/v1/oauth/callback`). Add one per environment (staging, production).
2. **Certificates & secrets → New client secret**; put its value in the secret store as the variable named by
   `client_secret_env` (e.g. `M365_CLIENT_SECRET`). Note its expiry (24 months at most) and rotate before it.
3. **API permissions → Add a permission → Microsoft Graph → Delegated permissions** (only what the families need):

   | Family | Read | With `writes` |
   | --- | --- | --- |
   | always | `openid`, `profile`, `email`, `offline_access`, `User.Read` | |
   | `mail` | `Mail.Read` | `Mail.ReadWrite` (drafts) |
   | `calendar` | `Calendars.Read` | `Calendars.ReadWrite` |
   | `files` | `Files.Read.All`, `Sites.Read.All` | |

   None of these need admin consent by default, so each person consents for themselves the first time. If the tenant
   blocks user consent (common in companies), an administrator clicks **Grant admin consent for <tenant>** once.
   Application permissions are **not** needed: everything acts as the signed-in person.
4. Copy the **Application (client) ID** into `client_id` and the **Directory (tenant) ID** into `tenant`.

### Google Cloud (for `google_workspace`)

1. **Google Cloud console → APIs & Services → Library**: enable the **Gmail API**, **Google Calendar API** and
   **Google Drive API** (only those of the configured families).
2. **OAuth consent screen**
   - User type: **Internal** for a Google Workspace organization (only its users; no Google verification needed),
     or **External** for any Google account.
   - Scopes (only what the families need):

     | Family | Read | With `writes` |
     | --- | --- | --- |
     | always | `openid`, `email`, `profile` | |
     | `mail` | `https://www.googleapis.com/auth/gmail.readonly` | `https://www.googleapis.com/auth/gmail.compose` |
     | `calendar` | `https://www.googleapis.com/auth/calendar.readonly` | `https://www.googleapis.com/auth/calendar.events` |
     | `files` | `https://www.googleapis.com/auth/drive.readonly` | |

   - External apps: `gmail.readonly`, `gmail.compose` and `drive.readonly` are **restricted** scopes: publishing the
     app needs Google's verification and a yearly security assessment. Until then, keep it in **Testing** and add the
     testers' addresses (refresh tokens of testing apps expire after 7 days).
3. **Credentials → Create credentials → OAuth client ID**, type **Web application**, authorized redirect URI
   `{EVOKAI_PUBLIC_URL}/v1/oauth/callback`. Copy the client id into `client_id` and put the secret in the variable
   named by `client_secret_env`.

Then: set the variables in the service's environment (ECS secrets), register the connector, grant the provider, and
try it from the playground: ask the agent to read your mail and press the card.

### Register the OAuth app: GitHub

1. **GitHub → Settings → Developer settings → GitHub Apps → New GitHub App** (under the organization's settings for
   an organization-owned app). A GitHub App, not an OAuth App: its permissions are fine-grained and its user tokens
   expire and refresh.
   - Callback URL: `{EVOKAI_PUBLIC_URL}/v1/oauth/callback` (add one per environment).
   - **Expire user authorization tokens**: on. **Request user authorization (OAuth) during installation**: off.
     **Webhook**: off.
   - Permissions (the scope parameter is ignored for a GitHub App; these are its scopes). Read only by default:
     Repository **Contents**, **Issues**, **Pull requests**, **Metadata**: read-only; Account **Email addresses**:
     read-only. If agents may change data (`writes: true`): **Issues** and **Pull requests** read and write (and
     **Contents** read and write only if they must push).
   - Where can this app be installed: **Only on this account** for one organization.
2. **Generate a new client secret**; copy the **Client ID** and the secret into the console's Connections page (or
   `oauth_apps.github`). Install the app on the organization and choose the repositories it may reach: a person's
   token never reaches more than both the app and the person can.
3. An OAuth App also works (tokens without expiry, the `read:user read:org` scopes, and `repo` with writes, which is
   read and write on every private repository: prefer the GitHub App).

### Register the OAuth app: Linear

1. **Linear → Settings → API → OAuth applications → New** (a workspace admin).
   - Callback URLs: `{EVOKAI_PUBLIC_URL}/v1/oauth/callback`.
   - Public: off (only this workspace), unless several customers' workspaces connect.
2. Copy the **Client ID** and **Client secret** into the console (or `oauth_apps.linear`).
3. Scopes are asked by Evokai: `read`, and `write` with `writes: true`. Access tokens last 24 hours and are refreshed;
   the hosted Linear MCP server takes them as bearer tokens.

### Register the OAuth app: Notion

The hosted Notion MCP server (`mcp.notion.com/mcp`, the one the `notion` integration uses) only takes tokens from its
own authorization server: a public integration of the REST API (`api.notion.com/v1/oauth`) does not work there. Its
clients are registered with dynamic client registration, once per environment, from a terminal:

```bash
curl -s https://mcp.notion.com/register -H 'Content-Type: application/json' -d '{
  "client_name": "Inkwell Books Assistant",
  "redirect_uris": ["https://inkwell-books.example/evokai/v1/oauth/callback"],
  "grant_types": ["authorization_code", "refresh_token"],
  "response_types": ["code"],
  "token_endpoint_auth_method": "client_secret_post"
}'
```

Copy the returned `client_id` and `client_secret` into the console (or `oauth_apps.notion`); keep the response, the
secret is not shown again. There are no scopes: each person picks the workspace on Notion's consent screen and Notion
applies their own permissions; `writes` only matters to the integration's `read_only` filter. Business and Enterprise
workspaces may restrict which MCP clients are allowed (Notion's workspace settings, Notion AI, MCP): allow this one.

### Register the OAuth app: Slack

Only internal apps (or apps published in the Slack Marketplace) may use Slack's MCP server.

1. **api.slack.com/apps → Create New App → From scratch**, in the company's workspace.
2. **OAuth & Permissions**
   - Redirect URLs: `{EVOKAI_PUBLIC_URL}/v1/oauth/callback`.
   - **User Token Scopes** (not bot scopes). Read: `search:read.public`, `search:read.private`, `search:read.im`,
     `search:read.mpim`, `search:read.files`, `search:read.users`, `channels:history`, `groups:history`,
     `im:history`, `mpim:history`, `channels:read`, `groups:read`, `im:read`, `mpim:read`, `users:read`,
     `files:read`, `canvases:read`. With `writes: true` also `chat:write`, `canvases:write`, `reactions:write`.
   - **Token rotation**: on is recommended (tokens expire after 12 hours and are refreshed); without it a token lasts
     until revoked.
3. If the workspace restricts app installs, an admin approves the app (the usual Slack app approval). If the app has
   an IP allowlist (**OAuth & Permissions → Restrict API Token Usage**), add the service's egress addresses.
4. **Basic Information → App Credentials**: copy the **Client ID** and **Client Secret** into the console (or
   `oauth_apps.slack`). Install the app in the workspace if the admins approve apps.

Then, for each of the four: grant the provider (Permissions), enable the integration on an agent with
`acts_as: person` (the default), and try it from the playground: ask for something there and press the card.

# `google_drive`: Google Drive

Search and read files inside the folders you share with the assistant. Read-only (`drive.readonly` scope).

```yaml
mcp_servers:
  - name: drive
    connector: google_drive
    config:
      folders: [1AbCdEfGhIjKlMnOpQrStUvWxYz]   # folder ids (from the folder's URL)
      recursive: true                           # their sub-folders too (default)
      # An OAuth client and a refresh token of the account that owns or shares the folders:
      client_id_env: GOOGLE_CLIENT_ID
      client_secret_env: GOOGLE_CLIENT_SECRET
      refresh_token_env: GOOGLE_REFRESH_TOKEN
      # or a service account (its JSON key in one variable), with the folders shared to its e-mail:
      # service_account_env: GOOGLE_SERVICE_ACCOUNT_JSON
      max_file_chars: 20000
```

Tools: `search_files` (words in names and text, within the folders), `list_folder`, `read_file`.

- Every file is checked before it is read: its parents are walked up to an allowed folder. A file elsewhere is
  refused even when the credential could read it.
- Google Docs and Slides are exported as text, Sheets as CSV; uploaded Word, Excel and PowerPoint files, HTML and
  text files are read as text. Other types (PDF, images) are reported as not readable.

Getting the credentials: create an OAuth client (Desktop or Web) in Google Cloud with the Drive API enabled, then a
refresh token for the `https://www.googleapis.com/auth/drive.readonly` scope (for example with Google's OAuth
playground), and store the three values in your secret store. A service account avoids the refresh token: share
the folders with its e-mail address.

# `imap`: a mailbox

Search and read messages of an IMAP mailbox, in the folders you allow. Without `writes` it is read-only: folders are
opened with EXAMINE and messages fetched with `BODY.PEEK`, so nothing is marked as read, moved or deleted. A
[workflow](../workflows.md#a-new-message) can start from each new message.

```yaml
mcp_servers:
  - name: mailbox
    connector: imap
    config:
      host: imap.example.com
      port: 993
      ssl: true
      username_env: SUPPORT_MAILBOX_USER       # or username: support@example.com
      password_env: SUPPORT_MAILBOX_PASSWORD   # an app password where the provider has them
      folders: [INBOX, Customers]
      max_messages: 20
      max_body_chars: 8000
```

Tools: `list_folders`, `search_messages` (`folder`, `text`, `from`, `since` as YYYY-MM-DD, `unseen`, `limit`;
newest first: uid, from, subject, date), `read_message` (`folder`, `uid`: sender, recipients, subject, date, text,
attachment names; HTML mail is read as text).

## Sort the mail

With `writes: true` four more tools act on one message. They are meant for a workflow's tool steps, after an approval; in
a conversation each one asks for the person's confirmation.

```yaml
      writes: true
      move_to: [Billing, Repairs]                  # the folders a message may be filed into
      forward_to: [billing@example.com, "@repairs.example"]   # the only addresses, or whole domains
      categories: []                               # the only keywords a message may get (empty: any)
      drafts_folder: Drafts
      smtp: {host: smtp.example.com}               # needed by forward_to
```

| Tool | What it does |
| --- | --- |
| `move_message` | Files the message in a folder of `move_to` |
| `label_message` | Flags it, adds a keyword of `categories`, or both |
| `forward_message` | Sends it on, with its attachments, to one address of `forward_to` |
| `save_draft_reply` | Saves a reply in `drafts_folder`, in the message's thread |

- **No tool sends a reply.** A draft leaves only when a person sends it.
- **Nothing in a message becomes a destination.** An address is accepted only when `forward_to` lists it or its domain,
  never when it is the sender, the mailbox itself, or an address of a listed domain that is written in the message.
- `message` is the `ref` of `read_message` or of the workflow's trigger. It finds the message again when somebody moved
  it to another folder of `folders` or `move_to`.
- **A forward does not leave twice.** It is written down before it leaves; a step repeated after a crash finds it done.
  When the connection drops while the server is accepting it, nobody can know whether it left: the step stops and says it
  may already have been forwarded, and a person looks.
- `address`, `aliases` and `display_name` say who the mailbox is (default: `username`): mail from these addresses starts no
  workflow. `authenticated_by` lists the receiving servers whose `Authentication-Results` header says if a sender is
  genuine; without it the sender is shown as not checked.

Search terms travel as IMAP quoted strings without line breaks, so a term cannot add commands. Messages carry
personal data: grant the server only to agents that need it, and keep `max_body_chars` small.

# `microsoft_files`: SharePoint and OneDrive

Search and read files inside allowed folders of a SharePoint document library or a OneDrive, through Microsoft
Graph with an app registration (client credentials). Read-only.

```yaml
mcp_servers:
  - name: policies
    connector: microsoft_files
    config:
      tenant_id: 00000000-0000-0000-0000-000000000000
      client_id: 11111111-1111-1111-1111-111111111111
      client_secret_env: GRAPH_CLIENT_SECRET
      site_id: contoso.sharepoint.com,<site guid>,<web guid>   # the site's default library
      # or drive_id: b!xxxx                                     # a specific library or a OneDrive
      folders: [/Policies, /HR/Handbook]                        # paths in that drive
      max_file_chars: 20000
```

Tools: `search_files` (within each folder), `list_folder` (a folder or a folder inside one), `read_file`.

- A file is read only when its folder is one of `folders` or below one; anything else is refused.
- Word, Excel and PowerPoint files are read as text (no conversion service), as are text, CSV, JSON and HTML files.

Permissions: give the app registration Microsoft Graph **application** permission `Sites.Selected` (and grant it
read on the site) or `Files.Read.All`, with admin consent. Store its client secret in your secret store.

# `microsoft_mail`: a Microsoft 365 mailbox

Search and read the messages of one Microsoft 365 mailbox, usually a shared one, through Microsoft Graph with an app
registration. Nobody signs in, so a [workflow](../workflows.md#a-new-message) can watch it day and night. For the mailbox of
the person who is talking, use [`microsoft_365`](connections.md) instead.

```yaml
mcp_servers:
  - name: support
    connector: microsoft_mail
    config:
      tenant_id: 00000000-0000-0000-0000-000000000000
      client_id: 11111111-1111-1111-1111-111111111111
      client_secret_env: GRAPH_CLIENT_SECRET
      mailbox: support@example.com
      folders: [Inbox]                       # Parent/Child for a folder inside another
      # to sort the mail, after an approval:
      writes: true
      move_to: [Billing, Repairs]
      forward_to: [billing@example.com, "@repairs.example"]
      categories: []                         # the only Outlook categories a message may get (empty: any)
```

The tools and their rules are those of [`imap`](imap.md#sort-the-mail): `list_folders`, `search_messages`, `read_message`
and, with `writes: true`, `move_message`, `label_message`, `forward_message` and `save_draft_reply`. No tool sends a reply.
Drafts and forwards are the ones Outlook would write, with the thread and the quoted message. When the answer to the
creation of a draft is lost on the way, a second draft may be left in the drafts folder: nothing is sent twice.

## What to register

An Entra app registration with **application** permissions and admin consent: `Mail.Read` to read, `Mail.ReadWrite` to
file, flag and save drafts, `Mail.Send` as well to forward. Store its client secret in your secret store and list the
variable in `EVOKAI_CONNECTOR_SECRET_ENVS` ([secrets](README.md#secrets)).

These permissions reach **every** mailbox of the organisation until you limit them. Limit the app to this mailbox in
Exchange Online with
[RBAC for Applications](https://learn.microsoft.com/exchange/permissions-exo/application-rbac), and then do not also
consent to the same permissions for the whole organisation in Entra: the two add up. Application access policies, the older
way, still work.

# `openapi`: REST APIs

Point it at an OpenAPI 3 document and pick operations: each becomes a tool whose arguments are the operation's path,
query and header parameters plus, when it takes one, a JSON `body` (local `$ref`s are resolved).

```yaml
mcp_servers:
  - name: orders
    connector: openapi
    config:
      spec_url: https://api.shop.example/openapi.json      # or spec: {...}, or (config file only) spec_file
      base_url: https://api.shop.example/v1                # default: the document's first server
      operations: [listOrders, getOrder, addNote]
      allowed_hosts: [api.shop.example]                    # default: the base URL's host
      auth: {header: Authorization, prefix: "Bearer ", secret_env: ORDERS_API_TOKEN}
      # or: auth: {query: api_key, secret_env: ORDERS_API_KEY}
      headers: {X-Client: evokai}                          # fixed extra headers, never secrets
      writes: true                                         # needed for addNote (a POST)
```

- **GET and HEAD read.** Any other method changes data: it is offered only with `writes: true`, and every call waits
  for the user's confirmation.
- **Hosts.** Calls go only to `allowed_hosts`; redirects are never followed; path parameters are URL-encoded, so a
  value cannot climb out of its path segment. The document and every call go to public addresses only, unless the
  operator allows a private host (`EVOKAI_OUTBOUND_PRIVATE_ALLOW`); cloud metadata addresses never.
- **`spec_file`** (a `.json`, `.yaml` or `.yml` path on the service's disk) is accepted only from the operator's
  config file: the admin API refuses it.
- **Credential.** Sent as a header (with `prefix`) or a query parameter, from the environment; the parameter the
  document declares for it is hidden from the model.
- The answer reaches the model as `{status, body}` (JSON when the API answers JSON), clipped to `max_result_chars`.

# `sql`: SQL databases

Postgres, MySQL/MariaDB, SQLite, SQL Server: any database SQLAlchemy reaches asynchronously. The agent never writes
SQL: it asks for rows of an allowed table with structured filters, or for grouped figures, and the connector builds
the statement from the table's reflected columns, with every value a bound parameter. Every read runs in a read-only
transaction (Postgres: `SET TRANSACTION READ ONLY` and a statement timeout; SQLite: `query_only`) that is rolled back.

```yaml
mcp_servers:
  - name: crm
    connector: sql
    config:
      dsn_env: CRM_DATABASE_URL        # e.g. postgresql+asyncpg://reader@db:5432/crm (postgres://... works too)
      tables: [public.customers, public.invoices, reporting.*]
      hidden_columns: {public.customers: [email, phone, tax_code]}
      row_limit: 100                    # 1-1000
      timeout_seconds: 10
      queries:                          # optional: SQL you wrote, offered as tools with typed parameters
        overdue_by_city:
          description: Overdue invoices of the customers of a city, oldest first.
          sql: >
            SELECT c.name, i.number, i.due_date, i.amount FROM public.invoices i
            JOIN public.customers c ON c.id = i.customer_id
            WHERE i.status = 'overdue' AND c.city = :city ORDER BY i.due_date
          params: {city: string}        # string, integer, number, boolean, date
      writes: false                     # true adds insert_row and update_rows for write_tables
      write_tables: []
```

| Key | Meaning |
| --- | --- |
| `dsn_env` | Environment variable with the database URL. Use a database user with read rights only (and write rights on `write_tables` when `writes` is on). |
| `tables` | Allowed tables: `name`, `schema.name` or `schema.*`. Anything else is invisible. |
| `hidden_columns` | Per table, columns never read, filtered on or shown. |
| `row_limit` | Most rows any call returns (`more: true` says there were more). |
| `queries` | Named queries: one `SELECT`/`WITH` statement each, no `;`, no data-changing keywords, `:name` parameters. |
| `writes`, `write_tables` | Opt-in writes, only to these tables, each one confirmed by the user. Updates need filters. |
| `subject_columns`, `shared_tables` | Per table, the column that holds the person a row belongs to; tables every person may read whole. See [rows of one person](#rows-of-one-person). |
| `connect_timeout_seconds`, `tcp_user_timeout_seconds`, `keepalives_idle_seconds`, `keepalives_interval_seconds`, `keepalives_count` | Postgres (asyncpg) only, all off by default: a connection whose network path died fails in seconds instead of about 15 minutes. The same options as the service's own database, with the same meaning ([dead database connections](../configuration.md#dead-database-connections)); for example `10`, `15`, `30`, `10`, `3`. |

Tools: `list_tables`, `describe_table`, `query` (columns, filters with `eq ne lt le gt ge like in is_null not_null`,
`order_by`, `limit`), `aggregate` (`group_by`, metrics `count sum avg min max`), `query_<name>` per named query, and
with writes `insert_row`, `update_rows`.

TLS: put the driver's own option in the URL (asyncpg: `?ssl=require`).

## Rows of one person

The connector reads with the database user of `dsn_env`, the same for every person who talks to the agent: without
more, anyone who may use the agent can read every row of every allowed table. When rows belong to people, set
`subject_columns`:

```yaml
      tables: [public.orders, public.prices]
      subject_columns: {public.orders: customer_ref}   # the column that holds the session's subject
      shared_tables: [public.prices]                     # read whole by everyone
      queries:
        my_total:
          description: The person's total.
          sql: SELECT sum(amount) AS total FROM public.orders WHERE customer_ref = :subject
```

- Every `query`, `aggregate`, `insert_row` and `update_rows` on a table of `subject_columns` gets
  `column = <subject>`, where the subject is the one the application gave the session token. The model's own filters
  are added to it, never in its place; an insert gets the person's value, and a value for another person is refused.
- Once `subject_columns` is set, a table that has no entry and is not in `shared_tables` is neither listed nor read.
- Every named query must use `:subject`; it is bound to the person and never asked of the model.
- A call with no person (a server run or workflow with no subject) is refused on those tables.

The value is compared as written: store the subject your application uses for its session tokens (an id, not a display
name).
