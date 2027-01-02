# The proxy

The [gateway's](gateway.md) base URL door works for tools that can be pointed at another address (Claude Code, Codex).
Claude Desktop (Chat, Cowork, its Code tab), ChatGPT, GitHub Copilot, Microsoft 365 Copilot, Gemini, Le Chat, Grok,
Cursor, Windsurf, Amp and Kiro cannot, and Codex signed in with ChatGPT is
simpler to leave as it is. The **proxy** (the console's **Proxy** page; `evokai proxy` on the command line) applies
the same gateway rules to those apps: it is a TLS-inspecting forward proxy that PCs reach through a PAC file, limited to the AI providers' hosts and to the
organisation's accounts.

!!! warning "Preview, not yet for every employee"
    The proxy reads every request an app sends to the AI providers it serves (it stores none of it). Before turning it
    on for employees the organisation needs its own agreements and notices: see the
    [legal checklist](#legal-checklist-italy). `evokai proxy` starts only once a deployment owner has recorded that
    the checklist is complete (the console's **Proxy** page). The format watch comes in a later release; every adapter
    but those for Claude and Codex is best effort, not measured.

This page is for the administrators who run the proxy and decide its rules. Setting up the PCs (Intune, macOS, Linux,
each tool, the providers' IP allowlists) is on [Proxy: setting up the PCs](gateway-proxy-setup.md); the
console's **Gateways → Connect → Company network** shows the same steps with this deployment's values.

## The whole picture

```
                       company network or the internet                                 the providers
 PC (managed by Intune or another MDM)
 ├─ root certificate of the proxy, trusted         ┌───────────── Evokai ─────────────┐
 ├─ PAC: AI hosts -> proxy, the rest direct ──────>│ API      /proxy.pac, /proxy/ca.crt│
 │                                                 │          console, gateways, people│
 ├─ Claude Desktop, ChatGPT, Copilot ── CONNECT ──>│ evokai proxy  (own process,       │── fixed egress IP ──> claude.ai
 ├─ Claude Code, Codex (HTTPS_PROXY) ── CONNECT ──>│   same image, same database)      │                       api.anthropic.com
 └─ https://evokai.check (answered by the proxy)   │   reads, checks, records, refuses │                       chatgpt.com ...
                                                   └───────────────────────────────────┘
                                         the providers' IP allowlists accept the organisation's
                                         accounts only from the egress IP: no way around the proxy
```

- **The PC** trusts the proxy's root and sends only the AI providers' hosts to the proxy (the PAC), and the
  [other sites](#other-sites-block-or-pass-unread) an administrator lists. Nothing else of its traffic passes through
  Evokai.
- **The proxy** opens TLS for those hosts, learns which company account sends each request, applies the policy of
  that person's gateway, records usage and security events without content, and passes the answer on as it streams.
- **The API** serves the PAC and the root certificate, and the console where people, gateways, the proxy's settings
  and its status are managed.
- **The providers** accept the organisation's accounts only from the proxy's egress address, where they offer an IP
  allowlist. That is what makes the proxy the only way in, also for a laptop off the company network.

## How it works

```
PC (Claude Desktop, Claude Code)                     evokai proxy                       provider
  PAC: AI hosts -> proxy ---- CONNECT claude.ai:443 ---> refuses any host outside the
                                                         catalogue (403)
                         <--- TLS with a leaf minted --- intermediate CA with Name
                              for claude.ai                Constraints
  POST .../completion  -------------------------------> adapter reads the new text,
                                                         gateway checks, verdict --------> forwarded (or rewritten)
                       <----------------- streamed as it arrives <------------------------ answer
```

- **Own process, same image.** `evokai proxy` runs from the image of the API, on the same database, as its own app
  with 2 or more replicas ([recommended topology](#recommended-topology)). The network engine
  is [mitmproxy](https://mitmproxy.org) (MIT) used as a library behind one module (`evokai.gateway.proxy.engine`),
  pinned in the `evokai[proxy]` extra that the published images include.
- **Only the catalogue.** A `CONNECT` to any host outside the catalogue gets 403: the proxy is never an open proxy
  (the [AI services](#ai-services-block-them-by-group) an administrator blocks are refused, and the
  [other sites](#other-sites-block-or-pass-unread) they list are blocked or passed unread).
  Today's catalogue for Anthropic: `api.anthropic.com`, `claude.ai`, `*.claudeusercontent.com`, `claude.com`, and
  `platform.claude.com` (Claude Code's OAuth token answer is read for its account, and no token is logged or kept; what
  the console there writes is masked like any other write, and an administrator may block it, sign-in excepted). OpenAI: `chatgpt.com`, `api.openai.com`. GitHub
  Copilot: `*.githubcopilot.com`, `copilot-proxy.githubusercontent.com`, and `api.github.com` for identity only
  (`GET /user`, `/copilot_internal/user` and `/copilot_internal/v2/token` are read for the account; everything else
  there passes unread and unmasked). Gemini (`google`): `gemini.google.com` and its two upload hosts. Le Chat (`mistral`):
  `chat.mistral.ai`. Microsoft 365 Copilot (`microsoft`): `m365.cloud.microsoft`, `copilot.cloud.microsoft`,
  `copilot.microsoft.com`, `copilot.com`, `*.copilot.com`, and on `substrate.office.com`, which Outlook and Teams share, only Copilot's paths. Grok (`xai`):
  `grok.com`. Cursor (`cursor`): `*.cursor.sh`, `cursor.com`. Windsurf (`windsurf`): `*.windsurf.com`, `*.codeium.com`. Amp
  (`amp`): `ampcode.com`. Kiro (`kiro`): `*.kiro.dev` and Amazon Q's hosts. A CA made before a host joined the catalogue does
  not cover it: the PAC leaves that host out until a new CA is made and distributed (`evokai proxy init-ca`).
  A provider is intercepted when it is enabled on an active gateway and this build has adapters for it; any other host is refused, never tunnelled unread. Static
  assets and updates (`downloads.claude.ai`, `s-cdn.anthropic.com`,
  `assets-proxy.anthropic.com`) pass without opening TLS when a PC sends them.
- **Streaming.** Answers are passed on as they arrive, never buffered (Cowork's event stream never ends). Request bodies
  are read whole only on the paths an adapter inspects, up to `EVOKAI_PROXY_MAX_BODY_MB` (default 32); above that the
  request is refused with a readable message (fail closed).
- **Limits on what is held.** A sender the proxy does not know may send 2 MB on a path that is read. All the PCs' bodies
  waiting for a decision take at most 16 times `EVOKAI_PROXY_MAX_BODY_MB` (a request over that is asked to try again),
  a quarter of it for unknown senders: give the proxy's container more memory than that. Headers over 256 KB, a
  connection that asks for nothing in 60 seconds and a WebSocket message over `EVOKAI_PROXY_MAX_BODY_MB` are closed. A
  write that takes more than 20 seconds to check is refused (2 for an unknown sender).
- **A request goes where it says.** One whose `Host`, `CONNECT` and TLS name differ gets 421; one with two different
  logins, or a path that can be read in two ways, 400; an upgrade to
  anything but a WebSocket, 426. If a check fails, the request is refused, never passed unread.
- **Upstream TLS** is verified against the public roots.
- **A tunnel names one host.** A connection is passed without opening TLS only when both the `CONNECT`'s host and the
  name the client asks for in TLS (SNI) are tunnelled: a `CONNECT` to a host that is read cannot become a tunnel by
  naming another host.

### AI services: block them by group

Evokai comes with a list of almost 300 AI services: what each is for, the company behind it, the country that company is
based in and its addresses (`GET /v1/admin/ai-services`). On the **Proxy** page, *Blocked AI services* chooses among them:

| Choice | What it blocks |
|---|---|
| *Block all the other AIs* (`all`) | every service of the list |
| a part of the world (`regions`: `cn`, `eu`, `us`, `other`) | the services whose company is based there; `eu` is the European Economic Area |
| a kind (`kinds`: `chat`, `search`, `writing`, `images`, `voice`, `meetings`, `coding`, `agents`, `companions`, `developer`) | the services that do that |
| one service (`services`) | that service |
| an exception (`allowed`) | nothing: it stays open whatever the groups say |

- **The country is where the company is based**, not where it processes what a person writes: for that, read the
  service's own terms.
- **New services follow the choice.** A group is kept as a group: when a version of Evokai adds a service to the list, the
  groups that include it block it.
- **What is in use stays open.** The services of a provider that an active gateway enables are not blocked by a group, only
  one by one. When no gateway enables it any more, the groups block it like the others.
- **What is read is read.** On the hosts the proxy reads, the gateway's own rules decide, whatever is blocked here. It is
  decided host by host: with OpenAI enabled, a block on the OpenAI API leaves `api.openai.com` to those rules and refuses
  `platform.openai.com`. A provider that your CA does not cover yet is not read, so a block on it holds.
- **What programs are built on stays open**: model APIs and model hosts, such as Hugging Face, are blocked only by the
  kind `developer` or one by one. Where people publish sites of their own with an AI builder (`*.lovable.app`,
  `*.hf.space`) is not in the list: the builder is, those sites are not. An address shared with something else is not in the list: Bing, Google Search and Baidu's
  search are not blocked, with the AI answers they show, and neither are the clouds' general addresses.
- **How.** As a site with the action `block`, below: the PAC sends the service's addresses to the proxy, which refuses
  them without opening TLS, so no new certificate is needed and the browser shows its own connection error. Attempts are
  counted per service over 7 days. A site listed under *Other sites* wins over this list.
- **A list is never complete.** It knows the services by their addresses: one it does not know stays reachable, and so
  does an AI inside another product. Add what is missing under *Other sites*.

It can be set in the environment too: `EVOKAI_PROXY_BLOCK_AIS`, for example `{"all": true, "allowed": ["deepl"]}`. The same
list blocks services on the computers with Evokai Desktop, without this proxy:
[On a person's computer](desktop.md#the-other-ais).

### Other sites: block or pass unread

Besides the AI services, an administrator may list other sites, each with an action:

| Action | The PAC | The proxy | Recorded |
|---|---|---|---|
| `block` | sends the host to the proxy (every scheme, never `DIRECT` even with the `direct` fallback) | refuses the `CONNECT` (403) | an attempt counted |
| `pass` | sends the host to the proxy over HTTPS only (plain HTTP stays direct) | tunnels it without opening TLS, port 443 only | an attempt counted |

- **What it is for.** `block` keeps other AI services the company does not allow (a chat assistant, a search
  assistant) off the company PCs; `pass` makes a site's use visible (how often, from which PCs) without reading it,
  and lets a tool that sends every host to the proxy (`HTTPS_PROXY`) reach it.
- **The browser shows a generic error.** The proxy never opens a listed site's TLS, so it cannot show a page inside
  it: a blocked HTTPS site fails in the browser with a connection error (Chrome's `ERR_TUNNEL_CONNECTION_FAILED`, for
  example), not a company message. Tell people which services are blocked. A command-line tool shows the proxy's 403
  text ("blocked by the company's policy").
- **No new certificate.** Neither action opens TLS, so the CA's Name Constraints stay as they are. Reading what a
  person sends to a new site would need an adapter for its format and a CA that may sign for it: not part of this
  feature.
- **Syntax.** An exact name (`chat.example.com`) or every subdomain of a domain (`*.example.com`). As the catalogue's
  wildcards and the PAC's `dnsDomainIs`, **`*.example.com` does not match `example.com` itself**: list both when both
  are used. An exact site wins over a wildcard, and a longer wildcard over a shorter one. Names are kept lowercase,
  without a trailing dot, in IDNA form (`xn--...`).
- **Refused** (400, with the code): a name that is not a host name (`proxy_site_invalid`), an IP address
  (`proxy_site_ip`), a wildcard over a public suffix such as `*.com`, `*.co.uk` or `*.github.io`
  (`proxy_site_suffix`, the obvious cases, not the whole Public Suffix List), an action other than `block` or `pass`
  (`proxy_site_action`), a site that covers the check host, a host of the catalogue to `pass`, or a host of a provider
  that a gateway enables to `block` (`proxy_site_catalogue`), the same site twice (`proxy_site_duplicate`), more than 500 sites
  (`proxy_sites_too_many`).
- **A provider of the catalogue** that no gateway enables can be blocked like any other site. If a gateway enables it
  later, it is read, and the block stays in the list and holds again once the provider is turned off.
- **Counted, not logged per request.** Each proxy instance counts the attempts per site entry and day in memory and
  writes them with its heartbeat every 10 seconds (`proxy.status:<host name>` in the console settings table), so a
  burst of connections writes no row; it reads them back at start, and the console sums every instance's (a replica
  that is gone still counts until its days are past the 7). The proxy's log names the host, the action and the PC's
  address at most once per site, action and address every 5 minutes. No URL, no content: they are inside TLS. The
  console shows the attempts of the last 7 days per site.
- **Where it is set.** `EVOKAI_PROXY_SITES` (JSON, `[{"host": "chat.example.com", "action": "block"}]`; entries it
  cannot hold are skipped with a warning), or the console's **Proxy** page, whose list overrides the
  environment's (below). The proxy applies a change within 30 seconds; PCs when they read the PAC again (it is served
  with `max-age=300`, and browsers keep it for their own time).

### Certificates

`evokai proxy init-ca` creates a root (ECDSA P-256, ten years) and an intermediate (three years) with **X.509 Name
Constraints**: the intermediate may sign only for `api.anthropic.com`, `claude.ai`, `claudeusercontent.com`,
`claude.com`, `chatgpt.com`, `api.openai.com`, `githubcopilot.com`, `copilot-proxy.githubusercontent.com`,
`api.github.com` and the check host `evokai.check`, and for no IP address. A stolen intermediate key cannot impersonate
any other site: TLS clients reject a certificate for `example.com` under it (a test checks this with
`openssl verify`). The proxy refuses to start with an intermediate that has no Name Constraints.

```
evokai proxy init-ca --out ./proxy-ca --org "Example Org"
```

| File | What to do with it |
|---|---|
| `root.crt` | Distribute to the PCs (Intune trusted certificate profile, macOS configuration profile, `NODE_EXTRA_CA_CERTS` for Claude Code). The API serves it at `/proxy/ca.crt`. |
| `intermediate.crt` | The intermediate and the root: `EVOKAI_PROXY_CA_CERT` (proxy and API). |
| `intermediate.key` | `EVOKAI_PROXY_CA_KEY`, for the proxy process only: store it as a secret (Azure Key Vault) and delete the file. |
| `root.key` | Needed only to issue a new intermediate. Keep it offline. |

Leaf certificates are minted per host and kept in memory; a leaf names only the host the PC asked for.

### Who is asking (passive identity)

The proxy never calls a provider with a person's credentials. It keys each request on **the credential the request
actually sends** and binds that credential to the account that a provider's own answer to it named, when that answer
passes through. What a request says about itself (an account id in its body, a token's claims) is never enough on its
own: a person cannot claim a colleague's account by writing the colleague's id.

| Surface | Key in each request | Bound by |
|---|---|---|
| claude.ai (Chat, Cowork, titles) | the `sessionKey` cookie, read from every `cookie` header (HTTP/2 splits them) | `GET claude.ai/api/account` answered for that cookie (Desktop calls it at start) |
| Claude Code (Desktop's Code tab, the CLI) | the OAuth access token in `Authorization` (or an API key in `x-api-key`) | `GET api.anthropic.com/api/oauth/profile` answered for that token (Claude Code after signing in), or the token answer that issued it (`POST platform.claude.com/v1/oauth/token`, Claude Code's token refresh) |
| Cowork's bridge (files read on the PC) | none of its own: the Cowork session (`cse_...`) its opening request names | the session cookie that used that session on claude.ai with a 2xx answer; only with `EVOKAI_PROXY_ADDRESS_IDENTITY=on`, else the identity seen last from the same PC address |
| Codex, ChatGPT (`chatgpt.com`, `api.openai.com`) | the ChatGPT login's JWT in `Authorization` | its own claims (the user, their e-mail, the ChatGPT account `chatgpt_account_id`), once the provider answered a request that needs that login |
| GitHub Copilot (best effort) | the Copilot token in `Authorization` | the GitHub token that minted it (`GET api.github.com/copilot_internal/v2/token`) |

- **One rule for every app.** A login is bound only by an answer that came from the provider's own host, over verified
  TLS, to a request that needs that login. The proxy's own refusals, a page open to visitors and a WebSocket that only
  opened bind nothing. Until then a token's claims are shown as `<name> (unconfirmed)`: the company's rules apply to
  the request, but it is counted for the token, never for the person it names.
- **Claude Code.** The account uuid Claude Code sends in `metadata.user_id` is a hint: a request whose token is bound
  to another account is refused, also in `record` (`proxy.unidentified` with the rule `account_mismatch`). Of the token answer only
  `account`, `organization` and a digest of the new `access_token` are read; the refresh token is never read, and no
  token is logged or kept. A CLI signed in before it went through the proxy is recognised at its next token refresh
  (access tokens last hours) or after signing out and in.
- **Codex and ChatGPT** need no identity answer: every request carries the ChatGPT login's JWT. Its signature is
  checked against the keys OpenAI publishes at `auth.openai.com`, which the proxy must reach: a login OpenAI did not sign names
  nobody (`proxy_login_forged` in the log), and one signed with a key that is not published counts only once the provider
  accepted it. When the keys cannot be read (`proxy_openai_keys_not_read`) the rule below decides alone. Until the provider answered a request that needs the login (a 2xx answer, or
  a model's answer on a WebSocket) they stand for the request in hand only and nothing is stored: a forged token is
  refused upstream and binds nothing. Once accepted, the token's digest is bound to its claims, and the same token cannot claim another account later. An OpenAI API key
  names nobody: such requests are unidentified.
- **GitHub Copilot** (best effort, not measured): the person's GitHub token is bound to the account by `GET
  api.github.com/user` or `/copilot_internal/user` (login, the e-mail when it is public, the organisations), and the
  Copilot token that `GET /copilot_internal/v2/token` mints from it inherits that binding (keyed on the whole token,
  never on the `tid` it states). A GitHub account without a public e-mail is found by a gateway person whose label is
  `github:<number>`, the account's number: a login can be given up and taken by someone else. The event of a refused
  request names it.

Only a digest of each key is stored (`evokai_gateway_proxy_identities`) with the e-mail, account and organisation,
and an expiry 30 days after its last use (its organisation counts for 14 days after the provider last named it, whatever the use). The e-mail maps to a gateway person: give each person their work e-mail
(`POST /v1/admin/gateways/{id}/people` with `{label, email}`; one live key per e-mail across every gateway). A person
whose label is their e-mail is found too. A person just added is recognised within 30 seconds.

- **Organisation.** A claude.ai request names its organisation in its path and in `x-organization-uuid` (each one
  named must be allowed; claude.ai itself refuses an organisation the session is not a member of); an Anthropic API
  request is of the organisation its token's profile named; a Codex or ChatGPT request, of the ChatGPT account its JWT
  names; a Copilot request, of the GitHub organisations `/copilot_internal/user` listed (one allowed is enough). When
  `allowed_orgs` lists organisations for the provider, a request of any other one is refused ("account outside the
  company") whatever the rest, with a `proxy.org_refused` event. An account that left an organisation loses it at the
  next answer that lists none. **An organisation the proxy cannot tell is refused
  too** (fail closed; the event's organisation is empty, shown as `-`): an identified account whose answers named no
  organisation, for example. Two exceptions: a write that only the `mask` adapter reads (it is masked, never a model
  request), and a request with no binding at all, which the `unidentified` setting decides (so `record` stays an
  explicit choice: in `record`, such a request passes on the default gateway).
- **Unidentified.** No binding yet, or an e-mail in no gateway: `unidentified = block` (the default) refuses with a
  message to restart the app or contact IT (`proxy.unidentified` event); `record` lets the request through on the
  **default gateway** (`EVOKAI_PROXY_DEFAULT_GATEWAY`, a slug or an id), recorded as `unidentified <e-mail>`: that
  gateway's rules, records and retention apply. **Without a default gateway, `record` blocks.**
- **Apps that name nobody.** Microsoft 365 Copilot's token names the person; Microsoft signs it for its own service
  and nobody else can check the signature, so the name counts only once Microsoft accepted the login. Gemini, Le Chat, Grok, Cursor, Windsurf, Amp and
  Kiro name nobody the proxy can read: with `EVOKAI_PROXY_ADDRESS_IDENTITY=on` they are attributed to the account seen last
  from the same PC, otherwise their requests are unidentified.
- **Events need a gateway.** A proxy event (`proxy.format_unknown`, `proxy.org_refused`, `proxy.unidentified`) goes to
  the person's gateway, else the default gateway; without either it is only logged.

These settings come from the environment (`EVOKAI_PROXY_ALLOWED_ORGS`, `EVOKAI_PROXY_UNIDENTIFIED`,
`EVOKAI_PROXY_DEFAULT_GATEWAY`, `EVOKAI_PROXY_SITES`, `EVOKAI_PROXY_BLOCK_AIS`), and the console setting `proxy` overrides them. A deployment
owner sets it on the console's **Proxy** page (`PUT /v1/admin/proxy/settings` with `{"allowed_orgs":
{"anthropic": ["<org uuid>"]}, "unidentified": "block", "default_gateway": "<slug or id>", "sites": [{"host":
"chat.example.com", "action": "block"}], "block_ais": {"regions": ["cn"]}}`; `DELETE` goes back to the environment). Each change writes an audit row
(`proxy.settings`, `proxy.settings_reset`); the proxy reads it within 30 seconds, and the API's PAC follows at once. A
default gateway left empty in the console means none, even when `EVOKAI_PROXY_DEFAULT_GATEWAY` is set. `sites` left
out of a save keeps the list saved before (or, with none saved, `EVOKAI_PROXY_SITES`); sent, even empty, it replaces
it. `block_ais` works the same way.

### Identity and its limits

What the proxy knows about a request is what the provider's own answers told it about the account. That is reliable
for attribution, and it has limits an administrator should know:

- **An account, not a human.** The proxy names the company account signed in to the app. Someone using a
  colleague's unlocked PC, or a shared account, is recorded as that account.
- **Learned, not asked.** A binding exists only after an app made one of the identity calls through the proxy
  (Desktop at start, Claude Code at sign in or token refresh). An app already running when the PC was put behind
  the proxy is unidentified until it is restarted; with `unidentified = block` its people read a message that says
  so.
- **The e-mail must match.** A person is found by the work e-mail given on the gateway's People page (or a label
  that is that e-mail; for GitHub Copilot, the label `github:<number>` when the account's e-mail is not public).
  An account whose e-mail is in no gateway is unidentified, and so is an OpenAI API key (it names nobody).
- **Organisations, where the provider states them.** claude.ai requests carry their organisation, Claude Code's
  comes from its token's profile, a ChatGPT login's token carries its account id (`chatgpt_account_id`), and
  GitHub's identity answers list the account's organisations. With `allowed_orgs` empty for a provider, personal
  accounts of that provider are not refused by the organisation check; the providers' IP allowlists do not stop them
  either (they apply to the organisation's accounts only). Set `allowed_orgs` for every provider in use, and keep
  `unidentified = block` with it: in `record`, an account the proxy never bound passes on the default gateway.
- **A credential, not a claim.** A binding names the credential an app sends (a session cookie, an OAuth token, a
  login's JWT, a Copilot token), learned from the provider's answer to that credential. What a token claims before the
  provider answered is recorded as `(unconfirmed)` and takes nothing from the person's limits; the provider refuses a
  forged one, and nothing is bound.
- **The bridge is best effort.** Cowork's file reads carry no credential of their own: they get the person of the
  Cowork session their opening request names, learned when that person's claude.ai session used it (shared by every
  replica through the database). Where the bridge names its session (path, query or a header) is still to be verified
  with Desktop: a bridge that names none is unidentified, and with `unidentified = block` its file reads are replaced
  by the refusal.
- **An address is nobody, by default.** Behind Azure Container Apps' TCP ingress every connection reaches the proxy
  from the environment's Envoy (measured: `100.100.0.x` addresses, never the PC's), and behind a NAT many PCs share one
  address. So an address stands for no identity unless `EVOKAI_PROXY_ADDRESS_IDENTITY=on`, which only fits a proxy that
  sees each PC's own address. On, the identity seen last from an address stands for it for 15 minutes (the bridge's
  last resort, the check page), shared by the replicas through the database, and the status page counts "PCs seen"
  (network addresses with a recognised person; PCs behind one address count once). Off, "PCs seen" shows `-`.

### In the console

- **Gateways → People**: each person's work e-mail, set when the person is added and editable later (one live key
  per e-mail across every gateway; `PATCH /v1/admin/gateways/{id}/people/{key_id}` with `{label, email}`, audited as
  `gateway.key_update`).
- **Gateways → Connect → Company network**: the PAC address, the root certificate (PEM and DER), the proxy's address,
  the apps served now, the setup steps per system and per tool with this deployment's values and copy buttons, a
  ready macOS configuration profile, the providers' IP allowlists with the egress address, the PAC fallback and the
  check page. The values come from `GET /v1/admin/proxy/setup` (any console login that sees a gateway; nothing in it
  is secret).
- **Proxy** (deployment owners, and single sign-on operators of every gateway, `*`): the
  [legal checklist](#recording-the-checklist) and whether it is recorded (a warning while a proxy runs without it),
  whether the proxy runs,
  the last 24 hours (PCs, people, accounts, model requests per surface, unidentified requests), format alerts
  (`proxy.format_unknown`, and `input.unread` for what could not be read) and refused organisations (`proxy.org_refused`) of the last 7 days, the settings
  above, and the other sites with their action and attempts over the last 7 days, with suggested AI services to add
  in one click (`GET /v1/admin/proxy`, its `sites`). Each proxy instance (each replica) reports every 10 seconds in
  the console settings table (`proxy.status:<host name>`) with its state and open connections: `running`,
  `draining` (it got SIGTERM), `stopped` (it exited cleanly, shown at once) or `silent` (no report for 30 seconds: it
  died). A replica that stopped or went silent stays listed for an hour; its row is deleted once it holds no attempts
  of the last 7 days.
- **Gateways → Notice**: once the proxy is configured, the staff notice template says that the proxy reads all the
  PC's traffic to the AI providers and stores none of its content.

### Adapters and refusals

Each surface has an adapter. It finds the text that is new in a request (the newest user turn and the tool results
since the previous assistant message, as the base URL door does), the model, and how to refuse where the person will
read it. The checks are the gateway's own: provider enabled, model allowed, data protection, rate and token caps,
`input.size`, `input.secrets`, `pii.model`, `scope` (RE2 only). In `enforce` a check refuses; in `monitor` it records.
With `gateway.action: mask` ([masking](gateway.md#masking-instead-of-refusing)), `input.secrets` and `pii.model` mask
the request and restore the answer on the adapters that know their format (the **Masking** column); every other
adapter refuses as before, and its refusal adds that the app's format cannot be masked. Nothing is ever sent unmasked
because an adapter cannot mask.
The person's own e-mail and name are never a `pii.model` finding in their own requests (Claude Code puts the
person's e-mail in its context); anyone else's still are.

| Adapter | Matches | Refusal | Masking (`gateway.action: mask`) | Status |
|---|---|---|---|---|
| `anthropic.messages` | `POST api.anthropic.com/v1/messages` | a synthetic assistant answer in the public format (SSE when `stream`, JSON otherwise) | masked and restored (SSE and JSON, text and `tool_use` input) | verified with the Claude Code CLI; measured in Desktop's Code tab |
| `anthropic.count_tokens` | `POST .../v1/messages/count_tokens` | `{"input_tokens": <estimate>}`, not forwarded | masked (the answer is a count) | tested with fixtures |
| `claude.chat` | `POST claude.ai/api/organizations/{org}/chat_conversations/{id}/completion` (gzip JSON) | the prompt is rewritten to make the real model repeat the refusal; attachments and files are dropped | refuses: claude.ai keeps the conversation and shows it again outside the answer | tested with fixtures; to verify with Desktop |
| `claude.cowork` | `POST claude.ai/v1/code/sessions/{id}/events` | each user event that breaks the policy becomes a visible marker and the instruction | refuses (same reason) | tested with fixtures; to verify with Desktop |
| `claude.bridge` | WebSocket `bridge.claudeusercontent.com`, the app's JSON-RPC results | the result is replaced by a notice the agent relays | refuses (a file's content goes to the agent, not to a model answer) | tested with fixtures; to verify with Desktop |
| `claude.rpc` | `POST claude.ai/claudeai-rpc/<package>.ConversationService/PerformAction` (protobuf), how the site sends a message since December 2026 | the message is rewritten to the instruction and what was attached is dropped; any other action gets an error | refuses (same reason) | Evokai Desktop alone puts the values back; tried on the site with an account on 2026-12-31 |
| `openai.codex_ws` | WebSocket `chatgpt.com/backend-api/codex/responses` (and `api.openai.com/v1/responses`), each `response.create` from Codex; the warm-up (`generate: false`) is read and masked like the others but is not a model request | the person's input is rewritten to make the real model repeat the refusal, and an offending tool output becomes a notice carrying the same instruction; refusals before the checks (format, account, organisation) drop the message and answer Codex with a synthetic event sequence in the public Responses streaming format | masked and restored on the WebSocket (placeholders kept for the connection, since the server keeps the history) | verified with the Codex CLI 0.167.2 |
| `openai.responses_http` | `POST chatgpt.com/backend-api/codex/responses`, `POST api.openai.com/v1/responses` (Codex without WebSocket) | a synthetic answer in the public Responses format (SSE when `stream`, JSON otherwise) | masked and restored (SSE and JSON, text and function call arguments) | verified with the Codex CLI 0.167.2 |
| `openai.chatgpt` | `POST chatgpt.com/backend-api/conversation` (ChatGPT on the web and the desktop app) | the newest user message's parts are rewritten to the instruction; its attachments are dropped | refuses (best effort format, server-side history) | the answer's format read in the site's public scripts, not measured with an account |
| `openai.chatgpt_guest` | `POST chatgpt.com/unauth-mweb/conversation/updates` (the page of visitors without an account), a form with `prompt` | the message is rewritten to the instruction; its pictures are dropped | refuses (same reason) | recorded on the site without an account on 2026-12-31 |
| `openai.chatgpt_ws` | WebSocket `ws.chatgpt.com`, on which an answer may arrive | none: the person's text is in the request | Evokai Desktop alone reads it, to put the values back | read in the site's public scripts, not measured |
| `gemini.session` | `POST gemini.google.com`, the page's form that carries a message (the answer comes on another request) | the message is rewritten to the instruction; with a file attached, an error | refuses (same reason) | Evokai Desktop alone puts the values back; tried on the site with an account on 2026-12-31 |
| `github.copilot_chat` | `POST *.githubcopilot.com/chat/completions`, and `/responses`, `/v1/messages` | a synthetic answer in the request's format: OpenAI chat completion chunks (JSON when not streaming), Responses events, Anthropic Messages events | refuses (best effort, not measured) | best effort, not measured |
| `github.copilot_completions` | `POST .../v1/engines/{engine}/completions` or `.../completions` on the Copilot hosts (inline suggestions): `prompt`, `suffix` and every other text of the body, with the model it names | an empty completion (no suggestion) and a security event, one per file every few minutes; not a usage row and not rate limited, but none once the person's token cap is used up | refuses (no suggestion) | best effort, not measured |
| `anything` | every `POST`, `PUT`, `PATCH` and WebSocket message of the apps that publish no format (Microsoft 365 Copilot, Gemini, Le Chat, Grok, Cursor, Windsurf, Amp, Kiro): the texts are found in JSON, forms, protobuf, gRPC and Connect messages. The new ones are those the person has not sent yet | an error in the transport's own shape (gRPC status, Connect, Amazon or JSON); a WebSocket message is dropped; a stream is closed | refuses (nobody published the format) | tested with fixtures, no real account |
| `model` | a write no adapter above reads, to a model: any on `api.openai.com` (`/v1/chat/completions`, `/v1/embeddings`, batches), and the model endpoints of `api.anthropic.com` (message batches, `/v1/complete`) and of the Copilot hosts | an error in the provider's own shape (403) | refuses; the person, the models (each one a batch names), the limits and the record are those of any model request | tested with fixtures |
| `mask` | any other `POST`, `PUT`, `PATCH` on the other intercepted hosts (titles carry the text) | matched values become `[bloccato]` (secrets, and personal data when `pii.model` is enforced); sign-in paths and fields holding credentials are left alone | unchanged: always `[bloccato]`, for good | tested with fixtures |

On a person's own computer, [Evokai Desktop](desktop.md#chats-and-editors) uses these same adapters and
also masks `claude.chat`, `openai.chatgpt` and `anything`: it is there when the conversation is read again, so the values can come
back.

**Why Codex is rewritten.** The real model answers the instruction, so Codex shows the refusal as its own reply and
the conversation goes on server side (`previous_response_id`) without the blocked text: the server keeps the rewritten
input, never the original. It was verified with the Codex CLI (a prompt, and a file read by a tool), as was the
synthetic answer for refusals that must not reach the server at all.

**A format nobody knows.** When an app changes its format, its adapter no longer finds the message. The request's texts are
then looked for as `anything` does and pass the same checks, with a `proxy.format_unknown` event so that the adapter gets
updated. What cannot be read at all (a compression, an encrypted or a binary body) and the pictures and files inside a
request follow `input.unread`: `off` lets them through, `monitor` (the default) lets them through and records them, `enforce`
refuses ("format not recognised by the company policy"). Set it on the gateway, for a tool or for a person, or as a minimum in
the system policy. An unread request still needs a known person, an allowed organisation and an allowed tool. Two things of an
app's own envelope are neither read nor recorded, because changing them would break the app: its bare numbers, and the fields named as
a credential (`access_token`, `password`). Inside what the person writes, pastes or attaches both are read.

**Fail closed.** A failure of the checks themselves (a database outage) refuses.

**Streams.** Cursor sends a conversation as one request that does not end before its answer begins. Its messages are checked
one by one as they pass, with the rules only: the local model of the `strong` level is not asked there. One that must not go
closes the connection.

The refusal speaks the gateway's language (English or Italian, from its locale) and never repeats the value that
matched: "🪄 Evokai · ✋ Richiesta bloccata dalla policy aziendale: il contenuto include un segreto o una credenziale. Toglila e
riprova. Per dubbi: l'IT." A gateway may set its own `contact` and replace any text (`proxy_messages`) in its settings.

### Records

One usage row per model request, as the base URL door, with its **surface** (`desktop_chat`, `desktop_cowork`,
`desktop_code`, `claude_code`, `web_chat`, `codex`, `chatgpt`, `copilot`): tokens when the answer carries them
(Anthropic's `message_start` and `message_delta`, the Responses `response.completed`, the chat completions `usage`;
none for claude.ai Chat, Cowork and ChatGPT, recorded without tokens), timings and outcome. A Codex request on the
WebSocket is recorded when the server's `response.completed` passes (status 101, the upgrade's). Security events
as the door, never content. Records are written off the request's path.

## PAC, root certificate and the check page

- `GET {base}/proxy.pac` (public, on the API): the catalogue's hosts of the served providers, the listed sites
  (`block` on every scheme, `pass` on HTTPS only) and `evokai.check` go to `EVOKAI_PROXY_PUBLIC_ADDRESS`, everything
  else direct. Exact names are tested before domains (`host == "..."`, then `dnsDomainIs(host, ".domain")` from the
  longest), as the proxy matches them. The API keeps the providers and sites for 30 seconds and forgets them when the
  console saves the setting. `EVOKAI_PROXY_PAC_FALLBACK=block` (default) names only the
  proxy; `direct` adds `DIRECT` for when the proxy cannot be reached. 404 until the address is set.
- `GET {base}/proxy/ca.crt` (`?format=der` for DER): the root, read from `EVOKAI_PROXY_CA_CERT`. The API never reads
  the CA's key.
- `https://evokai.check` (through the proxy): the proxy answers it itself: whether the PC goes through the proxy, whether
  its certificate is trusted, and, with `EVOKAI_PROXY_ADDRESS_IDENTITY=on`, the identities seen lately from that PC
  (e-mail masked) with their gateway.

**Which fallback.** With `block` an unreachable proxy stops the AI apps on every PC: nothing goes around the policy,
and people notice at once. With `direct` the apps keep working and go straight to the providers, without checks,
records or the organisation check, until the proxy is back. Choose `direct` only together with the providers' IP
allowlists (which refuse those direct requests anyway, so the choice then only changes the error people see) or
when availability matters more than the policy for a while. `block` is the default.

## Run it locally

```bash
uv sync --extra proxy                     # mitmproxy (the images already have it)
evokai proxy init-ca --out /tmp/proxy-ca
export EVOKAI_PROXY=on \
  EVOKAI_PROXY_CA_KEY=/tmp/proxy-ca/intermediate.key \
  EVOKAI_PROXY_CA_CERT=/tmp/proxy-ca/intermediate.crt \
  EVOKAI_PROXY_PORT=3128
evokai proxy                              # same EVOKAI_DATABASE_URL as the API; it does not migrate
```

`evokai proxy` refuses to start, with the reason, unless `EVOKAI_PROXY=on`, the gateway module is on, a constrained
CA is configured and a deployment owner has [recorded the legal checklist](#recording-the-checklist) (locally:
`curl -X PUT $BASE/v1/admin/proxy/legal -H "Authorization: Bearer $OPERATOR_KEY" -d '{"items": ["workers", "notice",
"dpia", "retention", "access", "ca_key"]}'`). Then, with a gateway that enables Anthropic and a person whose e-mail is the account's:

```bash
HTTPS_PROXY=http://127.0.0.1:3128 NODE_EXTRA_CA_CERTS=/tmp/proxy-ca/root.crt claude -p "reply only: ok"
```

Nothing on the PC changes: no system trust store, no system proxy. For Claude Desktop the organisation sets the PAC
(`egressProxyPacUrl` or the system proxy) and the root through its device management.

Codex (with a gateway that enables OpenAI) takes the root from `CODEX_CA_CERTIFICATE` (else `SSL_CERT_FILE`):

```bash
HTTPS_PROXY=http://127.0.0.1:3128 CODEX_CA_CERTIFICATE=/tmp/proxy-ca/root.crt codex exec "reply only: ok"
```

## Recommended topology

```
                                   ┌─ proxy app: `evokai proxy`, 2+ replicas ─┐
PCs ── CONNECT, TCP port 3128 ───> │ own identity, the CA key, TCP probes    │── fixed egress IP ──> providers
 │                                 └──────────────┬───────────────────────────┘
 │                                                │ one Postgres (and Redis, for exact per minute caps)
 └── HTTPS: /proxy.pac, /proxy/ca.crt ──> API app (console, gateways; no CA key)
```

- **Its own app or process.** Run `evokai proxy` from the same image as its own deployment (on Container Apps: its own
  container app with the command `evokai proxy`), never inside the API's process or container. A proxy restart or
  scale-out then never touches the API, and the API never needs the CA key.
- **TCP ingress on the proxy's port.** PCs speak to the proxy as an explicit HTTP proxy (`CONNECT`), which an HTTP
  ingress cannot carry: give the proxy a TCP ingress on `EVOKAI_PROXY_PORT` (3128). External only when PCs off the
  company network must reach it (with the providers' IP allowlists, that is what keeps a laptop at home on the
  policy); internal when every PC comes through the company network or a VPN. TCP ingress hides the PC's address from
  the proxy: keep `EVOKAI_PROXY_ADDRESS_IDENTITY` off ([More than one replica](#more-than-one-replica)).
- **Who may reach the port.** The proxy asks no password: whoever reaches it goes out from the address the providers'
  allowlists trust. Without a list it serves private addresses only. An external port needs the list of the company's networks, `EVOKAI_PROXY_CLIENTS`, or, where the
  ingress hides the PC's address, the same list on the ingress (Container Apps: IP restrictions).
- **Its own identity, the CA key only there.** The proxy's managed identity reads the intermediate CA's key (a Key
  Vault secret, referenced as `EVOKAI_PROXY_CA_KEY`) and the secrets it needs to start: `EVOKAI_DATABASE_URL`,
  `EVOKAI_SIGNING_KEY`, `EVOKAI_ENCRYPTION_KEY`. The API's identity must not be able to read the CA key; the API gets
  only `EVOKAI_PROXY_CA_CERT` (public: the intermediate and the root). The proxy needs no operator key, single sign-on
  secret, model or voice key and never migrates the database (`EVOKAI_AUTO_MIGRATE` off): leave them out of its app.
- **2 or more replicas.** Decisions keep no state of their own; set a minimum of 2 replicas so a restart or a deploy
  never stops the AI apps of every PC (with the PAC's `block` fallback they would stop), and add Redis when the
  requests per minute cap must be exact across replicas.
- **Probes and shutdown.** TCP probes on the proxy's port for liveness, readiness and startup. The platform's grace
  period must be longer than `EVOKAI_PROXY_DRAIN_SECONDS` (25 against Container Apps' 30 by default), so a replica
  finishes open requests before it is killed.
- **Where the PAC is served.** By the API, at `{base}/proxy.pac` and `{base}/proxy/ca.crt` (public, nothing secret),
  with `EVOKAI_PROXY_PUBLIC_ADDRESS` set **on the API** to the address PCs use for the proxy (the TCP ingress's host
  name and port, or a DNS name of the company's pointing at it) and `EVOKAI_PROXY_EGRESS_IPS` to the proxy's egress
  addresses for the console. The proxy itself serves only `evokai.check`.
- **A fixed egress address.** Route the proxy's outbound traffic through a NAT gateway (or a firewall) with a fixed
  public address, and put that address in the providers' IP allowlists.

## Settings

| Variable | Default | Meaning |
|---|---|---|
| `EVOKAI_PROXY` | `off` | `on` lets `evokai proxy` start |
| `EVOKAI_PROXY_PORT` | `3128` | the explicit proxy's port |
| `EVOKAI_PROXY_LISTEN_HOST` | `0.0.0.0` | the address it binds |
| `EVOKAI_PROXY_CA_KEY`, `EVOKAI_PROXY_CA_CERT` | | the intermediate's key, and its certificate followed by the root (PEM or file path) |
| `EVOKAI_PROXY_CLIENTS` | `[]` | JSON, the networks whose PCs may use the proxy: `["203.0.113.0/24"]`; empty means private addresses only, none of the internet. It looks at the address the proxy sees |
| `EVOKAI_PROXY_MAX_BODY_MB` | `32` | the largest body read on an inspected path |
| `EVOKAI_PROXY_PUBLIC_ADDRESS` | | `host:port` in the PAC |
| `EVOKAI_PROXY_PAC_FALLBACK` | `block` | `block` or `direct` |
| `EVOKAI_PROXY_EGRESS_IPS` | | the proxy's public egress addresses, comma separated: shown in the console for the providers' IP allowlists (informational) |
| `EVOKAI_PROXY_UNIDENTIFIED` | `block` | `block` or `record` (`record` needs a default gateway, else it blocks) |
| `EVOKAI_PROXY_DEFAULT_GATEWAY` | | the gateway (slug or id) of unidentified requests in `record` |
| `EVOKAI_PROXY_ALLOWED_ORGS` | `{}` | JSON, per provider: `{"anthropic": ["<org uuid>"], "openai": ["<ChatGPT account id>"], "github": ["<organisation login>"]}` |
| `EVOKAI_PROXY_SITES` | `[]` | JSON, the [other sites](#other-sites-block-or-pass-unread): `[{"host": "chat.example.com", "action": "block"}, {"host": "*.example.org", "action": "pass"}]` (at most 500) |
| `EVOKAI_PROXY_BLOCK_AIS` | `{}` | JSON, the [AI services](#ai-services-block-them-by-group) blocked: `{"all": true, "regions": ["cn"], "kinds": ["companions"], "services": ["deepseek"], "allowed": ["deepl"]}`, every key optional |
| `EVOKAI_PROXY_CONTACT` | IT | who people should ask, in refusals |
| `EVOKAI_PROXY_LOCALE` | `en` | the language of refusals tied to no gateway |
| `EVOKAI_PROXY_ADDRESS_IDENTITY` | `off` | `on` lets a PC's address stand for the identity seen last from it (the bridge's last resort, the check page, "PCs seen"); only where the proxy sees each PC's own address, never behind Container Apps' TCP ingress or a shared NAT |
| `EVOKAI_PROXY_DRAIN_SECONDS` | `25` | on SIGTERM, how long open connections may finish after the proxy stops accepting new ones (keep it under the platform's grace period) |

### More than one replica

Every instance of `evokai proxy` is stateless for the decisions: bindings, Cowork sessions, the console setting, the
gateways and (with address identity on) the identity per address are in the shared database, so any replica decides
any request the same way, and a PC may land on another replica at each connection. What each replica keeps only in
memory is a cache (30 seconds to 5 minutes, or 5 seconds for an unknown key) and its own counts of the listed sites,
written with its heartbeat. Two things use the shared state (`EVOKAI_REDIS_URL`) and are per process without it:
a gateway's **requests per minute** cap (each replica counts its own, so a person may get up to one cap per replica;
the daily and monthly token caps are read from the database, every replica within 30 seconds), and events written
once per subject every few minutes (the same alert may appear once per replica). Run 2 or more replicas with Redis
when the per minute cap matters.

- **Draining.** On SIGTERM a replica stops accepting connections at once, lets the open ones (tunnels, streams,
  WebSockets) finish for `EVOKAI_PROXY_DRAIN_SECONDS`, writes a last heartbeat saying it stopped and exits; a second
  signal stops it at once. Cowork's event stream never ends: it is cut at the drain's end, and the app reconnects
  to another replica.
- **Records.** Usage rows and events are written off the request's path; at most 5,000 are pending per process, and
  past that a record is dropped and counted (`evokai.gateway.writes_dropped`) rather than holding memory while the
  database is down.
- **Metrics.** With `EVOKAI_OTEL_ENABLED=true` (and `EVOKAI_OTEL_EXPORTER`, as for the API) the proxy exports, as the
  service `<EVOKAI_SERVICE_NAME>-proxy`: `evokai.proxy.verdicts` (requests and WebSocket messages an adapter read, by
  `adapter` and `outcome`: `forwarded`, `rewritten`, `answered`), `evokai.proxy.refusals` (by `reason`: a control id
  such as `input.secrets`, or `unidentified`, `org_refused`, `format_unknown`, `too_large`, `gateway_disabled`,
  `host`, `blocked_site`, `error`), `evokai.proxy.upstream_first_byte_ms` (from the decision to the provider's answer
  headers, by `surface`) and `evokai.proxy.open_connections`.

## Sizing

Measured on 2026-11-28 on a developer workstation, the proxy pinned to **one core**, a local fake upstream on TLS,
SQLite, 300 people with their bindings, Claude Code-like requests of about 100 KB (history, system prompt, a 12 KB new
turn), `input.secrets` enforced and `pii.model` in monitor:

| Load | Added time to first byte | Proxy CPU | Peak memory |
|---|---|---|---|
| 300 concurrent streams of 20 s, starts spread over 20 s, 0.5 to 2 s between requests (1,200 requests) | p50 3.7 ms, p99 10.4 ms on an open connection; p50 5.5 ms more for a new connection (CONNECT and two TLS handshakes) | 12% of one core | 670 MB |
| 300 clients starting at the same instant (a burst of 300 new connections) | p50 460 ms, p99 1.0 s on the burst; p50 69 ms, p99 267 ms on the next synchronised waves | | 750 MB |
| 300 req/s sustained (300 clients sending a new 100 KB request every second) | the one core saturates: p99 1.9 s | 79% | 1.3 GB |

The target (300 concurrent streams on 2 vCPU / 4 GB, p99 added before the first byte under 50 ms) holds for realistic
arrivals on this machine; a cloud vCPU is slower. One proxy process uses one core (about 3 ms of CPU per 100 KB
request); a second replica, or a second process behind the same address, doubles it. Synchronised bursts of new
connections (every PC reconnecting at once after an outage) take seconds to absorb. Plan B, if production numbers
miss: an engine in Go or Rust behind the same adapter interface.

## What is verified and what is best effort

- Verified end to end with the Claude Code CLI 2.1.332 through a local `evokai proxy` and the real Anthropic API: a
  normal request forwarded with its usage recorded (tokens from the stream), a request with a test key refused with the
  synthetic answer, the person found from the account uuid in `metadata.user_id` (the person is now found
  from the token's own binding, and that uuid is only a hint that must match). The binding itself was seeded as an
  identity answer would have made it (the signed-in CLI called none during the check); learning from `/api/account`,
  `/api/oauth/profile` and the token answer is tested with fixtures, the token answer also end to end.
- Tested with sanitised fixtures and mitmproxy end to end against a local fake upstream: every adapter above,
  HTTP/2 with split cookies, gzip bodies re-encoded as they came, WebSocket replacement, a never-ending stream passed
  without buffering, the body limit, the catalogue refusal, the PAC, the check host and the CA constraints.
- Verified end to end with the Codex CLI 0.167.2 (ChatGPT login) through a local `evokai proxy` and the real
  ChatGPT backend: on the WebSocket, a normal request forwarded and recorded with its tokens from `response.completed`,
  a prompt with a test key and a tool output with a test key each rewritten (Codex showed the refusal as its reply),
  and an unidentified account answered with the synthetic event sequence without reaching the server; over HTTP (a
  provider with `supports_websockets = false`), a normal request recorded with its tokens and a test key refused with
  the synthetic Responses answer. The person was found from the JWT's e-mail.
- To verify with the owner on Claude Desktop: Chat, Cowork and the bridge, and the `GET /api/account` key names.
- Best effort, not measured (built from the public formats, tested with fixtures): ChatGPT on the web and the desktop
  app, and GitHub Copilot (chat, inline suggestions, the `api.github.com` identity answers and their key names).
- Best effort, built from public documentation and not checked on a managed PC: the Intune paths, the macOS
  configuration profile (its `com.apple.proxy.http.global` payload with `ProxyType Auto`), Claude Desktop's managed
  keys `egressProxyPacUrl` and `egressProxyUrl`, Firefox's enterprise policy and the providers' IP allowlists. Try
  them on one test PC and one test account before a rollout.
- Not in this release: the format watch, claude.ai uploads, reading the content of a listed site (it is blocked or
  passed unread: reading it needs an adapter and a CA that may sign for it).

## Legal checklist (Italy)

The proxy reads the content of every request a company PC sends to the AI providers it serves. That is a check on
the use of a work tool and a processing of employees' personal data. Before turning it on for employees, the
organisation (DPO, legal, HR) needs at least the following. This list is not legal advice.

- **Art. 4 of the Statuto dei lavoratori (Law 300/1970).** A tool from which remote monitoring of workers' activity
  can also follow needs an agreement with the workers' representatives (RSU or RSA) or, failing that, the
  authorisation of the Ispettorato del lavoro (art. 4, para. 1). Whether the AI apps count as "tools used to perform
  the work" (para. 2, no agreement needed) is the organisation's assessment: the proxy reads more than the work
  requires to be done, so assume para. 1 unless counsel says otherwise. Under para. 3 the information can be used for
  employment purposes only after adequate notice of how the tools are used and how checks are made.
- **Notice under art. 13 GDPR.** Every person whose PC goes through the proxy receives a notice before it does:
  the console's **Gateways → Notice** is a template with this deployment's values, including the paragraph on the
  proxy; complete the parts in square brackets (purpose, legal basis, controller, contacts).
- **DPIA under art. 35 GDPR.** Systematic monitoring of employees with a new technology is on the Garante's list of
  processing that needs a data protection impact assessment. Document the purpose, why less intrusive means (the
  base URL door, the providers' own enterprise controls) are not enough, the controls on the data, and the residual
  risk. Every GDPR pack of the deployment carries a part on the gateways and the proxy with the screening pre-filled
  ([compliance](compliance.md#gateways-and-the-proxy)).
- **Retention.** Usage rows and security events hold no content and follow the retention of the gateway they belong
  to (its event retention, on the gateway's Events and Notice pages). Identity bindings (a digest of the credential an
  app sends, the account's e-mail, account and organisation ids) expire 30 days after their last use. The audit log
  keeps its own retention. State all of them in the notice and the record of processing (art. 30).
- **Purpose limitation and access.** Decide who may read the gateway's usage and events (gateway roles in the
  console), and write down that they are used for security and licence management, not to evaluate people, unless the
  agreement and the notice say otherwise.
- **The CA key.** Whoever holds the intermediate key can read the AI traffic of every PC that trusts the root. Keep it
  in a key vault readable only by the proxy's identity, and the root key offline.

### Recording the checklist

The proxy starts only once the organisation has recorded that it completed the checklist above. A deployment owner
ticks each item on the console's **Proxy** page (or `PUT /v1/admin/proxy/legal` with `{"items": ["workers",
"notice", "dpia", "retention", "access", "ca_key"], "note": "..."}`: every item is needed, else 400
`proxy_legal_incomplete`) and may note where the documents are kept. The console login and the time are kept, with an
audit entry (`proxy.legal_acknowledge`); until then `evokai proxy` refuses to start and says why.

| Item | Means |
|---|---|
| `workers` | art. 4 of the Statuto dei lavoratori: an agreement with the workers' representatives, the Ispettorato's authorisation, or counsel's written assessment |
| `notice` | the art. 13 notice given to every person whose PC goes through the proxy |
| `dpia` | the DPIA completed |
| `retention` | the retention stated in the notice and the record of processing |
| `access` | who reads the gateways' usage and events, and for which purposes, written down |
| `ca_key` | the intermediate key in a vault only the proxy reads, the root key offline |

- **A proxy that ran before this check** is not stopped. At its next start it finds its own past work (its
  heartbeats, identity bindings or usage rows with a surface), records the deployment as grandfathered (audit entry
  `proxy.legal_grandfathered`) and keeps running, with a warning in its log, on the console's Proxy page and in every
  GDPR pack ([compliance](compliance.md#gateways-and-the-proxy)) until an owner records the checklist.
- **Withdrawing** (`DELETE /v1/admin/proxy/legal`, the console's **Withdraw**, audited as `proxy.legal_withdraw`)
  leaves a running proxy alone; its next start is refused, past work or not, until the checklist is recorded again.
- The record is the organisation's statement, not a legal check: Evokai keeps who made it and when.
