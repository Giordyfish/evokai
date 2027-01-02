# Company data in Claude, ChatGPT and Codex

A [gateway](gateway.md) checks what people's AI tools send. The **data door** works in the other direction: the same
people connect their own AI app to one address and use the company data and tools their gateway shares, as themselves.
It is an MCP server, at:

```
https://HOST/agent/mcp/data
```

(`/agent` is the base path, `EVOKAI_BASE_PATH`.) The transport is Streamable HTTP, stateless, with JSON responses. It
works with Claude, ChatGPT, Claude Code, Codex and any other MCP client.

Nothing is served, not even the sign-in, until an active gateway shares something. `EVOKAI_DATA_DOOR=false` turns it
off for the whole deployment.

## Share something

On the gateway's **Data** page an owner chooses **Share a server or a knowledge base**. The list has the MCP servers,
the connectors and the knowledge bases of the applications **that owner owns**. For a server they then choose its
tools one by one:

| Choice | What happens |
| --- | --- |
| Not shared | The apps do not see the tool. It is the starting point, also for a tool the server adds later |
| Runs at once | The call runs when the app asks. For a tool that may change data the page shows a warning |
| The person confirms | The call waits until the person who asked confirms it in Evokai |
| A manager confirms | The call waits until an operator or an owner of the gateway confirms it in the console |

A tool that changes data asks the person unless an owner chooses otherwise. What a server says of its own tools
(`readOnlyHint`) is a hint: a tool its server does not describe counts as one that changes data, and an owner can ask
for a confirmation on any tool. Who confirms is settled when the choices are saved, from what the server says at that
moment; a server that does not answer then has tools that change data. Later the hint can only add a confirmation: a
tool that only read and now says it changes data asks the person, one that asked and now says it only reads still asks.
To let it run at once an owner of the application chooses it again. A knowledge base becomes one search tool, which
only reads.

A tool whose description cannot be used is left out, and the others stay: an input schema that is not valid, is not of
an object, is longer than 200 KB or refers to another document (`$ref` to an address). References inside the schema
work. Evokai never fetches what a schema names.

What the application itself does not allow stays closed: a tool its [grants](security.md) leave out is not shared, and
a tool that changes data is left out when the application may not ask for confirmations.

A source stops, and the page says why, when who shared it no longer owns the application, when the application is
disabled or deleted, when they lost their role or left the [company directory](directory.md), or when the `applications`
[module](modules.md) is off. It also stops when the server's address, configuration or sign-in changed after it was shared:
an owner of the application looks at it and shares it again.

**Never shared**, whoever asks: capability workers, servers that take the end user's own token (`forward_user`),
connectors that read a person's own account, databases whose rows are limited person by person, and Evokai's own
applications.

By API: `PATCH /v1/admin/gateways/{id}` with

```json
{
  "data": {
    "sources": [
      {
        "application": "<application id>",
        "server": "<server id>",
        "tools": {"orders_find": {}, "order_refund": {"changes": true, "confirm": "manager"}}
      },
      {"application": "<application id>", "knowledge": "<knowledge base id>"}
    ],
    "limits": {"calls_per_minute": 60, "pending": 10, "result_chars": 40000, "timeout_seconds": 60}
  }
}
```

`GET /v1/admin/gateways/{id}/data` returns what is shared, the connected apps and the latest calls;
`GET .../data/sources` what the caller could share.

## Connect an app

**With the person's key.** Programs that send headers use the gateway key, as `x-evokai-key` or as a bearer token.

```bash
claude mcp add --transport http --scope user company-data https://HOST/agent/mcp/data \
  --header "x-evokai-key: evk_gw_..."
```

```toml
# ~/.codex/config.toml
[mcp_servers.company-data]
url = "https://HOST/agent/mcp/data"
env_http_headers = { "x-evokai-key" = "EVOKAI_GATEWAY_KEY" }
```

**With a sign-in in the browser.** Claude and ChatGPT connect from their own servers, so the address must be public
and HTTPS:

1. In the app's settings add a custom connector with the address above. The client id and the secret stay empty. In a
   company plan an administrator may have to add it for everyone.
2. Choose Connect. The browser opens a page of Evokai, where the person signs in.
3. The page shows which app asks, where the sign-in goes back to, what it will be able to read and what it can change.
   The person allows it.

The person sees and removes their apps at `https://HOST/agent/data`; a gateway's operators do it on the Data page.

### How people sign in

When the console has [single sign-on](configuration.md#console-sign-in-and-roles) and the gateway person has an e-mail, the person signs in with the
company account: the **verified** e-mail must be the one on their gateway key. They need no role on the console. For
them pasting the key is refused. Everyone else pastes their gateway key.

!!! warning "What a key alone cannot stop"
    A tool that can run commands on the person's computer could read their gateway key, sign in with it and confirm a
    call by itself. With such tools use single sign-on, or let a manager confirm. With single sign-on, an AI that
    controls the person's own signed-in browser could still press the button: for the tools that matter let a manager
    confirm.

    The same holds for an app that connects with the key: whoever holds it holds the person's sign-in here.

A key that the [company directory](directory.md) knows opens for that person only: an account of the provider that the directory does not know
is refused, whatever its e-mail says. Wrong keys are limited by network (a whole /64 for IPv6), and a right one always opens.
Behind a proxy set `FORWARDED_ALLOW_IPS`, or every person has the proxy's address.

## Confirmations

The server enforces them, whatever the app does. A call that needs one does not run. It becomes a request with the exact tool,
the exact values, the person and the app, and the AI receives a request id and the address of the confirmation page.

- The address alone confirms nothing. The page wants a signed-in person, and the button sends a signed form
  that only that page of that person carries. A box has to be ticked first, so one stray click gives no yes.
- The page shows the tool, the server and every value in full, without a box to scroll. Characters that do not show
  are written as codes, texts are in quotes as in JSON (`"7"` is a text, `7` a number), a long value says how many
  characters and lines it has, and a long run of empty lines or spaces becomes its count. The console shows a manager
  the same.
- When Evokai cannot recognise the app, the page says that the name is the one the app gave itself, and where it
  signed in from.
- The values cannot change afterwards. The request runs once, and expires after 15 minutes.
- When the confirmation comes, everything is checked again: the person's key, the gateway, what is shared, and the rules
  and the approvers as they are then.
- A call that waits for the person can be confirmed only by them. One that waits for a manager can be confirmed only
  in the console, by a signed-in operator or owner: an API key cannot. A rule that
  [sends the call to a manager](security.md#a-managers-approval) makes it wait for one whatever the sharing owner chose,
  and the manager must be one that rule accepts, surely not the person who asked. That takes two addresses somebody vouches for:
  the one on the key, and the manager's, which the identity provider says is verified, or the company directory has.
  Without them nobody can tell, and the call is refused. The same when the key's address changed while the call waited.
- The AI reads the outcome with the tool `check_request`. The result is handed over once and kept 15 minutes at most.

## What the rules do to an answer

An answer goes to an AI provider, so the gateway's policy for that person and that app holds for it, as it does for a
request: with `mask` secrets and personal data become placeholders; with `refuse` the answer is withheld and the AI is
told why. All of an answer is read as text, also one that says it is a file (`data:...;base64,`). The person's own
rules and the rules for one tool apply too.

Evokai recognises an app only by the address its sign-in goes back to: `claude.ai`, `claude.com` and `chatgpt.com`. That says where
the code goes, not which program started the sign-in.
Such an app has the rules written for it. Every other one, with a key or with a sign-in, can only say its name (its
`User-Agent`, or the name it registered), and Evokai does not rely on it:

- it gets the strictest combination of the rules of all the tools, and never less than the gateway's;
- it gets nothing when the gateway blocks **any** AI tool for that person, since it could be the blocked one. The app
  and the sign-in page say so. This includes Claude Code and Codex, which use the key, and every program in Evokai
  Desktop. To let them in, allow the blocked tool, in the gateway or in that person's rules, or have people use Claude
  or ChatGPT on the web.

A gateway that only leaves a provider off does not block a tool: an app that names a tool of that provider gets
nothing, one that names none gets in. Block the tool to close it for both.

Answers are marked as data, not instructions, and cut at the size limit. That lowers the risk that a text in a
document leads the AI to do something; it does not remove it. Confirmations are what stops a change.

## Limits

For each person: calls a minute (60), calls waiting at once (10), characters in an answer (40,000), seconds to wait
for a tool (60). A gateway's owner changes them on the Data page.

## What is recorded

Each call is a row of the gateway's usage, with the person, the app, the tool, the outcome, sizes and time; never what
was asked or answered. The rows are on the Data page and are kept as long as the gateway's other rows. Sharing,
connecting, removing and deciding are in the audit log. The values of a request that waits are encrypted and dropped
when it is decided or expires. See [privacy](privacy.md).

## OAuth, for who runs the proxy

Evokai is the authorization server of this one resource, following the MCP authorization specification: OAuth 2.1 with
PKCE (S256 only), protected resource metadata, dynamic client registration and client id metadata documents. Access
tokens last 15 minutes and are valid only for this address. Refresh tokens change at every use, and one used twice
ends the connection; a connection not used for 30 days ends. The database has hashes only. Revoking a person's key ends
all their connections at the next request.

The document of an app that has one is fetched only when it asks a signed-in person to let it in, at most 20 a minute for one
person and 300 for everyone; past that, the last good copy of the day is used. A connected app needs it no more. Apps that register
and never connect are kept up to 5,000, then the oldest go.

A sign-in goes back to an HTTPS address, to the person's own computer, or to a program's own scheme: its domain turned around
(`com.example.app`), as RFC 8252 asks, or one of the AI programs Evokai knows (`cursor`, `vscode`...). Any other word may be a
browser's, which would open the address after it, and is refused.

**Sign out** on a person's page ends that sign-in at once, also for a copy of its cookie. With more than one instance
this needs the shared state (`EVOKAI_REDIS_URL`), like the limits.

Set `EVOKAI_PUBLIC_URL`: the addresses in the documents and the audience of the tokens come from it. A reverse proxy
must forward, with the path unchanged:

| Path | What for |
| --- | --- |
| `/agent/mcp/data` | The MCP server. Keep the `Authorization` and `x-evokai-key` headers and the `WWW-Authenticate` answer |
| `/agent/oauth/*` | Authorize, token, register, revoke |
| `/agent/data`, `/agent/data/*` | Sign-in, confirmations, a person's apps |
| `/agent/v1/console/sso/callback` | The return from the company sign-in |
| `/.well-known/oauth-protected-resource`, `/.well-known/oauth-protected-resource/agent/mcp/data` | Where some apps look for the resource |
| `/.well-known/oauth-authorization-server/agent`, `/.well-known/openid-configuration/agent` | Where apps look for the authorization server |

The last two rows are at the root of the host, outside the base path. The same documents are also under `/agent`, and
the `WWW-Authenticate` header points there, but not every app follows it: forward the root ones too. If something else
answers at the root, it must answer 404 on those paths, not a page.

Failed sign-ins, registrations and app documents are counted by client address. Behind a proxy make sure Evokai sees
the real one ([deployment](deployment.md)).

## In Evokai Desktop

The page **Data** does the same for one person on one computer. The servers and knowledge bases are those of the
person's own agents, the confirmations appear in Evokai's window with a notification, and the page has the commands for
Claude Code and Codex with the key already in them. Claude and ChatGPT on the web cannot reach a computer: there is no
browser sign-in there, and only programs that run on that computer can connect. On a computer that joined a company
neither these calls nor what the rules found in them are sent to it. An AI tool that runs commands on the
computer acts with the person's rights, and could open Evokai and confirm: do not leave it alone with tools that
change important data.
