# The company's directory (SCIM)

A company's directory, such as Microsoft Entra ID or Okta, can tell Evokai who works there, over SCIM 2.0 (RFC 7643 and
7644). When a person leaves, it deactivates them, and their sign-ins, their gateway keys and their computers end at once, on
every instance; the [keys of applications](#the-keys-they-made) they made do not, and an owner is told which they are. It is off
until a deployment owner connects one, on the console's **Access** page.

The requests this server answers are those the public documentation of Entra ID and Okta describes, and the tests send
them as documented. **No real directory was connected while building it**: try it with a few people first.

## Connect it

On *Access*, *Company directory (SCIM)*, **Connect** makes a token and shows it once, with the address to give the directory:

| | |
|---|---|
| Address | `{EVOKAI_PUBLIC_URL}/scim/v2` |
| Authentication | the token (`evk_scim_...`), as a bearer token |

The token opens these addresses and nothing else, and these addresses accept nothing else, not even the operator key. Only
its hash is kept. It can cover people and groups, or people only. **Replace the token** makes a new one, while the old one
goes on for 24 hours or ends at once. A token may make 3,000 requests a minute. After 30 wrong tokens in a minute from an address
the next wrong ones are answered with 429; the right token always works, also from behind the same proxy.

### Microsoft Entra ID

Create an enterprise application of your own (*Non-gallery application*), then *Provisioning*, *Automatic*: the address goes in
**Tenant URL**, the token in **Secret Token**. In the attribute mappings of the users:

- map **`objectId` to `externalId`**. Entra proposes `mailNickname`, which says nothing about who signs in. This is how
  Evokai knows that the person who signs in to the console is that person of the directory, because Entra does not say in the
  sign-in that an e-mail is verified;
- keep `userName`, `active`, `displayName`, `name` and `emails[type eq "work"].value`; the others may go, Evokai does not keep them.

### Okta

Add an app integration with SCIM provisioning: the address goes in **SCIM connector base URL**, `userName` in **Unique identifier
field for users**, and **HTTP Header** with the token is the authentication. Turn on creating, updating and deactivating users,
and *Push Groups* for the groups.

## Who is who

A person of the directory is matched to what they already have here:

- a **console user** (single sign-on, with the provider set on *Access*): when `externalId` is their id at the provider (`sub`,
  or `oid` when the provider is Microsoft), or when the provider itself marks as verified (`email_verified: true`) an e-mail
  that is the directory's. An e-mail nobody verified links nobody, **also where the sign-in accepts one** (*Unverified e-mail*);
- a **gateway person**: when the work e-mail an operator gave them is the e-mail or the user name of the directory.

*Access* says how many console users are linked to nobody: the directory cannot end those, you can.

## When somebody leaves

The directory sets `active` to false, or deletes the person. At once, on every instance:

- their console logins end, with their conversations with the assistant, the ones they opened to try an agent, and the turns
  that are running;
- their gateway keys are revoked, with the computers joined with Evokai Desktop and the apps connected to the shared data. An
  answer being streamed to them stops;
- signing in again is refused, to the console and to a gateway's pages, and nobody can give them a gateway key by mistake.
  The gateway proxy treats their account as nobody's, also where unknown accounts are let through.

If the directory activates them again they may sign in; **a revoked gateway key stays revoked**: give them a new one. A deleted
person leaves a mark without a name or an e-mail (their external id and a keyed hash of the addresses), so that they stay out.

An application's own people are not touched: they sign in to the application, not to Evokai.

### The keys they made

Server and admin keys belong to an application, and a service in production may use them: **they keep working when the person who
made them leaves**. That person has read them, and may still have them. So each key keeps who made it, and:

- the audit entry of the deactivation (`directory.user_deactivate`) lists the live ones by their public prefix (`keysMade`; the
  first 50, `keysMadeCount` is how many they are), with those made by an admin key of theirs;
- on *Access*, **Console users** says how many each person made. A deployment owner opens them, sees when each was last used, and
  revokes the ones to replace.

For a key made before Evokai kept its author the audit log is asked once, at the upgrade. When it does not say, or the e-mail
it names is of two console users, the author is not known, and *Access* says how many such keys there are.

## What the directory cannot do

- **Give a role.** Roles come from the sign-in and its [role rules](configuration.md#single-sign-on); roles and groups the directory
  sends give nobody access to the console.
- **Undo what an owner did.** A console user disabled on *Access* stays disabled.
- **Lock everybody out.** Without an operator key, the last deployment owner who can sign in keeps the console when the
  directory deactivates them, and only that: their gateway keys end like anybody's. *Access* says so, the audit log and the
  service's log too (`directory_kept_last_owner`), and it ends when another owner signs in. With an operator key there is
  another way in, and nobody is an exception.
- **Create a gateway key.** A key is shown once, to a person: an operator makes it, or the person joins with Evokai Desktop.

## Only people of the directory

By default, whom the directory does not know signs in as before. **Only people of the directory may sign in** refuses them,
from their next sign-in. It cannot be turned on before the directory has sent somebody.

## Groups

The groups of the directory give the [profiles](gateway.md#profiles) of a gateway: name a group in a profile by its name or its
external id. A group whose name is another group's external id does not count by that name. Once the directory sends groups, for its people they count **instead of** those of the sign-in, and a change counts at
once, also for who never signs in. Groups inside groups are not opened: Entra ID and Okta send people only.

## What is supported

| | |
|---|---|
| Resources | `/Users`, `/Groups`, `/ServiceProviderConfig`, `/ResourceTypes`, `/Schemas` |
| Methods | `GET`, `POST`, `PUT`, `PATCH`, `DELETE` |
| Filters | `eq`, joined by `and`: `userName`, `externalId`, `id`, `emails[type eq "work"].value`, `active` for people; `displayName`, `externalId`, `id`, `members` for groups. Anything else is refused (`invalidFilter`) |
| Pages | `startIndex` and `count` (at most 200) |
| Attributes | `attributes` and `excludedAttributes` |
| Not supported | `/Bulk`, `/Me`, sorting, ETags, passwords |

A person has `userName`, `externalId`, `displayName`, `name`, the work e-mail and `active`. Everything else a directory sends (titles,
phones, managers, custom attributes) is accepted and not kept.

## Disconnect it

**End** the token: the people stay as they are, and those deactivated stay out. Then **Forget the directory** deletes its people and
groups; who was deactivated can sign in again if the provider lets them, while revoked keys stay revoked.

Every change is in the [audit log](configuration.md#audit-log) (`directory.*`): the directory's with its token's prefix and the person's id,
never a name or an e-mail.
