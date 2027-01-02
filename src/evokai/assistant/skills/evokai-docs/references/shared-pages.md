# Pages shared with a link

One agent on a page hosted by Evokai: whoever has the link talks to it, with your logo and colours, and without a site
of yours to embed the chat in. Good for a pilot, an event, a question desk for a team. To put an agent in your own
application use [`<evokai-chat>`](https://github.com/Giordyfish/evokai/blob/main/clients/ui/README.md) with your own sign-in.

## Make one

1. Grant **Shared pages** to the application on the console's **Permissions** page (the `channel` grant `page`, off by
   default).
2. On the **Channels** page choose **Share an agent**. An owner of the application makes, changes and closes pages; an
   operator can only close them.
3. Copy the link. It is shown once: Evokai keeps only its hash. For a new link, close the page and make another.

| Setting | Default | |
|---|---|---|
| `agent` | | It must take browser sessions |
| `title`, `welcome` | the agent's name, none | Above the agent's own starter questions |
| `look` | none | `brand` and `accent` (`#rrggbb`), `scheme` (`auto`, `light`, `dark`), `logo` (an image of at most 140 KB, kept with the page) |
| `noticeUrl` | none | Your privacy notice, linked under the chat |
| `signIn` | off | People sign in with the console's single sign-on |
| `changes` | off | Visitors may use the agent's tools that change data |
| `messagesPerVisitor` | 20 | In an hour |
| `messagesPerAddress` | 100 | In a day, of the visitors behind one network address together. People in one office share it: raise it for a page they use. It does not count who signed in |
| `messagesPerDay` | 500 | All the visitors together |
| `expiresAt` | none | After it the link stops working |

The same with an admin key:

```bash
curl -X POST "$EVOKAI/v1/admin/shared-pages" -H "Authorization: Bearer $ADMIN_KEY" -H 'Content-Type: application/json' \
  -d '{"agent": "helper", "title": "Ask the shop", "messagesPerDay": 200, "expiresAt": "2027-02-01T00:00:00Z"}'
# 201 {"id": "...", "url": "https://agents.example.com/agent/p/#...", ...}
```

`GET /v1/admin/shared-pages` lists the pages without their links, `PATCH` changes one, `DELETE` closes it for good. Each
change is in the audit log. Set `EVOKAI_PUBLIC_URL`, so the link has the address people reach.

## Who opens it

**Anybody with the link** is a visitor with a random identity, in a cookie of that page only that scripts cannot read. It
lasts for the browser's session and a day at most. A visitor sees their own conversation and nobody else's; without the
cookie they start over.

**With `signIn`** the page asks people to sign in with the provider of the console
([single sign-on](configuration.md)): its allowed domains, addresses and MFA rule apply, and so does
[the company's directory](directory.md): who it let go is signed out of the page and does not come back. No console role is needed and none
is given. The agent then works for the person the provider vouches for. Turning it on ends the sessions of who was there
without it.

**A conversation belongs to its page.** The same person on two pages is two: a conversation, what the agent remembers and
the accounts they connected on one page are not on the other, which may allow more or less. In the conversations and in
[data requests](privacy.md) they are `page:<page id>:<e-mail>`, a visitor `page:<page id>:visitor:<random>`. Export, erasure
and `revoke-sessions` work on that name as on any subject; after an erasure or a revocation the browser's cookie is worth
nothing, so the person signs in again and a visitor starts over.

## What it can do

A session opened from a page reaches a short list of routes (its conversation, messages, files the agent made, feedback)
and nothing else of the API. It has **no** server speech, no developer panel, no client tools declared by a session, and:

| | Visitor | Signed in |
|---|---|---|
| Servers that need the person's own credential (`forward_user`) | no | no: Evokai has no credential of theirs for them |
| Connected accounts (mail, calendar, files) | no | yes, their own |
| Attachments, long-term memory | no | as the agent allows |
| Tools that change data | only with `changes`, each call confirmed | the same |

Everything else is the agent's: its knowledge bases, its other tools, its guardrails and the application's caps apply as in any
browser session. **Whatever the agent may read, whoever has the link may ask for**: share an agent made for it, with only the
knowledge and the tools the public may have.

A page's conversations are kept in Evokai, so an application with external storage needs the `storage` grant `evokai` to
share one. They follow the application's retention.

## How it is protected

- The link ends with 256 random bits after a `#`: a browser never sends that part, so it is in no access log, proxy log or
  `Referer`. The page itself is the same file for everybody. Whoever receives the link can still pass it on: use `signIn` or
  an end date when that matters.
- A link that is unknown, expired or closed gets one answer, whatever the reason. Closing a page, or taking the grant away,
  ends the conversations open on it too.
- Throwing the cookie away makes a new visitor, not a new address: `messagesPerAddress` holds one address to its part of the
  day. One address may also make 60 requests a minute and 60 new visitors an hour. Of an IPv6 address the network counts (its
  /64). Behind a proxy, let the service see the visitors' addresses ([deployment](deployment.md)), or they all count as one.
- Search engines are told not to index it (`X-Robots-Tag` and the `robots` tag), and no site may show it in a frame.
- Its `Content-Security-Policy` allows only Evokai's own scripts, styles and requests. So a picture an answer takes from
  another site is not shown there, also when the person asks for it.
- Under the chat the page says that the answers come from an AI assistant.
