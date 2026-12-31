# Test and production

An agent has versions: each saved change makes one. An **environment** says which version answers.

- `production` is what everybody gets. It is the version in use, as before: agents, tokens and integrations that say nothing
  about environments stay on it.
- `test` is a version you are trying. With nothing in it, test answers with production's version.

So a change can be tried in your own application, with your own users' tools and data, before people get it.

## Put a change in test

In the console, open the agent and change it, then press **Save to test** instead of saving: people keep the version they
have. Under *Versions* you also find **Put in test** for any earlier version, and what is in production and in test now. The
Playground has a choice between the two when something is in test.

An agent has to be saved once in production before it can have a version in test.

## Who chooses the environment

Your application's **backend**, with its server key. A browser cannot: the environment is a signed part of the session token,
and what a page sends about it is not read.

```bash
curl -s -X POST http://localhost:8787/agent/v1/session-tokens \
  -H "Authorization: Bearer $EVOKAI_SERVER_KEY" -H 'content-type: application/json' \
  -d '{"subject": "user-42", "agent": "assistant", "environment": "test"}'
```

A conversation stays in the environment it began in, also when its token is renewed. Asking for the other one is refused (409
`environment`): start a new conversation.

| Where | How to ask for test |
| --- | --- |
| Embedded chat, voice, [AG-UI](ag-ui.md) | `environment` when the backend mints the session token |
| Server runs (`POST /v1/agents/{name}/run`) | `environment` in the body |
| [OpenAI-compatible API](openai-compatible.md) | `evokai: {"environment": "test"}` in the body, with the server key. With a session token, the token decides |
| [A2A](a2a.md) | the header `X-Evokai-Environment: test`, with the server key |
| [Workflows](workflows.md) | `environment: test` on an agent step |
| Channels (Slack, Teams and the others) | `"environment": "test"` in the channel's configuration: a channel of its own for who tries it. A thread stays where it began |

All of them use production unless told otherwise. The agents an agent calls, and the ones it hands over to, answer from the
same environment.

## Promote and roll back

**Promote** gives the version in test to everybody from their next message. It passes the checks of any save, the
[red team gate](redteam.md) included. It names the version you saw: if somebody changed test meanwhile, nothing happens and you
are told (409 `environment_changed`).

`promote_min_pass_rate` (application, no condition by default) asks for more: the agent's [test cases](evals.md) must have
run on that version as they are now, all of them (a run takes at most 50), and at least that percentage must have passed. An
agent without test cases cannot then be promoted (409 `evals_not_passed`). Two kinds of run do not count:

- one with a case whose checks were **all skipped** (no judge model, or it did not answer): nothing was checked. The console
  says how many cases;
- one from **before 0.24.0**, which may have answered with the version in production. Run the test cases again.

It is a condition on promoting only: who may save an agent can still save straight to production.

**Roll back** puts the previous production version back. Through the API you can name any version that was in production. The
previous version is not known for an agent that has not changed since the update to 0.24, or since it was renamed: restore one
from the list of versions.

Each is one entry in the audit log: `agent.promote`, `agent.rollback`, and `agent.test` when what is in test changes. The
console assistant can do none of them.

## What an environment does not isolate

An environment is a version of the agent's own definition: its instructions, model, settings and the list of what it may use.
Everything it refers to belongs to the application and **is the same in test and in production**:

- **skills, prompt modules, shared prompts, MCP servers and knowledge bases**: a change to one of them reaches people at once.
  The console lists the ones the version in test uses;
- **tools act for real**: a refund confirmed in test is a refund. To avoid it, give the agent in test an MCP server of a test
  system;
- **memories**: what the agent learns about a person in test is remembered in production too. Try it with test subjects;
- **settings, grants, protection and security rules** of the application;
- **caps and budgets**: test counts towards them, because it is spent too.

## What the figures count

Conversations, usage and traces are stamped with their environment. Test is marked, and conversations and traces can be
filtered.

| Figure | Counts |
| --- | --- |
| Usage, the comparison of versions, share of unsupported sentences | production, unless you choose test or both |
| [Unanswered questions](quality.md#unanswered-questions), thumbs down behind [proposed improvements](quality.md#proposed-improvements), prompt cache advice | production only |
| Caps, forecasts, cost alerts | both |
| Security events | both, not told apart |

A server run in test does not start the workflows that wait for an agent's run to finish.

## API

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/v1/admin/agents/{agent}/environments` | What is in production and in test, how its test cases went, what it shares |
| PUT | `/v1/admin/agents/{agent}?environment=test` | Save a change to test |
| PUT / DELETE | `/v1/admin/agents/{agent}/environments/test` | Put a stored version in test (`{version}`), empty test |
| POST | `/v1/admin/agents/{agent}/promote` | `{version}`: the one in test |
| POST | `/v1/admin/agents/{agent}/rollback` | `{version?}`: the previous one when left out |

Reading needs the viewer role, changing the operator role. The TypeScript client has them as `admin.environments.get`,
`setTest`, `clearTest`, `promote`, `rollback` and `admin.agents.putInTest`; both clients take `environment` when they mint a
token, start a run or read usage.
