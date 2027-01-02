# Running and deploying Evokai

## Run it

```bash
uv sync --all-extras --dev          # Python 3.12 to 3.14 (the image runs 3.14)
uv run evokai migrate               # SQLite ./evokai.db by default
EVOKAI_CONFIG_FILE=config/bookshop.yaml uv run evokai serve   # http://localhost:8787/agent/health
```

SQLite runs with a write-ahead log (`journal_mode=WAL`, `synchronous=NORMAL`) and waits up to 30 seconds for a write
in progress (`busy_timeout`): a read never waits for a write, and concurrent writes take turns instead of failing with
"database is locked". The database file then has two companions, `evokai.db-wal` and `evokai.db-shm`: back up the
three together, or stop Evokai first. Keep it on a local disk (the write-ahead log does not work on network file
systems); for more than one instance use Postgres.

With Docker, two compose files:

- `docker-compose.yml`, the [quick start](quickstart.md): Evokai and its own Postgres, keys generated on the first
  start into a volume (`EVOKAI_STATE_DIR`), migrations at start (`EVOKAI_AUTO_MIGRATE`), the setup wizard in the
  console. `docker compose up -d --build`, then `http://localhost:8787/agent/admin/`.
- `docker-compose.dev.yml`, a production-like development setup: Postgres, the one-off database setup with a
  separate runtime role, read-only container as in production, and the example `bookshop` application from
  `config/bookshop.yaml` with a development server key (`evk_srv_devlocal_…`), so a backend on
  `http://localhost:3000` can mint session tokens at once.

```bash
eval "$(aws configure export-credentials --profile <profile> --format env)"   # Bedrock, optional
docker compose -f docker-compose.dev.yml up --build           # http://localhost:18787/agent
EVOKAI_VOICE=1 docker compose -f docker-compose.dev.yml up --build   # with server voice (Pipecat)
```

### Keys in a state directory

Production injects `EVOKAI_SIGNING_KEY`, `EVOKAI_ENCRYPTION_KEY` and `EVOKAI_OPERATOR_KEY` from its secret store. An
install without one sets `EVOKAI_STATE_DIR` to a persistent, private directory: on the first start (or
`evokai init`) the three keys are generated into `keys.json` (mode 0600); `evokai init` prints the operator key, the
server only says how to read it (`evokai operator-key`, run where the service runs), so it never stays in its logs; later
starts read them back. A key given in the environment always wins over the file. `evokai init
--rotate-operator-key` prints a new operator key (it applies from the next start, and then ends every console login
and assistant delegation made with the old one).

### Rotating keys

Every key can be replaced without breaking what the old one made. What each key does, and what rotating it does:

| Key | Used for | Rotating it |
|---|---|---|
| `EVOKAI_ENCRYPTION_KEYS` (or `EVOKAI_ENCRYPTION_KEY`) | Secrets at rest: MCP server secrets, forwarded credentials, OAuth connections and apps, capability credentials, an application's evaluation credential and alert secret, the console's SSO client secret | The new key goes first, the old ones stay after it until `evokai rekey` has encrypted everything again. A secret no configured key decrypts is logged (`decrypt_failed`) and the feature using it fails (an MCP server's «secret missing or unreadable»); nothing is decrypted silently wrong. |
| `EVOKAI_SIGNING_KEY` | Session, worker, console and delegation tokens (JWT HS256 with the key's `kid`), knowledge links | Tokens and links signed with a key listed in `EVOKAI_SIGNING_KEYS_PREVIOUS` stay valid until they expire (15 minutes for session tokens, a day at most for the others); without it, every console login and session ends at once. |
| `EVOKAI_HASH_KEY` | Keyed hashes kept at rest: subjects in revocations, erasures, audit entries, traces and channel threads; the guard's keyed tokens; the signatures of the [audit log](security.md#the-audit-logs-hash-chain) | Never rotate it: those hashes would stop matching (a revoked subject would no longer be refused). By default it is the signing key, which is why it is pinned first. |
| `EVOKAI_OPERATOR_KEY` | The operator's console login | `evokai init --rotate-operator-key` (above). |

Rotating the signing key, with the keys in your secret store:

1. Set `EVOKAI_HASH_KEY` to the **current** signing key (once; skip if it is already set). Deploy.
2. Set `EVOKAI_SIGNING_KEYS_PREVIOUS` to the current signing key and `EVOKAI_SIGNING_KEY` to a new one
   (`evokai keygen signing`). Deploy. In production Evokai refuses to start with previous signing keys and no
   `EVOKAI_HASH_KEY`.
3. After a day (the longest a token lives), remove `EVOKAI_SIGNING_KEYS_PREVIOUS`.

Rotating the encryption key:

1. Set `EVOKAI_ENCRYPTION_KEYS` to `<new>,<old>` (`evokai keygen encryption` for the new one; the old one may also stay
   in `EVOKAI_ENCRYPTION_KEY`, which then decrypts only). Deploy: new secrets are encrypted with the new key.
2. Run `evokai rekey` once, against the same database and with the same keys: it encrypts every stored secret again
   with the new key. `evokai rekey --check` counts first and changes nothing. A value no configured key decrypts is
   listed (table, column, row) and left as it is, and the command exits with 1: find the key it was made with, or
   set that secret again.
3. Remove the old key from `EVOKAI_ENCRYPTION_KEYS` and `EVOKAI_ENCRYPTION_KEY`. Deploy.


## The admin console

```bash
cd admin && npm ci && npm run build      # admin/dist, served by `evokai serve` at {base}/admin/
open http://localhost:8787/agent/admin/  # or just http://localhost:8787/; sign in with an admin key (EVOKAI_BOOTSTRAP_ADMIN_KEY) or the operator key
cd admin && EVOKAI_URL=http://localhost:8787 npm run dev   # live reload on :5173, API proxied (base /agent)
```

The image builds the console in its own stage and ships it at `/app/admin/dist`. It is internal: in production keep
`{base}/admin` off the public proxy and reach the service through a port-forward, for example with SSM to the
service's loopback port 8788: `http://localhost:8788/evokai/admin/`. `EVOKAI_ADMIN_UI_ENABLED=false` turns it off.

### Signing in from a script

A local script (for example one that opens a port-forward first) can open the console already
signed in, with nothing typed and no key in the browser:

```bash
base=http://localhost:8788/evokai
code=$(curl -fsS -X POST -H "Authorization: Bearer $EVOKAI_ADMIN_KEY" "$base/v1/console/login-code" | jq -r .code)
xdg-open "$base/admin/#/login?code=$code"     # `open` on macOS
```

`POST /v1/console/login-code` takes an admin key of an application or the operator key, exactly like the sign-in form
(failed attempts of one address are limited, a right key never is), and answers `{"code": "...", "expiresIn": 60}`. The code is random,
valid for 60 seconds and works once: the console sends it to `POST /v1/console/login` as `{"code": "..."}`, gets the
usual HttpOnly cookie, removes the code from the address bar and opens the applications. An unknown, expired or
already used code is a 401 (`login_code`) and counts as a failed attempt; the console then shows the normal sign-in
form. Codes live in the shared state: with `EVOKAI_REDIS_URL` any instance redeems a code another issued; without it,
in the memory of the instance that issued it, so with several tasks behind a load balancer the browser must reach the
same one (the port-forward to one task does).

## On Azure

[Running on Azure](azure.md) has the Azure Container Apps guide: managed identity, Key Vault references for the keys,
Azure Database for PostgreSQL, Azure Monitor, and the self-hosted alternative of every Azure piece.

## More than one instance

Evokai keeps no state of its own outside the database, except what must be counted across requests. To run several
tasks, give them a Redis or Valkey (`EVOKAI_REDIS_URL`, for example `redis://valkey:6379/1` on a Valkey the application already runs):
abuse and tool rates, concurrent turns per person, session-token request rates, console sign-in codes, failed sign-ins
and sign-outs are then shared ([shared limits](configuration.md#shared-limits-across-instances)), and the tasks talk to
each other ([what they tell each other](configuration.md#what-instances-tell-each-other)): a browser session may land
on any task at every request, so no sticky sessions are needed. A server voice call (WebRTC) stays on the task that
answered it. Without Redis every task counts alone and knows only its own turns: keep a browser session on one task
(sticky sessions). Redis failing never stops the service; each task falls back to its own memory and logs a warning.

Tasks may start together on an empty deployment: with `EVOKAI_STATE_DIR` on a shared volume the first one creates the
keys and the others read them, and with `EVOKAI_AUTO_MIGRATE` they prepare and migrate a Postgres database one after
the other.

## New versions

A few hours apart, one instance reads the list of published releases on GitHub, and Administration, Health tells the
deployment's owners when a newer one exists: what is new, the release's page, **Skip this version**. A dot in the side
menu says the same. Nobody else sees it, pre-releases are ignored, and no network is not an error.

The request carries nothing about your install: no version, no identifier, a fixed `User-Agent`. GitHub sees the
address it comes from, as for any request. `EVOKAI_UPDATE_CHECK=false` turns the check off; without the variable an owner
switches it on the same page. `EVOKAI_UPDATE_RELEASES_URL` reads a mirror of the list instead.

How to update depends on how Evokai was installed:

- **Kubernetes, Container Apps, ECS and the like**: deploy the new image the way you deploy the one you have, after a
  copy of the database, and run its migrations ([images](#images-lite-lite-with-voice-full),
  [signatures](#image-signing)). The console only shows the notice.
- **Docker Compose, built from the repository**: `git pull`, then `docker compose up -d --build`.
- **Docker Compose, with the published image**: `docker compose pull`, then `docker compose up -d`.
- **Docker Compose on one server, from the console**: below.

Copy the database first, whichever way: an older version does not run on a database that a newer one migrated.

### Updating from the console

Optional, for an install on one server with Docker Compose. It adds a second container, the **updater**:

```bash
docker compose -f docker-compose.yml -f docker-compose.updates.yml up -d
```

To keep it, write `COMPOSE_FILE=docker-compose.yml:docker-compose.updates.yml` in the `.env` file next to them. The
service then runs the published image, `ghcr.io/giordyfish/evokai:latest`, instead of one built on the server. Health
gets an **Update** button, which asks for confirmation, shows each step and, once the service is back, how it ended.

What happens after the confirmation:

1. The updater reads the release list on its own, checks that the version is published and newer, takes the image's
   digest from the registry and verifies its signature: it must be the one the release workflow made for that version.
2. It downloads that image, while the service still runs.
3. It stops the service and copies the database.
4. It replaces the container: same configuration, same volumes, new image. The new version migrates the database.
5. It waits for the service to answer as the new version, at most ten minutes (`EVOKAI_UPDATER_TIMEOUT_SECONDS`).

The service is down from step 3, usually for less than a minute; a large database takes longer to copy. If step 4 or 5
fails, the updater removes the new container, puts the copy of the database back and starts the old container again.
Each step is written to disk before it begins, so an updater or a server that stops half way finishes the work, or
undoes it, at the next start. Leave `docker compose` alone while an update runs. What was asked and how it ended are in the audit log (`deployment.update`,
`deployment.update.result`).

**Who can do what.** Who holds the Docker socket controls the server, so only the updater has it: the service never does.
The two share two folders and no port. The service can write one file there, with the version it would like, which the
updater reads and does not trust; the updater writes its progress in the other, read-only for the service. The image
repository, the signer and the project are the updater's own configuration: whoever took over the service could at most
ask for a published, signed and newer release of Evokai. If your rules do not allow a container with the Docker
socket, leave the updater out: the notice works without it.

**What it needs**, else the console says what is missing and the button stays off:

- Docker 25 or later, and Compose 2.24.4 or later;
- one container of the service, with `EVOKAI_AUTO_MIGRATE=true` and `EVOKAI_STATE_DIR` on a volume, as in
  `docker-compose.yml`;
- an image tag that does not name a version. The updater moves the tag on the server to the image it installed, so that
  `docker compose up -d` keeps running it;
- a database it can copy: a Postgres in the same Compose project, or SQLite on a volume. A managed database has backups
  of its own: update such an install by hand;
- access to the release list, the registry and Sigstore from the updater. Behind a proxy, give it `HTTPS_PROXY`.

**The voice and the full image** are published with a version in every tag. Give the one you run a tag of your own, and
tell the updater which it is:

```bash
docker pull ghcr.io/giordyfish/evokai:0.26.0-voice
docker tag ghcr.io/giordyfish/evokai:0.26.0-voice ghcr.io/giordyfish/evokai:installed
# in .env
EVOKAI_IMAGE=ghcr.io/giordyfish/evokai:installed
EVOKAI_UPDATER_FLAVOUR=voice
```

**Afterwards.** The updater itself, and any other container of the project that runs Evokai's image (a
[gateway proxy](gateway-proxy.md), for example), stay at their version until the next `docker compose up -d`, which
recreates them and leaves the service alone. `docker compose pull` moves the tag to the latest release without a copy
of the database: use one way or the other.

### Going back by hand

The last three copies of the database are kept: a Postgres dump in the updater's volume (`/updates/backups`), a SQLite
copy next to the database (`/data/evokai-backups`). The image that ran before the last update keeps the tag
`before-update`. Going back loses what was written after the copy.

```bash
docker compose rm -sf evokai        # the container only: the volumes stay

# Postgres
docker compose exec updater ls /updates/backups
docker compose exec -T updater cat /updates/backups/<copy>.dump | docker compose exec -T postgres \
  pg_restore -U evokai --clean --if-exists --create --exit-on-error -d postgres

# SQLite
docker compose run --rm --no-deps --entrypoint sh evokai -c 'ls /data/evokai-backups'
docker compose run --rm --no-deps --entrypoint sh evokai -c \
  'rm -f /data/evokai.db-wal /data/evokai.db-shm && cp /data/evokai-backups/<copy>.db /data/evokai.db'

docker tag ghcr.io/giordyfish/evokai:before-update ghcr.io/giordyfish/evokai:latest
docker compose up -d
```

## Commands

| Command | What it does |
|---|---|
| `evokai serve` | HTTP server on `EVOKAI_PORT` (8787), API under `EVOKAI_BASE_PATH` (`/agent`); with `EVOKAI_STATE_DIR` it reads (or first generates) its keys there, with `EVOKAI_AUTO_MIGRATE=true` it migrates first |
| `evokai init [--rotate-operator-key]` | Generates the keys in `EVOKAI_STATE_DIR` if missing (printing the operator key once) and migrates the database |
| `evokai migrate` | Alembic migrations with the runtime URL |
| `evokai db-setup` | With an **owner** URL, on Postgres: creates the runtime role (`evokai_app`, password from `EVOKAI_APP_DB_PASSWORD`) and the schema (`evokai`), migrates into it and grants the role USAGE + CRUD only. Idempotent. Elsewhere it only migrates. |
| `evokai bootstrap FILE` | Applies an application YAML (and `EVOKAI_BOOTSTRAP_APPS`) once |
| `evokai keygen srv\|adm\|signing\|encryption` | Prints a new server key, admin key, token signing key or Fernet key |
| `evokai rekey [--check]` | Encrypts every stored secret again with the first key of `EVOKAI_ENCRYPTION_KEYS`; `--check` only counts; exits 1 when a value no configured key decrypts is found ([rotating keys](#rotating-keys)) |
| `evokai openapi [--out F]` | The OpenAPI schema with the voice routes (input of the TypeScript client) |
| `evokai connectors list\|check FILE\|serve FILE` | The ready connectors and their keys; check a connector's configuration and list its tools; or serve one as a standalone MCP server (`--port`, `--token-env`) |
| `evokai updater` | Installs new versions of a Docker Compose install when an owner asks from the console; it runs in its own container (`docker-compose.updates.yml`, [new versions](#new-versions)) |
| `evokai purge` | Deletes conversations past their application's time to live (the service also does it hourly) |
| `evokai selftest` | Builds the app, imports the voice stack if installed and loads and runs the Prompt Guard model when `EVOKAI_PROMPT_GUARD_MODEL` is set, and the local personal data model when `EVOKAI_PII_MODEL` is, and what reads pictures when `EVOKAI_OCR_MODEL` is (used on read-only images) |


## Gates and images

```bash
scripts/ci.sh                    # ruff, ty, pytest (SQLite; Postgres too with EVOKAI_TEST_DATABASE_URL),
                                 # OpenAPI up to date, the client: lint, typecheck, test, build,
                                 # the UI components: lint, typecheck, test, build with the size budget,
                                 # then the console: typecheck, test, build
scripts/build-image.sh <registry/repo> <tag> [--flavour lite|full] [--cache-ref <ref>] [--with-voice]
                       [--with-prompt-guard <model folder>] [--with-pii-model <model folder>]
                       [--with-ocr-model <model folder>] [--no-push]
                                 # linux/arm64, smoke-tested read-only, pushed; prints the digest
```

### Images: lite, lite with voice, full

Evokai ships two flavours of one Dockerfile (`--build-arg IMAGE=lite|full`), and the voice stack ([server
speech](voice.md), WebRTC voice) with `--build-arg VOICE=1`. A release publishes three images:

| Image | Installs | Tag | Size (linux/amd64, uncompressed, measured 17 November 2026) |
|---|---|---|---|
| `lite` (default) | Evokai, the harness core with Code Mode, compaction and subagents, and every harness extra under 30 MB (`harness-lite` in pyproject.toml) | `<commit>` | 1.07 GB |
| `lite` with voice | the same and the `voice` extra | `<commit>-voice` | not measured |
| `full` | every harness extra that resolves (`harness`) and `voice` | `<commit>-full` | 2.79 GB without voice; not measured with it |

Voice stays off until `EVOKAI_VOICE_ENABLED=true`, whatever the image: `<version>` suits the browser's own speech,
`<version>-voice` server speech on the small image.

The lite image leaves out the extras over 30 MB each, measured as their site-packages beyond Evokai's base: pixeltable
(574 MB, with pyarrow, pandas and av), prompt-injection-defender-ml (186 MB, onnxruntime and numpy), playwright
(168 MB), smol (93 MB), temporal (52 MB), ipython (49 MB) and daytona (38 MB). Their capabilities
are listed there with `installed: false` and the reason «not in the lite image» (Permissions, Capabilities), and are
left out of a run like any capability that is not installed. Every other extra is in both (the integrations about
20 MB each, sharing their MCP client; e2b 27 MB; coder 27 MB; modal 26 MB; the rest smaller).

`scripts/build-image.sh --flavour full` tags `<tag>-full` (with voice), `--with-voice` on lite `<tag>-voice`; the smoke
test (read-only root, no network, no capabilities, uid 1001) runs on each, and `evokai selftest` prints the flavour and
the voice stack (`ok flavour=lite voice=yes ...`, its models loaded offline), which the build checks. The release
workflow (`.github/workflows/release.yml`) publishes all three.
`--no-push` builds and smoke-tests locally and prints the image's size. The capability worker image
(`workers/capability`) is separate from both ([capabilities](capabilities.md#separate-workers)).

### Recorded HTTP cassettes

Most tests use hand-written fakes (scripted models, a fake MCP server). `tests/test_recorded.py` adds real traffic,
recorded once with [vcrpy](https://vcrpy.readthedocs.io) (through pytest-recording) at the HTTP boundary: Bedrock
Runtime through botocore's urllib3, MCP through httpx. The tests drive Evokai through its HTTP API and assert on the
events a client receives, so they do not depend on how a turn runs inside. Cassettes live in `tests/cassettes/`.

- **Replay is the default.** A plain `pytest` (and `scripts/ci.sh`) runs with `--record-mode=none`: a request that is
  not in its cassette fails instead of reaching the network. A test whose cassette has not been recorded yet is
  skipped and says so.
- **Recording is opt-in**, with `scripts/record-cassettes.sh mcp` (against the reference MCP SDK's server on
  `127.0.0.1:8765`, no credentials) or `AWS_PROFILE=<profile> scripts/record-cassettes.sh bedrock` (a few calls to
  Claude Haiku 4.5 in `eu-north-1` with tiny prompts; the profile needs Bedrock access to that model). The script
  replays what it recorded, offline, and runs `gitleaks dir tests/cassettes` when gitleaks is installed.
- **No secrets in cassettes.** `Authorization`, cookies, every `x-amz-*` and `amz-sdk-*` header (signatures, dates,
  session tokens), API keys in query strings and the user agent are dropped before anything is written;
  `test_cassettes_carry_no_secrets` checks every cassette in the repository, and they must pass gitleaks before they
  are committed. Replaying signs with throw-away keys and ignores the local AWS configuration.
- **Bodies are not matched** (the system prompt carries the date): requests to the same model or server are answered
  in the order they were recorded. Re-record when an outgoing request changes in substance (a new tool, another model).
- **Seeds** (`tests/cassettes/seeds/`) hold what a provider cannot be made to send on demand, written by hand: the
  fallback test's throttling answer. Recording copies the seed into place and adds the real interactions after it.

| Cassette | What it covers | Recorded |
|---|---|---|
| `test_mcp_streamable_http_tools_list_and_call` | initialize, `tools/list` and `tools/call` over streamable HTTP (event-stream answers, session id) | against the reference SDK server |
| `test_bedrock_converse_stream_turn_with_a_tool_call` | a ConverseStream turn: a tool call, the MCP result, the answer | needs a Bedrock profile |
| `test_bedrock_fallback_after_a_throttled_primary` | the primary throttled (seed), the fallback answers | needs a Bedrock profile |

`test_a_cassette_records_and_replays_botocore_event_streams_and_httpx` needs no cassette: it records against local
stand-ins (a Bedrock endpoint speaking the AWS event stream, the fake MCP server over real HTTP) into a temporary
cassette and replays it with the stand-ins stopped.

### An image with Llama Prompt Guard 2

The default image has no local classifier. To bake one in (see [security](security.md#injection-classifiers) for the
license and what to do first):

```bash
HF_TOKEN=hf_... uv run scripts/export-prompt-guard.py \
  --model meta-llama/Llama-Prompt-Guard-2-86M --out models/prompt-guard     # or --model <your downloaded folder>
scripts/build-image.sh <registry/repo> <tag> --with-prompt-guard models/prompt-guard
# which is: docker buildx build --target runtime --build-arg PROMPT_GUARD=1 \
#             --build-context prompt-guard-model=models/prompt-guard .
```

The export runs once on a workstation (PyTorch and Transformers live only in that script's own environment) and
checks that ONNX Runtime and PyTorch agree on sample texts. The build installs the `prompt-guard` extra (ONNX Runtime,
`tokenizers`, NumPy, about 150 MB installed), copies the folder to `/opt/prompt-guard` and sets `EVOKAI_PROMPT_GUARD_MODEL`; the
smoke test loads and runs the model with no network. Nothing is downloaded during the build or at run time. The model
folder is about 1.1 GB (about 340 MB with `--int8`); keep it out of the repository and the build context, it travels
only through `--build-context`.

### An image with the local personal data model

The `strong` [level of `pii.model`](security.md#levels-of-piimodel) needs a model the default image does not have:

```bash
python scripts/fetch-pii-model.py models/pii      # 343 MB, a pinned revision, checked file by file
scripts/build-image.sh <registry/repo> <tag> --with-pii-model models/pii
# which is: docker buildx build --target runtime --build-arg PII_MODEL=1 --build-context pii-model=models/pii .
```

The build installs the `pii` extra (the same libraries as `prompt-guard`), copies the folder to `/opt/pii-model` and sets
`EVOKAI_PII_MODEL`; the smoke test loads and runs it with no network. Give each instance about 0.8 GB of memory more.
Without Docker: `pip install 'evokai[pii]'` and `EVOKAI_PII_MODEL=models/pii`.

### An image that reads the text in pictures

[Text in pictures](security.md#text-in-pictures) needs two small networks the default image does not have:

```bash
python scripts/fetch-ocr-model.py models/ocr      # 18 MB, pinned revisions, checked file by file
scripts/build-image.sh <registry/repo> <tag> --with-ocr-model models/ocr     # with --with-pii-model too, if you like
# which is: docker buildx build --target runtime --build-arg OCR_MODEL=1 --build-context ocr-model=models/ocr .
```

The build installs the `ocr` extra (ONNX Runtime, NumPy, Pillow), copies the folder to `/opt/ocr-model` and sets
`EVOKAI_OCR_MODEL`; the smoke test loads and runs it with no network. Give each instance about 1 GB of memory
more: a screenshot takes 0.2 to 0.6 GB while it is read, the largest picture accepted about 0.9 GB.
Without Docker: `pip install 'evokai[ocr]'` and `EVOKAI_OCR_MODEL=models/ocr`.

The image (with the console built in) runs as uid 1001 on a read-only root filesystem with a tmpfs `/tmp`, listens on 8787
and has a health check on `{EVOKAI_BASE_PATH}/health`. Released images are published to
`ghcr.io/giordyfish/evokai` by `.github/workflows/release.yml` ([releasing](releasing.md)).


## Supply chain

### SBOMs

`scripts/sbom.sh [--out DIR] [--image REF]` writes CycloneDX JSON bills of materials:

| File | Source | Tool |
|---|---|---|
| `python.cdx.json` | `uv.lock`: runtime dependencies and extras, no dev tools | `uv export --format cyclonedx1.5` |
| `client.cdx.json`, `console.cdx.json` | `package-lock.json` of the client and the console, production dependencies | `npm sbom` |
| `image.cdx.json` | the pushed image (OS packages, Python and npm packages inside it) | syft 1.55.0, pinned by checksum and downloaded when missing |

A pipeline runs it after the image is pushed (`--image <repo>@<digest>`) and keeps `sbom/` as the build's
artifacts (`evokai-sbom-<commit>`). The image SBOM only warns when syft cannot be fetched, unless `SBOM_STRICT=1`.

### Third-party licences

The SBOMs list every dependency with its licence. Two Python packages of the service are under the GNU Lesser General
Public License: `num2words` (LGPL-2.1, numbers in spoken text) and `psycopg` (LGPL-3.0, when installed with the
Postgres tooling). They are used unmodified, as separately installed packages that can be replaced with another
version of the same library, and their source code is on the Python Package Index and in their own repositories;
an image that ships them carries their licence files in their `dist-info` folders.

### Image signing

`scripts/sign-image.sh <repo>@sha256:<digest> [--sbom sbom/image.cdx.json]` signs the image with cosign (2.6.5,
pinned by checksum) and attests its SBOM (`--type cyclonedx`). It signs digests only, never tags, and does nothing
(exit 0) without credentials, so CI always calls it:

- **KMS key** (recommended on AWS): `COSIGN_KEY=awskms:///alias/evokai-cosign`. Create an asymmetric KMS key
  (`ECC_NIST_P256`, `SIGN_VERIFY`) in the deployment's region; the build role needs `kms:Sign`, `kms:GetPublicKey`
  and `kms:DescribeKey` on it, and pushing the signature needs the same ECR push permissions as the image. Any other
  cosign key reference works too (`gcpkms://`, `hashivault://`, a key file with `COSIGN_PASSWORD`).
- **Keyless** (Sigstore): with an OIDC identity (`SIGSTORE_ID_TOKEN`, or GitHub Actions' token): a short-lived Fulcio
  certificate for that identity, recorded in the public Rekor log. A CI without an OIDC identity for Fulcio uses a
  key instead.

Verify before deploying (an infrastructure pipeline can refuse unsigned images):

```bash
# KMS
cosign verify --key awskms:///alias/evokai-cosign "$IMAGE@sha256:<digest>"
cosign verify-attestation --key awskms:///alias/evokai-cosign --type cyclonedx "$IMAGE@sha256:<digest>"
# keyless (the release workflow of Giordyfish/evokai)
cosign verify "ghcr.io/giordyfish/evokai@sha256:<digest>" \
  --certificate-identity-regexp '^https://github.com/Giordyfish/evokai/' \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com
```

## HTTP hardening

Every response carries `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, a `Referrer-Policy`,
`Cross-Origin-Opener-Policy: same-origin` and, for the API, `Content-Security-Policy: default-src 'none';
frame-ancestors 'none'` and `Cache-Control: no-store` (the console has its own strict CSP).
`Strict-Transport-Security` is added when the request arrived over HTTPS, directly or through a proxy that sets
`X-Forwarded-Proto: https`. The browser session API (`/v1/session/*`) answers CORS for the origins the applications
allow (never with credentials); bodies over 2 MB there (a recording to transcribe: `EVOKAI_TRANSCRIBE_MAX_BYTES`;
speech and tool results: 256 KB), or 8 MB elsewhere, get 413. See
[security assessment](security-assessment.md).
