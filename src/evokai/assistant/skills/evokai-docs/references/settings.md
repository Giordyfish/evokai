# Set something once

How to decide where a setting goes, change it for many agents at once, and keep somebody from changing it back. The
list of every setting, with the exact rules, is in [Settings that inherit](inheritance.md).

## The idea

A setting can be chosen at three levels. Each level starts from the one above it.

| Level | Choose here what is true for | In the console |
| --- | --- | --- |
| **System** | every application of this deployment | Administration, System settings |
| **Application** | one product and all its agents | Settings, For the agents |
| **Agent** | this agent only | the agent's page |

The most specific choice wins. If an agent chose nothing, it uses its application's value; if the application chose
nothing, the system's; if the system chose nothing, Evokai's default.

Every setting is a row that answers three questions:

- **What applies now?** The value on the row.
- **Where does it come from?** The line under it: Evokai's default, the system, the application, or chosen here.
- **How do I go back?** *Inherit again* removes the choice made at this level.

## Change something for every agent

Example: no agent should call its tools more than four times for one message.

1. Open **Administration**, **System settings**, **For the agents** and search "tool calls".
2. Write 4 in **Tool calls per turn**.
3. **Save**. Before anything changes, the console lists the applications and agents that will behave differently, with
   the value before and after. Confirm, or go back.

It holds from the next message, in open conversations too. No agent gets a new version.

Agents saved before Evokai had inheritance keep their own values, unless you lock the setting too. To make one follow, see
[An agent that does not follow](#an-agent-that-does-not-follow).

## Change it for one application

Open the application's **Settings**, **For the agents**, and choose the value there. Its agents use it; the other
applications do not change.

Some settings are about the application itself, such as its time zone or how long conversations are kept. They are under
**For the agents**, **What the application takes from the system**, or in the page they belong to: **Limits**,
**Privacy**, **Security**, **Permissions**.

## Make one agent different

Open the agent and change the setting in its section. The row says *chosen here* and what the application has instead.
**Own choices** lists everything this agent decides itself. The change is saved with the agent, as a new version, and
applies when that version is live.

The agent keeps following its application for everything else, including settings that a later release adds.

## Stop others from changing it

Each row of the system and of an application has a switch that locks the setting for the levels below. Its label says
what is still allowed:

| The label says | The levels below may |
| --- | --- |
| cannot change it | nothing: the locked value applies |
| can only lower it | choose a smaller number |
| can only turn it off | switch it off |
| can only be stricter (security controls) | go from Monitor to Enforce, not the other way |

A lock binds **every** agent, also one that follows nothing. A looser choice made before the lock stays saved and is
shown as not applied, so removing the lock brings it back.

## An agent that does not follow

Three reasons, all visible on the agent's page:

- **It chose its own value.** The row says *chosen here*. Use *Inherit again*.
- **It has the same value, but its own.** The agent was saved with it and will not follow a later change. **Own
  choices** lists these settings under **Not following the application**; **Follow the application** makes them follow,
  after showing what changes.
- **A lock or a permission decides.** The row says which. An inherited value never gives an agent something its
  application is not [granted](configuration.md#capability-grants), and a save that would leave an agent with a model it
  may not call is refused with the agent's name.

## Security

Security controls work the same way, with three differences:

- A control has a mode: **Off**, **Monitor** (it records in the events and changes nothing) or **Enforce** (it acts).
- The system's mode is a **minimum**: applications and agents may be stricter, never less.
- An application's choice is **not** a minimum. An agent may choose a looser mode, and its row then says so. Lock the
  control if agents must not.

Start on Monitor, read the events for a few days, then move to Enforce. The modes, the settings each lock holds and the
policy as a file are in [Security of agents](security.md#configuration).

### Personal data towards the model

In **Security**, **Personal data towards the model**, choose how much the model provider does not get to read. People
and tools always see the real values.

| Level | Hides | Good for | Costs |
| --- | --- | --- | --- |
| **Basic** | codes with a fixed format: e-mail, IBAN, tax code, phone, card | every application | nothing measurable |
| **Light** | also names, addresses, dates and codes that a word or a field introduces | data that arrives in fields you know | under a millisecond a text |
| **Strong** | also names and addresses in free text, with a model that runs inside your deployment | e-mails, notes, tickets | about 0.8 GB of memory per instance and 10 to 30 ms a text |

1. Set the control **Personal data sent to the model** to **Enforce**: on Monitor nothing is hidden.
2. Choose the level.
3. **Declare the fields** that always hold personal data, such as `customer`. This is what makes Light useful.
4. Add the words never to hide, such as your company's name: Strong sometimes takes a company for a person.

No level finds everything. Light finds about one name in four in free text; Strong finds about four in five, and misses
most statements about health, religion or politics. Images and speech are not covered. Strong also needs the model in the
image: see [Levels of `pii.model`](security.md#levels-of-piimodel).

## Undo a change

- One row: *Inherit again*, then save.
- A whole save of what agents inherit, or of the locks: **Versions**, compare, restore.
- An application's own settings (time zone, retention and the like) have no versions: change them back by hand. The
  audit log keeps who changed what.

## With files

Everything here can be in the [configuration file](inheritance.md#config-file) instead: `system.settings`,
`application.settings` and an agent's `inherit`. `inherit: ["*"]` follows everything; `["*", "!model"]` everything but
the model.
