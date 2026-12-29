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
