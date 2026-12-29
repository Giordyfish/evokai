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
