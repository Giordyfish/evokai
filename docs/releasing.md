# Releasing

Work lands on `develop`; `main` holds what is released and changes only through a pull request from `develop` (or a
`hotfix/...` branch). A release is a tag `vX.Y.Z` on `main`. `.github/workflows/release.yml` then makes sure every
gate passed on that commit's tree (see [how a release proves the gates](#how-a-release-proves-the-gates)) and
publishes:

| What | Where | How |
|---|---|---|
| The service image, linux/amd64 and linux/arm64: `lite`, `lite` with the voice stack, and `full` (with the voice stack) ([images](deployment.md#images-lite-lite-with-voice-full)) | `ghcr.io/giordyfish/evokai:X.Y.Z` (and `latest`), `ghcr.io/giordyfish/evokai:X.Y.Z-voice`, `ghcr.io/giordyfish/evokai:X.Y.Z-full` | `GITHUB_TOKEN`, each architecture built and smoke-tested on its own native runner (`evokai selftest` must report its flavour and `voice=yes` or `voice=no` as built), then joined in one multi-arch index, tagged and signed keyless with cosign (`scripts/sign-image.sh`), with build provenance and an SBOM attestation |
| The Python client `evokai-client` | [PyPI](https://pypi.org/project/evokai-client/) | trusted publishing (OpenID Connect): no token in the repository |
| `@evokai/evokai-client` and `@evokai/evokai-ui` | [npm](https://www.npmjs.com/org/evokai) | `npm publish --provenance` with the `NPM_TOKEN` secret |
| The aliases `evokai` on PyPI (installs `evokai-client`) and `evokai` on npm (re-exports `@evokai/evokai-client`) | PyPI and npm | as above ([clients/aliases](../clients/aliases)) |
| Evokai Desktop: installers for Linux, Windows and macOS, the list of updates and the checksums | a draft [GitHub release](https://github.com/Giordyfish/evokai/releases) | `desktop.yml`: each built and tried on its own system; then a job of its own, the only one with the key, signs the updates |

The service itself is distributed as the image, not on PyPI: its migrations (`migrations/`, `alembic.ini`) and the
built console (`admin/dist`) live outside the Python package, so a wheel of it would not run on its own. The capability
worker (`workers/capability`) is built from its own Dockerfile and is not published by this workflow.

A tag with a suffix (`v0.2.0-rc.1`) is a pre-release: the image gets no `latest` tag and npm gets the `next`
dist-tag.

## How a release proves the gates

Nothing is published unless every gate of the CI workflow passed on exactly the code that is tagged. The job **CI
passed on this tree** looks for a successful CI run, triggered by a push to `main` or `develop`, whose commit has the
same git tree as the tagged commit (it reads each tree from git, not from the run's summary). The same tree means the
same code, the same `.github/workflows/ci.yml` and the same `scripts/ci.sh`, so that run proves the gates.

The gates run once on the same code. A CI run that passed records the git tree it tested (the artifact `ci-tree-<tree>`,
kept 30 days; for a pull request it is the tree of the merge with its base), and the first job of every later run,
**Same code already tested**, looks for it: the push to `develop` after a merge, the release pull request and the push to
`main` find it and pass in seconds. When `develop` moved in the meantime, or one byte differs, the tree is another and
everything runs. Only runs of this repository count, never a fork's or Dependabot's. To run everything again on the same
code, start the CI workflow by hand (**Run workflow**).

When no such run has succeeded, the job waits for one that is still running on that tree (the push to `main`, for
instance). When there is none, the job **Gates** runs the whole CI workflow on the tag itself, and every publishing job
waits for it. A tag on a tree that never passed CI therefore cannot publish.

## How the images are built

Each image (`lite`, `lite` with voice, `full`) is built once per architecture, linux/amd64 on `ubuntu-latest` and
linux/arm64 on `ubuntu-24.04-arm` (free for public repositories), natively, without emulation. Each build pushes its
image by digest only, with its provenance (`mode=max`) and SBOM attestations, and runs the smoke test (read-only root,
no network, no capabilities, uid 1001) on that architecture. Only a digest that passed its smoke test is handed on.
Then one job per image joins the two digests in a multi-arch index with `docker buildx imagetools create`, checks
that the index holds exactly linux/amd64 and linux/arm64, tags it (`X.Y.Z`, `latest`, `-voice`, `-full`) and signs
the index digest keyless with `scripts/sign-image.sh`, from `release.yml` itself, so the signing identity is the
release workflow. No tag points at an image before both of its architectures passed. Each image is tagged on its
own: a failed build of one image does not hold back the others, and **Re-run failed jobs** finishes it.

## Cutting a release

1. Set the same version everywhere: `pyproject.toml`, `clients/python/pyproject.toml`,
   `workers/capability/pyproject.toml`, `clients/typescript/package.json`, `clients/ui/package.json` (its version and
   its peer dependency on `@evokai/evokai-client`), `admin/package.json`, `desktop/src-tauri/Cargo.toml`, and the aliases in `clients/aliases` (their
   versions and their dependency on the client). Refresh the lockfiles (`uv lock`,
   `uv lock` in `clients/python` and `workers/capability`, `npm install --package-lock-only` in the three npm
   folders, `cargo update -p evokai-desktop --offline` in `desktop/src-tauri`). The workflow's first job refuses a tag that does not match.
2. Move the entries under **Unreleased** in [CHANGELOG.md](../CHANGELOG.md) to a new section with the version and
   the date.
3. Run `scripts/ci.sh`, commit to `develop`, then open a pull request from `develop` to `main` and merge it when CI
   is green.
4. Tag and push the tag: `git tag -s vX.Y.Z -m "Evokai X.Y.Z" && git push origin vX.Y.Z`.
5. When the draft GitHub release is there, read it (the notes are the changelog's section, the files
   are Evokai Desktop's) and publish it as the latest. Only then do the installs hear of the version: servers show the
   notice, and the computers with Evokai Desktop update.

The Mac's installer is built apart, because GitHub often has no free Mac: the draft appears without it and can be
published. A job that found no Mac is asked for again by itself (`retry-mac.yml`, for about five hours; then **Re-run failed
jobs**), and its files join the release when they are ready, published or not. Until then a Mac keeps the version it has.
A Mac build that starts and fails is a defect: it stays red and holds back the Mac only.

## One-time setup

### GitHub repository

- **Settings, Actions, General, Workflow permissions**: read-only `GITHUB_TOKEN` is enough; the jobs ask for what
  they need (`packages: write`, `id-token: write`).
- **Settings, Environments**: create `pypi`, `pypi-alias`, `npm` and `desktop`. Restrict all four to tags matching `v*`
  (deployment branches and tags), and add yourself as a required reviewer if every publish should wait for a click.
- **Settings, Code security**: enable private vulnerability reporting (it is how [SECURITY.md](../SECURITY.md) and
  the code of conduct receive reports), Dependabot alerts and secret scanning.
- **Rulesets**: `main` takes changes only through a pull request with the CI checks green (no direct push, no force
  push, no deletion; the check **Pull request source** refuses any branch other than `develop` or `hotfix/...`);
  `develop` takes pull requests with the CI checks green, and the maintainer may push to it directly. For the DCO
  sign-off to be enforced too, add the DCO GitHub App. The required checks, on both branches, are every job of the CI
  workflow: `service (Python 3.12)` and `service (Python 3.14)` (each the result of **service checks** and of the parts of the
  suite on SQLite), `service (Postgres, Python 3.14)` (the parts on Postgres), `Python client (Python 3.10)`,
  `Python client (Python 3.15)`, `TypeScript client (Node 22)`, `TypeScript client (Node 26)`,
  `UI components (Node 22)`, `UI components (Node 26)`, `Admin console`, `Capability worker`,
  `Quick start (Docker)` and `Workflow security (zizmor)`, plus `Pull request source` on `main`.
- The actions in both workflows are pinned to commit SHAs; Dependabot (`.github/dependabot.yml`) keeps them current,
  and the CI job **Workflow security** runs zizmor on every change.

### Evokai Desktop's update key

An installed program accepts an update only when it is signed with Evokai's own key. The public half is in
`desktop/src-tauri/tauri.conf.json`; the private half and its password are the secrets `DESKTOP_UPDATE_KEY` and
`DESKTOP_UPDATE_KEY_PASSWORD` of the environment `desktop`, restricted to tags matching `v*`. Keep a copy of both outside
GitHub: **a lost key means that no installed program can ever be updated again**, only installed anew by hand, and a
stolen one lets its holder publish updates to whoever they can redirect.

The builds never see it: they sign with a key made on the spot, and the job `desktop-sign` signs what they made. It
stops the release when the signature is not of the key the programs know.

To make a new pair: `npx tauri signer generate -w desktop-updater.key`. Changing the key of programs already installed:

- **While the old key still exists** (it may have been stolen, say): put the new public half in `tauri.conf.json` and publish
  that version signed with the **old** key; the check in `desktop/publish.py` compares with the new one, so it must accept
  the old one for that release. Who installs it follows the new key from then on; who skips it installs again by hand.
- **When it is lost**: publish with the new pair and tell people to install once more, with the same command or installer.
  Their data and settings stay. The programs already installed refuse the version and keep working as they are; they only
  say that the update did not succeed, so the news must reach people another way.

The installers carry no paid certificate from Microsoft or Apple, so the systems warn the person who downloads one with a
browser ([Evokai Desktop](desktop.md#install)).

### GitHub Container Registry

The first push creates the package `ghcr.io/giordyfish/evokai`, private by default. Then, in the package's settings:

- **Change visibility** to public, so the image can be pulled without a login;
- **Manage Actions access**: make sure the `Giordyfish/evokai` repository has the **Write** role (it has it when the
  package was created by its workflow, which links them).

Verify a released image with the keyless command in [deployment](deployment.md#image-signing).

### PyPI (trusted publishing)

No API token is stored anywhere. On PyPI, signed in as the owner:

1. **Your account, Publishing, Add a new pending publisher** (the project does not exist before the first release).
2. PyPI project name `evokai-client`; owner `Giordyfish`; repository `evokai`; workflow name `release.yml`;
   environment `pypi`.
3. Add a second pending publisher for the PyPI project name `evokai` (the alias), the same except the environment:
   `pypi-alias` (PyPI refuses two pending publishers with the same repository, workflow and environment).
4. The first tag creates both projects. Afterwards each publisher shows under its project's **Publishing** settings.

Optionally do the same on TestPyPI and try a pre-release tag there first (change the publish step's
`repository-url` for that run).

### npm (trusted publishing)

No npm token is stored anywhere: the release job proves its identity to npm over OpenID Connect (npm 11.5.1 or
newer) and gets a short-lived token for the publish.

1. Create the **`evokai` organisation** on npmjs.com (free for public packages), so the `@evokai` scope belongs to
   you, and enable two-factor authentication on your account.
2. A package must exist before it can name a trusted publisher, so the very first release of a new package goes out
   with a granular access token (read and write on all packages, allowed to bypass two-factor authentication for
   publishing), stored as the secret `NPM_TOKEN` of the `npm` environment and passed as `NODE_AUTH_TOKEN` to the
   publish step.
3. Then, on npmjs.com, for each package (`@evokai/evokai-client`, `@evokai/evokai-ui`, `evokai`): **Settings,
   Trusted publishing, GitHub Actions**, with organisation or user `Giordyfish`, repository `evokai`, workflow
   `release.yml` and environment `npm`. Under *Allowed actions* allow **publish** (the workflow publishes directly)
   and leave **dist-tag** off. Optionally set **Publishing access** to require two-factor authentication and
   disallow tokens. (Allowing only staging is stricter: the workflow would then run `npm stage publish` and every
   version would wait for a maintainer's approval with two-factor authentication.)
4. Delete the token on npmjs.com and the `NPM_TOKEN` secret on GitHub.

The packages carry `publishConfig.access: public`; `--provenance` links each published version to the workflow run
that built it (shown on its npm page).
