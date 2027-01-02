# Changelog

All notable changes to Evokai are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to
[Semantic Versioning](https://semver.org/spec/v2.0.0.html). While the version is 0.x, a minor release may break
interfaces; breaking changes are listed under **Changed** or **Removed** with what to do.

## [Unreleased]

## [0.26.0] - 2027-01-02

### Security

Evokai's own code was read from end to end for weaknesses, and everything found was corrected or is listed as a known limit
in the guide it belongs to. We know of no abuse of any of it. **Update as soon as you can if other people reach your Evokai**, above
all its gateway, its proxy, its channels or its public pages. What was corrected, by kind:

- **Data that left as written.** Parts of a request nobody had described, quoted passages, file names, words hidden in a PDF, an
  Office file or a picture, a text in another alphabet, a file written as text: all are read like the rest now, or counted
  as unread. A link or a picture on another site never receives a hidden value back.
- **Rules that could be gone round.** Every action in an answer of an AI is judged, whatever its shape; commands are read
  as the shell that runs them reads them; what the proxy does not recognise is refused or said, not passed.
- **Somebody acting as somebody else.** Who approves, who shares, who signs in and for whom a key works are checked against what the
  provider and the directory say, and again while a call waits.
- **Secrets sent to the wrong place.** A secret of the installation goes only to the application and the server it is for.
- **One sender stopping everybody.** Texts, patterns, files, archives, drawings, connections and answers have a size and a time.
- **Limits that did not hold.** Requests under way, unfinished answers, speech and voice calls count towards the caps.

### Changed: what to check before updating

- **Secrets named by a connector, a channel or a workflow.** The variables must be listed in `EVOKAI_CONNECTOR_SECRET_ENVS`
  (channels too, for passwords and webhook secrets saved with the API) or in the new `EVOKAI_WORKFLOW_SECRET_ENVS`. An entry may
  say whose the variable is and where it goes: `NAME@app`, `NAME:host`, `NAME@app:host`. A variable another application
  uses is refused unless an entry names the application. See [configuration](docs/configuration.md).
- **Microsoft Entra ID.** Who approves must have an address the provider vouches for: with a single tenant set
  `unverified_email: true`, or connect [the directory](docs/directory.md).
- **GitHub accounts without a public e-mail** are labelled `github:<number>` on the company proxy: change the labels you wrote.
- **The company proxy** serves private addresses only: for computers that reach it from the internet list their networks in the new
  `EVOKAI_PROXY_CLIENTS`. It checks who signed a ChatGPT login against the keys at `auth.openai.com`, which it must reach. Unknown senders
  may send 2 MB, the names of the connection, of the certificate and of the request must be the same (421), and every writing
  request to OpenAI's, Anthropic's and Copilot's interfaces needs a person Evokai knows. An organisation counts for 14 days after the
  provider last named it.
- **The list of MCP servers** of a company that blocks new ones: a server that a project's `.mcp.json` starts with `npx`, `docker`, `python`
  and the like is `npx (in a project)`, with a decision of its own. Blocks now work in Gemini CLI, Copilot, Vibe and OpenCode too.
- **Evokai Desktop with a company**: joining by sign-in needs the server's `EVOKAI_PUBLIC_URL` to be the address people type. Before
  joining, and when they change, the person reads that a supervisor is on, which skills arrive by themselves and the instructions.
- **The console asks to sign in again** after the update, and Evokai Desktop's pages open from Evokai Desktop.
- **Mail servers** of a channel show a valid certificate: for one signed by yourselves set `SSL_CERT_FILE`. One on a private
  address must be in `EVOKAI_OUTBOUND_PRIVATE_ALLOW`.
- **Several replicas updated one at a time**: until the last one is new, a console page may be told `console_header` by an old one.
  Reload it when the update is over.
- **Connectors**: GitHub, Logfire and StackOne go only to the provider's own hosts (GitHub Enterprise needs a custom
  connector), `ssh_args` is refused, and `evokai connectors serve` answers only JSON from its own pages.
- **Roles**: some changes of an operator now ask for an owner, as do the model rules of a gateway. See
  [console sign-in and roles](docs/configuration.md#console-sign-in-and-roles).
- **Approving from your own application** keeps working with the server key; a console login decides only in the console.
- **A shared server** whose address, configuration or sign-in changes stops being shared until an owner shares it again.
- **Voice calls** end when their token does, unless the client renews it: update the clients with the service.
- **Sizes**: 32 MB for a model request on a gateway, 1 MB for a computer's own reports, 50 MB for a connector's file,
  120 seconds, 30 million characters and 50,000 passages for a knowledge document, 100 steps for a workflow. Speech takes
  WAV, MP3, Ogg, WebM, MP4, M4A, FLAC and AAC. What is over is refused with the reason.
- **ChatGPT with a subscription** is judged by its own terms on a gateway (`connection:chatgpt` in the providers' file): declare those of
  your plan in `EVOKAI_PROVIDERS_FILE`.
- **Runs**: `store: true` is refused where the application does not keep conversations, and `costUsd` is null when a console
  login, not a key, asked for the run.

### Added

- **Evokai Desktop no longer hides you from Claude Code.** It writes the e-mail of your account and your name in Git by itself in
  almost every conversation, so almost every one began with a notice about data its provider already has. In Claude Code alone
  they now go as they are, yours and nobody else's; a switch under *Your words* hides them again, and with a company its
  rules decide. See [Your words](docs/desktop.md#your-words).

### Changed

- A confirmation in the console has a box to tick, which says what was read.
- One person may use a quarter of the console assistant's monthly cap, unless an owner set another.
- Files that come back with values hidden have no thumbnail, older version, comment or place the picture was taken.
- **Evokai Desktop hides more of the chats**: titles, projects, memories and searches too. Your values come back for your own
  programs only: another site, a page somebody shared and, on Linux, another account of the computer see the placeholders.
- **Commands are read better.** Equivalent options (`-f`, `--force`), wrappers such as `sudo` and `find -exec`, and paths written in
  another way follow the same rule; comments and a text written to a file are no longer taken for commands. An action too long or
  too odd to be read is stopped where a list of commands or addresses is enforced.
- A gateway writes `(unconfirmed)` beside a person the provider did not confirm, and tells in *Activity* of answers and
  messages it could not read (`answer_not_read`, `unfinished_message`, `write_partly_read`, `action_not_read`).
- **Evokai Desktop: a shorter Protection page.** Ten panels, one under the other, are now four tabs: *Your AIs*, *What to
  hide*, *Windows and marks*, *Controls*. The controls open one group at a time, and a closed group says how many are on.
  *Try it* follows the AI you chose the rules for. What the strong level or the pictures could not download is told on
  every tab.
- **Evokai Desktop: one place for the settings.** *Settings* is at the bottom of the menu, and holds updates and start
  (*General*), appearance and language, the modules and the status, which were three entries in two places.

### Fixed

- **Much of what programs write was taken for somebody's data.** Measured on real conversations of a coding tool, read again
  with the old rules and the new ones. No longer hidden:
  - as a phone, a document or a customer's code: the id of a run or of a row, a size, a number in a path, in a file's name or
    among the columns of a table. In the coding tools a number alone counts only when somebody is named near it or a word
    says what it is; in the chats a number alone is still hidden, because it may be your answer;
  - as a card: a size followed by a date in a list of files. A card also has the length its network gives;
  - as a VAT number: one id of eleven digits in ten, by chance. Now a tax office gave it, or a word says so;
  - as an e-mail address: `git@` of a repository, the units of systemd, a decorator in a diff;
  - as an address: «via» before a proxy, a method or a version, the name of an environment, `address: order.address`;
  - as a name: the owner of a file written twice, the names of programs, of folders and of variables;
  - as a secret: an expression that fetches it (`secret=$(pass show db)`, `row.client_secret`);
  - as a fact about somebody or a birth: an acronym (`AWS`), an amount of memory, the date of a decision.
- The address of a GitHub repository was hidden as somebody's user name: now only a person's page is.
- **Some values went out as written.** At the *basic* level, a phone or an e-mail address right after an emoji (`📞333...`); at
  *basic* and *light*, a payment card right after an hour (`10:22 4111...`). They are hidden now.

## [0.25.1] - 2027-01-01

### Added

- **The files you give to Microsoft 365 Copilot can be checked too.** Its page puts them in your OneDrive at work, where
  Evokai did not look. A new choice under the chats, off at first, reads those files alone before they get there and hides
  the data in them, as with the other AIs. It opens the connections to your OneDrive with a certificate of its own, and
  passes everything else unread: the page says how it works, what it does not cover, and when a program does not accept it.
  See [Files given to Microsoft 365 Copilot](docs/desktop.md#files-given-to-microsoft-365-copilot).

### Fixed

- **After *Cancel* on a file, the chats stopped working for two minutes.** Evokai refused everything Claude, ChatGPT and the
  others sent, as if each message had been cancelled, and while the question about a file was open their pages waited. Now
  only that file does not go. It also happened when a file Evokai cannot read got no answer.
- At the turn of the year, the days under the chart of *Activity* were written one over the other.
- On Linux, the version started after an update, or after opening Evokai again while it was quitting, still used some files
  of the version before, which stayed open until the next start.
- **Microsoft 365 Copilot and Copilot did not ask before hiding**, as the guide said: what you wrote went hidden without a
  word. The window now opens there too, and a message you cancel in Microsoft 365 Copilot is answered with Evokai's notice.
- **Copilot at its new address, `copilot.com`, was not read**: what you wrote there was not protected.
- **In a pause, an app that kept its connection open was refused** instead of going on by itself, until it connected again.
- **In a pause, a program that keeps the proxy it was started with could reach a service the company blocks.** A pause never
  opens what the company blocks, for any program.
- **ChatGPT refused a picture with something covered in it** (*Text in pictures* on): it said *Upload failed*.
- When a file could not go with its data hidden, the site showed a code (`file_changed`) in place of Evokai's message.

## [0.25.0] - 2027-01-01

### Added

- **Files in the chats are protected.** Evokai Desktop reads a file before it leaves (PDF, Word, Excel, PowerPoint,
  OpenDocument, EPUB, CSV, text and code), asks in its window, and hides the data inside the file, which keeps its look. A
  file it cannot read, or one with pictures and scans inside, goes only with your yes. It covers Claude, ChatGPT, Gemini,
  Le Chat and Grok, and the documents that coding tools send whole.
- **A choice for files of their own**, on the *Protection* page: ask for each one, hide without asking, or do not check.
- **Files the AI makes come back with your values**, in the same formats, when you download them from a chat.
- **The AI of a chat is told what a placeholder is**, with a few lines at the end of the message that the page does not show.
  Coding tools had it already.
- **Claude, ChatGPT and Gemini as their sites are now**: messages, the mark, the lock, chats opened again and cancelled
  messages were tried on the three sites with real accounts, and follow the formats they use since December 2026.

### Changed

- **The Program page of Evokai Desktop is now called *Settings***.

### Fixed

- **Evokai Desktop opened again while it was still quitting showed the window that was going away.** It now ends first, says
  *Closing…* beside the clock, and then starts by itself with a new window.
- **Claude Code at times did not mark a message** although its data was hidden, and drew the lock on a value you had chosen to
  send as it is.
- **The same message sent twice to Gemini was not asked about the second time**, and two files with the same data shared one
  answer.
- **A choice made for a file held for the messages after it** for ten minutes. Now it is about that file, unless you say
  *always*.
- **What the sites of ChatGPT and Gemini send by themselves was counted as requests**, ChatGPT's under Codex.
- The `researcher` capability made an agent's answer fail where the agent has no sandbox: it now says that it needs one.

## [0.24.1] - 2026-12-31

### Added

- **Evokai fixes an app that goes elsewhere.** When an old setting sends an AI past Evokai, *Protection* shows the file, the
  setting and the address, and *Fix* takes out that setting alone, after a copy and with the computer's password when the file
  is the administrator's. *Close and reopen* does the rest for Claude Desktop, on Linux.
- **The usual kinds of data can be chosen one by one**: phone numbers, e-mail addresses, IBANs and the others can go as they
  are, for every tool or for one.

### Changed

- **The Protection page is short.** One row for each AI, whatever the ways to use it, instead of three lists; Microsoft
  Copilot has its own. All the other AIs are in one row, *Open*, *I choose* or *Blocked*, with a list to search.
- **The window that asks has the wizard**, and shows what you wrote beside what the AI will read. It lists every value, in
  a list that scrolls, and each one can be hidden or sent in clear on its own. The wizard makes a different gesture for
  each answer; *Protection* can keep it still, or do without it.
- **The time of that window stops as soon as you touch it**, and goes on after a minute without you doing anything. The timer
  can be turned off: then the window stays until you answer.
- **Evokai asks again at every message.** Without *Remember the choice for this data*, a choice made in the window is
  about that message: until now it held for ten minutes, also for the next messages with the same value.
- **The values put back in an answer have a lock**, in Claude Code, in Codex and in the chats, so that they do not look like
  the AI's own words. Never in code blocks; a switch turns it off (`gateway.locks`).
- **The mark says where the data was** when you did not write it: in the tool's notes, in a file, in a command's output.

### Fixed

- **The question window and the first page of Evokai Desktop follow the theme and the language chosen in the console.**
  They took the computer's: on a dark desktop they stayed dark with a light Evokai.
- **Closing Evokai Desktop no longer stops the sessions already open.** Claude Code, Codex and the others read their
  settings when they start, so an open session went on calling an address where nobody answered. A small process now
  takes Evokai's place and passes everything straight to the provider, without reading it, until Evokai is opened
  again. A pause no longer cuts the Claude Code inside Claude Desktop either.
- **A tool with a parameter called `type` no longer stops every message.** With the text in pictures read, Evokai failed on
  it and Claude Code showed *500 Something went wrong*. A request Evokai cannot read is now refused once, with a sentence
  that says so, instead of being repeated ten times.
- **Numbers in a program's output are not taken for phone numbers**: sizes, times, identifiers.
- **A message you cancel does not come back with the next one.** Claude Code, Codex, Gemini CLI, OpenCode and Vibe send
  the whole conversation every time: the window asked again about everything you had cancelled, and it then went with the
  new message. Evokai takes those messages out of what is sent, and so those a control stopped.
- **A new conversation asks too.** Data in what the tool adds by itself to your first message (its memory of you, a file
  you named) went hidden without a question. The window lists it apart from what you wrote, once in each conversation.
- **Older chats show your data again after Evokai is closed.** What was hidden is kept on this computer, in an encrypted
  file, never passwords, keys or payment cards. *Remember the hidden data of older chats*, on the *Protection* page, turns
  it off and deletes the file.
- **Your own messages in the chats show what the AI service has**: the placeholder, with a lock, while you write, when you
  open the conversation again, and in a message you cancelled. The value stayed readable there, as if it had been sent.
  Until now a cancelled message also showed the request Evokai had sent in its place, to have the notice repeated.
- **The Code tab of Claude Desktop works with the chats protected**, on Linux too: it trusts Evokai's certificate, and what
  it sends to other sites (packages, MCP servers, plain HTTP) goes on unread instead of being refused.
- **Evokai says when a Claude Code session cannot ask**: one opened before Evokai added its mark hid the data without
  opening the window, and nothing said why.
- **Evokai says when the ChatGPT page has to be loaded again.** A page open since before Evokai read the site gets its
  answers on a connection Evokai does not see: the data was hidden, but the answer showed placeholders and no mark.

## [0.24.0] - 2026-12-31

### Added

- **Evokai can also ask before it hides something.** On the *Protection* page, *When Evokai asks you* has three choices: never,
  when it stops a message (as until now, and the default), or also before a message of yours goes with something hidden. Then
  the window shows what: hide and send, send as it is, or cancel, with a box not to be asked again about that data. It asks
  once per message and only about what you write, in the tools where Evokai can tell you from an agent (Claude Code with
  its mark, Codex, the chats); without an answer the data goes hidden. See
  [When a control stops a message](docs/desktop.md#when-a-control-stops-a-message).
- **Writing in a tool you blocked** opens the same window: let it work again, or leave it blocked. It is not asked again
  while the tool keeps trying, and never on a computer that joined a company.
- **Block the AI services you do not use.** Evokai now knows almost 300 of them, the Chinese ones included, each with what it
  is for, the company behind it and the country it is based in. Block all the others at once, a part of the world, a kind
  (chats, images, companions, coding and so on) or one by one, with exceptions; services added to the list later follow
  the choice. What Evokai reads for a provider in use is never blocked, and neither is what programs are built on unless
  you ask. What a company blocks on its people's computers stays blocked in a pause and with their chats protected. In the
  company proxy (`EVOKAI_PROXY_BLOCK_AIS`, or the Proxy page) and in Evokai Desktop, where it needs no
  certificate and a company can choose for its people's computers. See
  [AI services](docs/gateway-proxy.md#ai-services-block-them-by-group) and [Other AI sites](docs/desktop.md#other-ai-sites).
- **Is the answer supported by its sources?** After an answer made from the knowledge bases, a model compares each sentence
  with what was really read and finds the ones nothing supports; figures, dates and negations are compared without a model.
  `monitor` records it for the console, `show` also marks the sentences in the chat, and says so when an answer could not be
  checked. The answer is never changed or delayed. Off by default (`source_check`). The evals have it too (`sources`). See
  [Quality of the answers](docs/quality.md).
- **Unanswered questions.** The questions the knowledge bases could not answer, grouped by subject: nothing found, found but
  not used, a sentence no source supports, a thumbs down. The console shows how many people asked and when, and lets you mark
  a subject solved or ignored, open the conversations, make a test case, or write the missing document. Personal data is
  masked before anything is kept. Off by default (`unanswered_questions`). See
  [Unanswered questions](docs/quality.md#unanswered-questions).
- **Proposed improvements.** On an agent's Evals page a person can ask Evokai for changes to its instructions, prompt modules,
  preloaded skills and starter questions, drafted from unanswered questions, thumbs down and failed test cases. Each is shown
  as a difference with its reason and cases; the test cases run on it before anything changes, and a person applies it or
  not. It never touches tools, permissions, security or caps, and what people wrote in a conversation cannot be copied into an
  agent. Off by default (`improvements`), and only on request. See
  [Proposed improvements](docs/quality.md#proposed-improvements).
- **Test and production per agent.** Save a change to test and people keep the version they have. Your backend asks for
  `environment: "test"` when it mints a session token or starts a run; a browser cannot. Promote and roll back are one action
  each, in the audit log, and `promote_min_pass_rate` can require the test cases to pass first (no condition by default; a
  run from before this release, or with a case whose checks were all skipped, does not count).
  Conversations, usage and traces say where they come from, and production figures leave test out. Skills, prompt modules, MCP
  servers, knowledge and memories are shared, and tools act for real in test too. Everything stays on production unless told
  otherwise. See [Test and production](docs/environments.md).
- The comparison of an agent's versions has the share of sentences no source supports, when `source_check` is on.
- **The MCP servers on people's computers**, in *AI use*: an owner of a gateway can ask the computers with Evokai Desktop which
  MCP servers their AI tools have (the tool, the name, the program or host; never keys, arguments or paths) and allow, block or
  leave each to review. A blocked server is taken out of the tool's settings and goes back when the block ends or the computer
  leaves. Off until turned on; the person sees exactly what is sent and the notice has its paragraph. See
  [the list](docs/gateway.md#the-mcp-servers-on-peoples-computers) and
  [where a block cannot reach](docs/desktop.md#the-mcp-servers-of-the-ai-tools).
- **Company skills for people's coding tools**: an owner publishes folders with a `SKILL.md`, version by version, for everyone in
  a gateway or for some, and Evokai Desktop installs them for Claude Code, Codex, Gemini CLI, OpenCode and Mistral Vibe. Every
  file is checked before it is published (a secret is refused, an attack on the model must be looked at); the person reads
  the files and what they can run before saying yes, or the company installs them and the person is told. A skill the person wrote
  or changed is never touched, and leaving takes away only what Evokai installed. See
  [the company's skills](docs/gateway.md#the-companys-skills).
- **Rules on models** for a gateway: in order, by what a request holds (personal data, passwords, files nobody can read), who
  sends it, the tool, the model it asks for and its size, send it to another model of the deployment (what is sensitive only to
  your own), stop it or let it go. The whole conversation is read, the data protection profile is checked on the model that gets
  the data, and when that model cannot answer the request is refused, never sent back. Only requests with an API key can go
  elsewhere, never a subscription sign-in. A request can be tried before the rules are saved. None at first. See
  [rules on models](docs/gateway.md#rules-on-models).
- **Rules on models for an application**: which models may receive what a request holds (personal data, passwords, files nobody
  can read) or its size. The agent's chain goes on with the models a rule allows, and with none left the person reads, in their
  language, that it cannot be sent. One check stands in front of everything that gives content to a model: turns, runs,
  subagents, workers, summaries, memory, embeddings, the reranker, text recognition, judges, classifiers and voices. It reads
  all that is sent, and refuses when the rules cannot be read. On *Permissions*, where a text can be tried. None at first. See
  [rules on models](docs/data-protection.md#rules-on-models).
- **Profiles for a role or a department** in a gateway: allowed models, caps, controls, tools, MCP servers and skills given to
  several people at once, by hand or by the groups of the company's sign-in. They stand between the tool's rules and the
  person's; who has two gets both, and the first in the list wins where they disagree. Locks and minimums hold over them.
  *What applies*, on each person's row, shows every value and where it comes from. A rule on models can name a profile. None at
  first. See [profiles](docs/gateway.md#profiles).
- **The company's directory** (SCIM 2.0): Microsoft Entra ID or Okta can say who works in the company and in which groups. When a
  person leaves, their console logins, their gateway keys, their computers with Evokai Desktop and what is running all end at
  once on every instance, and signing in again does not bring them back. The directory gives nobody a role, matches a console
  user by the provider's id or a verified e-mail only, and cannot lock out the last owner. The keys of applications they made
  keep working, so that no service stops: every key now has its author, and *Access* and the audit log say which are still live. Its groups give the profiles of a
  gateway, without waiting for a sign-in. Its own token, shown once and replaceable, opens nothing else. Off until an owner
  connects it on *Access*. Built on the public documentation, not yet tried with a real directory. See
  [the company's directory](docs/directory.md).
- A gateway key that is revoked now also stops the answer being streamed to that person, on every instance.
- **What a person has**: an owner sees which agents, models, tools, rules and limits a person of an application has, and why each
  is so (*Permissions*); a deployment owner sees the same of a console user (*Access*). It is worked out from the settings:
  nobody signs in as the person, and no conversation or memory is shown. Every look is in the audit log, *What applies* on a
  gateway included, and a console user reads who looked at them where the assistant says who viewed their conversations. See
  [what a person has](docs/configuration.md#what-a-person-has).
- **Models in trouble, all the way**: not only a throttled or failing model rests, but the endpoint and key its models share, when
  the provider refuses the key, the quota is over or several of its models fail together; a call refused for the key now goes on
  with the next model of the chain. After the rest one call tries again, on all the instances together, before the others
  return, and each failed try waits longer. A provider's `Retry-After` is honoured up to 10 minutes, slowness counts if you set
  `EVOKAI_MODEL_SLOW_SECONDS`, Health shows what rests and why, and `model_resting`, `model_back` and the metric
  `evokai.model.rests` are there for alerts. See [models in trouble](docs/configuration.md#models-in-trouble).
- **How much personal data Evokai finds**: a public test of the three levels on 170 invented texts, Italian first and English
  too, with its script, its method and its limits. See [the results](docs/pii-benchmark.md).
- **Your words** in Evokai Desktop: names of projects, customers or places that are always hidden, in every tool and at any
  level, and values that never are, such as your company or your own e-mail. The descriptions of the tools a request
  declares are looked at too. They stay in the file that holds this
  computer's keys and are never logged; in a company its rules win. The list of values sent as they are is in the same place.
  See [Your words](docs/desktop.md#your-words).
- **Personal data in pictures**: with `pii.model.pictures` on, Evokai reads the text of the pictures attached to a conversation,
  or carried by a request to a gateway, inside your deployment, and paints over the personal data and the secrets before the
  model receives them. A picture that cannot be read follows *Requests that cannot be read* (`input.unread`), in the
  history of a conversation too, and that control now holds for an application's pictures as well. Text recognition misses text: read the limits first. Off by default; it needs the
  `ocr` extra and two small networks (`scripts/fetch-ocr-model.py`, `scripts/build-image.sh --with-ocr-model`). In Evokai Desktop it
  is a switch, and they are downloaded. See [Text in pictures](docs/security.md#text-in-pictures).
- **A check of Evokai Desktop**: `evokai-desktop --check` (`evokai desktop check` from a source tree) sends invented data through
  each tool's own path to a provider made of code, shows what the provider would read beside what you read back, and says
  which tools are not protected and why. No provider is called. It ends with 1 when something is not protected, and has
  `--json`. See [Check it yourself](docs/desktop.md#check-it-yourself).
- **Amount limits.** A confirmation rule can compare an amount of the call exactly: more than, at least, less than, at most or
  between, with a currency when you name one. Over the limit the call waits for the person, or is refused and the agent is told
  why, so it goes on. A missing amount, or one that can be read in two ways such as `1.500` or `1500,500`, never passes silently. A limit can
  also be on a person's total over a day, a week or a month, which catches an amount split into several calls. A lower level
  still cannot lift what a higher one asks or refuses. Edit the rules in Permissions and in the agent editor. See
  [Amount limits](docs/security.md#amount-limits).
- **A manager's approval in the chat.** A confirmation rule can send a call to somebody else: the person confirms it, a card in
  the chat shows that it waits, and a manager approves or rejects it in the console's Approvals page, in the application's own
  interface, or on Slack and Teams. The manager reads every argument, whatever the label says. Once approved the person runs it, once, with exactly the approved values, and every check is
  made again. Nobody approves their own request: when Evokai cannot tell the two people apart, it refuses. Add the person's
  `email` to the session token, and to the start of a workflow, if managers decide in the console, on Slack or on Teams. See
  [A manager's approval](docs/security.md#a-managers-approval).
- **New and changed tools of MCP servers.** Evokai can keep a fingerprint of every tool and show what changed, before and after:
  the description, the arguments, whether it says it changes data. With `monitor` a change is a security event; with `enforce` a
  new or changed tool is not offered to agents, workflows or people's AI apps until somebody approves it on the server's page.
  Descriptions that read as instructions to the agent are pointed out. Off by default: choose the control `tools.changes`. See
  [New and changed tools](docs/security.md#new-and-changed-tools).
- **Ready-made rules** for customer care, sales and HR, on the Permissions page: protections, confirmations and amount limits in one
  step. A preview shows what would change and which of your tools each rule is about. They only add: nothing the application has is
  removed or loosened. The TypeScript and Python clients have them. See [Ready-made rules](docs/security.md#ready-made-rules).
- **Security alerts.** Choose which security events matter, how many and in how long: Evokai sends a message to a signed webhook,
  Slack or Teams. A burst is one message, followed by a quiet period, and a delivery that fails is tried again. A message has
  counts, controls and times, never a person or what they wrote. The console shows how each delivery went and sends a test. No rule
  by default. See [Security alerts](docs/security.md#security-alerts).
- **A tamper-evident audit log.** Each entry is signed together with the one before it. The console's Audit tab and
  `evokai audit verify` say whether an entry was changed, removed or added outside Evokai, and where. It works with retention, with
  several copies of the service and with the erasure of a person (`evokai audit forget`). Existing entries stay, counted as from
  before the chain. See [The audit log's hash chain](docs/security.md#the-audit-logs-hash-chain).
- **Fifty interface components in answers**: forms, tables to sort, quotes with their totals, calendars, Gantt charts, orders,
  shipments and more, drawn by the chat with your theme, in the light and in the dark, from a phone up. The agent sees one
  line per group and opens the ones it needs; you choose which it may open and which are always open. The service checks the
  data and computes the totals, links follow your link policy, and a picture, film or recording of a site that is not yours
  loads only when the person presses it. What a person fills in is sent as their message, so a change still goes through the
  tools and their confirmation, which a component can never give. In Teams, Slack and e-mail the same content is
  text. Off until you turn it on, agent by agent. See [Interface components](docs/components.md).
- **A form filled by the person and the agent together**: the agent reads the form the person has open and proposes values,
  which appear in it; the person corrects them and submits it. What they are typing, or have changed, stays theirs. Passwords,
  card numbers and one-time codes are left out, by type, by `autocomplete` and by name. In the browser with one attribute, and in AG-UI through its `state`. Off until you turn it on,
  agent by agent. See [A form filled together](docs/client-tools.md#a-form-filled-together).
- **Suggestions after an answer**: up to three short questions to go on with, in the person's language, under the last answer.
  The answer never waits for them, they count in the caps, and one that needs a tool the agent does not have is not shown. Off
  until you turn it on, agent by agent (`follow_ups`). See [Suggestions after an answer](docs/client-tools.md#suggestions-after-an-answer).
- **A developer panel in the chat**, for who integrates it: events, client tools with their results, what each message sent,
  errors and times. It shows only when the page asks for it (`<evokai-chat developer>`) and the session token allows it
  (`developer: true`), holds nothing the browser does not already receive, and is downloaded only then. See the
  [chat's README](clients/ui/README.md#the-developer-panel).
- **Pages shared with a link**: one agent on a page hosted by Evokai, with your logo and colours, for whoever has the link.
  It can expire, be closed at once and ask people to sign in with single sign-on. Visitors are anonymous, never see each
  other's conversations, are held to limits per visitor, per address and per day, and use no tool that acts as a person. Off until you
  grant it to the application and make a page. See [Pages shared with a link](docs/shared-pages.md).
- `<evokai-chat layout="page">`: the chat fills the element's own box, for a page that is only the chat.
- The chat works on a page whose `Content-Security-Policy` forbids inline styles.

### Changed

- The page now says when the window opens and when it does not, and the window speaks the language chosen in Evokai's pages.
- **The Evokai mark is one line.** It opens the answer with what was hidden, reported or sent, instead of a list. In Claude Code the
  message is coloured in its place, the line beneath says what the AI read, the values in the answer are underlined, and a
  message that was stopped says so. Claude and ChatGPT show 🔒 before each value in your message when you open the conversation
  again. On your own computer it is written in the language chosen in the console, not in the system's.
- **The AI knows who put the placeholders there.** With values hidden, a coding tool's request says that Evokai replaced them, so
  the model does not take a placeholder for something the person wrote. See
  [Masking instead of refusing](docs/gateway.md#masking-instead-of-refusing).
- In Evokai Desktop *Never hide* moved from *What to hide* to *Your words*, and now also holds e-mails and phone numbers, at every
  level. The words you had move there by themselves. For who calls the local service: `PUT /v1/desktop/hide` has no `keep` any
  more, `PUT /v1/desktop/words` takes both lists.
- The `light` and `strong` levels find more: a date of birth after the place (`nato a Lecce il ...`), the expiry of a card, the
  postcode and town after a street, and people's names under `nome`, `name`, `dipendente` or `employee` when the rest of the
  row is about somebody (a product's name stays). Order and batch numbers are no longer taken for documents. On texts kept
  aside while the rules changed, `strong` went from 71 to 86 of 92 values in Italian and from 37 to 42 of 44 in English, with
  fewer false alarms.

### Fixed

- **An agent with the capability `warn_on_cache_busts` or `artifact_scanner` on answered every message with an error**, in 0.23.0
  and since pydantic-ai-harness 1.1. The first works again; the second is a part for a memory, not a capability of an agent, so
  it is left out of the run and no longer offered.
- A number written like an IBAN whose check is wrong is always hidden from the `light` level on, as a bank account: until now only
  when the word «IBAN» was near it, or when the local model noticed.
- Evokai Desktop did not start again after the system's language changed.
- A message edited in Claude or ChatGPT keeps what you added on the mark's line, and loses the mark wherever it is.
- The mark in the answer of a subagent no longer reaches the model.
- **ChatGPT's answers show the Evokai mark, and the hidden values, in every way the site is known to send them**: over its
  WebSocket, in an answer taken up again, in a message replaced or cut and rewritten, and on the page of visitors without an
  account. A mark that could not be shown is kept for the next answer, and the log names the shape that was not understood,
  never its text. Built from the site's public code and a recording without an account, not with a real account. See
  [Chats and editors](docs/desktop.md#chats-and-editors).
- **Evokai Desktop says when Claude Desktop does not come through it**: an administrator's proxy setting
  (`egressProxyPacUrl`, `egressProxyUrl`) makes the app ignore the computer's proxy, and *Protection* called it protected
  all the same. It now says what to do, on Linux, macOS and Windows, and does not count the app.
- A site blocked on the Proxy page now stays blocked when it belongs to a provider Evokai knows but no gateway enables
  (`gemini.google.com`, `grok.com`): 0.23.0 dropped such a block without saying so, and the site was reachable. Blocks
  saved before 0.23.0 hold again after the update, unless the list was saved again meanwhile.
- **Evals and red team runs tested the version in use, not the one they named.** A comparison ran both sides on the version
  people get, and the red team gate scored that one instead of the version waiting to be published. Each now answers with its
  own instructions, skills and model. Run again the comparisons you rely on, and the red team of versions the gate let
  through.
- **Personal data: far fewer ordinary words taken for data.** The local model of the `strong` level must be at least 70% sure;
  version numbers are no longer names or sensitive facts, nor two capitals names; the end of a date or a time and the number
  of a run or a process are no longer phones, at every level; a birth date needs a digit; the address of a
  site is not a home, the path of a file is not a sensitive fact, and `127.0.0.1` is no device; an ordinary word after `password:` is not looked for in the
  rest of a coding conversation. On 170 invented texts the false alarms of `strong` go from 31 to 4, and with the new rules it
  finds 263 values of 276 instead of 219.
- On a gateway, the words after an IBAN could be hidden with it.
- `input.unread` did not see some content nobody can read: a picture, a sound or a file in Chat Completions, the screenshots of
  OpenAI's computer use, a picture in a function's result for Gemini, a document by address. With `enforce` such a
  request is now stopped, and on `monitor` it is recorded. Two pictures of a Gemini request no longer share one answer
  of the person's.
- A password that is also among the values never to hide (`pii.model.keep`) is hidden.
- A long text with an unfinished string full of escapes could keep the `light` level busy for a minute.
- `pip install 'evokai[pii]'` and `'evokai[prompt-guard]'` installed `tokenizers` 1.x, on which the local models did not load:
  the strong level then protected with the rules only. Both now work on `tokenizers` 0.22 and later, 1.x included, and read
  the same tokens on each. Docker and Evokai Desktop were not affected.
- A message sent the moment the last answer ended could leave the chat on «Thinking» for ever: its events took numbers
  already used, and the browser dropped them as already seen. A turn now keeps the conversation's channel until it ends, however long it is
  silent.

### Not yet tried for real

The automatic tests cover these with stand-ins, so try them before you rely on them: the company's directory with a real Entra ID or
Okta, security alerts and approvals on a real Slack or Teams, text recognition on real photos (its figures come from invented
pages), the Evokai mark in ChatGPT with a signed-in account, single sign-on on a shared page, and interface components, the
check of the sources and the proposed improvements with your own model.

## [0.23.0] - 2026-12-30

### Added

- Evokai now sits in the middle of every main AI app: Microsoft 365 Copilot, Gemini, Le Chat, Grok, Cursor, Windsurf, Amp and
  Kiro, beside Claude, ChatGPT and GitHub Copilot, which Evokai Desktop now protects on Linux too. These apps publish no
  format: Evokai opens the parts of what they send, finds the texts, hides the data and puts it back in the answers. Tried
  with their known transports, not with real accounts. On a server, turn their providers on in the gateway and make a new CA:
  the one you have does not cover the new sites, which go direct until then. See
  [Chats and editors](docs/desktop.md#chats-and-editors) and [the proxy](docs/gateway-proxy.md#adapters-and-refusals).
- *Unread requests* (`input.unread`), one more control for people's AI tools: pictures, files and requests in a shape Evokai
  cannot read are let through (`off`), recorded (`monitor`, the default) or not sent (`enforce`), for every tool, for one, or
  for one person.
- **The Evokai mark** says what was touched, short but complete: 🪄 **Evokai**, then 🔒 what was hidden and the name the model
  read instead, 👀 what was only reported, ⚠️ what the person chose to send, ✋ what was stopped. In Claude Code the data is
  coloured in the message you wrote and in the answer; in the other tools and in the chats a short list opens the answer, and
  Claude and ChatGPT show it beneath your message when you open the conversation again. It is on or off. See
  [What is hidden](docs/desktop.md#what-is-hidden).
- **A window asks what to do with a message a control would stop**: hide the data and send, send it as it is, or cancel. It can
  remember the choice for that data. On your own computer you decide whether to be asked; in a company the gateway's owner
  chooses for which controls (`people_decide`), none at first, and each time is recorded, never the data. Without Evokai
  Desktop the refusal has a link to a page where the person signs in and decides. See
  [When a control stops a message](docs/desktop.md#when-a-control-stops-a-message) and
  [on a gateway](docs/gateway.md#a-person-can-send-a-stopped-message).

### Changed

- **OpenAI's voice goes over its realtime API**, because OpenAI ends the speech API on 6 January 2027: until you update, an
  application that speaks with the `openai` engine goes silent that day. Saved voices keep working; `nova`, `onyx` and `fable`
  become `marin`, `cedar` and `ballad`. It costs more. Transcription starts from `gpt-transcribe`: if you set
  `EVOKAI_OPENAI_STT_MODEL` to an older model, change it before 26 February 2027. See
  [OpenAI's speech](docs/voice.md#openais-speech).
- **The proxy no longer refuses by itself a request whose format it does not know.** It looks for its texts and checks them,
  and what it cannot read at all follows `input.unread`, which records and lets through. To refuse as before, set
  `input.unread` to `enforce` in the system policy or on the gateway.
- Pictures and files in a gateway's requests are recorded as `input.unread` instead of `gateway.content`.
- After the update Evokai Desktop makes a new certificate when the chats are protected, and the system may ask you to accept
  it.
- Evokai Desktop asks before it installs a new version: a notice with *Update now* and *Not now*, and a box to tick to have
  them installed by themselves from then on. Until now that was the default, without asking: after this update every computer
  asks, once, also where *Install by themselves* had been chosen by hand.
- `gateway.notice` is `on` or `off`: `full` and `mark` are read as `on`, and the text of the old line (`proxy_messages`, key
  `masked`) is no longer used. A stopped action and a refused request open with `🪄 Evokai · ✋`.
- A gateway's *Program version* starts from *The person decides* instead of *Newest*. A gateway whose choice was saved keeps it.
  Computers with 0.22 or older still update by themselves until they have the new version.
- **pydantic-ai-harness 1.1** (from 0.80), with pydantic-ai 2.85. Agents keep their capabilities' settings: the names that
  changed are read as the new ones, with nothing to do. See
  [Settings saved with older names](docs/capabilities.md#settings-saved-with-older-names). In Code Mode a program now awaits
  each tool (`r = await orders_month(...)`): the model is told, but correct the examples you wrote in a prompt. `repo_context`
  now also reads the instruction files up to the repository's root, unless `walk_up` says otherwise. `docker_sandbox`, which
  could never be enabled, left the catalog: `docker_container` is the same.
- A compaction strategy without a threshold (`max_tokens`, `max_fraction`, `max_messages`) runs past 0.85 of the model's
  context window instead of failing the turn, and the summaries of `summarizing_compaction` count as usage, under the caps.
- The dependencies are up to date: fastapi 0.170, uvicorn 0.58, pipecat 1.19, pypdf 7.4, mitmproxy 12.3.2 and others, the
  console's fonts and the desktop's zstd.
- Evokai Desktop is called by its whole name in the window's title, beside the clock and in its notices.
- The console's theme is a sun or a moon at the foot of the menu, one click away. *Preferences* is now *Look and language* and
  opens from there too, no longer from the account's menu, which keeps the account and the way out. In Evokai Desktop
  *Settings* is now *Status and modules*, what it holds. The addresses are the same, and *Go to* still finds the old names.

### Fixed

- A computer that joined a company's gateway and sent its news twice at the same moment got an error the second time. It now
  gets its answer, and each record is kept once.
- Evokai Desktop on Linux: the window stayed empty until the program was quit, also when it was opened again, once the
  process that draws its page had ended. The page now comes back by itself. If it keeps ending, the window says so, with
  *Try again* and *Open in the browser*.

## [0.22.0] - 2026-12-30

### Added

- Evokai Desktop and gateways: the agents' controls for the coding tools. Instructions hidden in what a tool reads, forbidden
  commands and files, the addresses it may reach, the same action repeated, passwords and links in the answers, each
  `off`, `monitor` or `enforce`. They are off until you choose them. A stopped action never reaches the tool, and the
  person reads why. See [What a tool reads, does and answers](docs/gateway.md#what-a-tool-reads-does-and-answers).
- More AI tools. Evokai Desktop now also connects OpenCode, Gemini CLI and Mistral Vibe by itself, and gives the address
  and the key to copy for any other tool that lets you change its provider's address (Zed, Cline, Goose, Aider and
  others). Gateways serve the Gemini API, Mistral and OpenAI's chat completions beside the Claude and Codex doors, with
  the same masking, controls and counts; the `google` and `mistral` providers are off on a server until you turn them on.
  They work with an API key: what each tool sends elsewhere is in [The tools](docs/desktop.md#the-tools).
- Standing instructions added to every conversation of a coding tool.
- An optional supervisor, off by default: a model reads the actions the controls let through and can only stop them. On a
  computer it is a local model (Ollama, LM Studio) or a provider with your own API key; on a server, one of its models.
  It reads with the data hidden. See [The supervisor](docs/gateway.md#the-supervisor).
- The controls, the instructions and the supervisor, with the limits and the forbidden topics, hold for every tool or for
  one tool; on a gateway also for one person.
- Evokai Desktop in a company: a change of the rules on the server reaches the computers at once instead of within five
  minutes, and the People page says how many already have it. A person joins by signing in with their work account, with
  no code to copy, and a company can install the program with its server already set. See
  [In a company](docs/desktop.md#in-a-company). A migration adds one table and one column: run `evokai migrate`.
- Evokai Desktop says when the company does not allow a tool, or has not enabled its AI provider.

### Changed

- Evokai Desktop: an answer whose request had hidden data starts with a small `◈ Evokai`, once for each message, instead of
  a long line at every step. *Protection, Mark in the answers* brings the line back or takes the mark away. On a server
  nothing changes; `gateway.notice` in a gateway's policy chooses (`off`, `mark`, `full`).
- Evokai Desktop: the Mac's installer joins a release when it is ready, and nobody else waits for it. Until then a Mac says
  it is up to date, and the terminal command says that the file is not ready yet.

### Fixed

- A text made of tens of thousands of blank lines, dashes or equals signs could keep the guard busy for many seconds, and the
  service with it. The patterns that read such texts now take a time that grows with the length only.
- GitHub Copilot's requests over a WebSocket are refused by the proxy instead of passing unread: the editor asks over
  HTTP, which is read.
- A gateway with a data protection profile judged GitHub Copilot as a service of Amazon in Europe. Its place is not
  known to Evokai, so such a profile now refuses it.
- Evokai Desktop on Linux, installed from the terminal: the applications menu showed a generic icon instead of Evokai's when
  another program had left an index of the icons. What to do: run the install command again.
- Personal data: fewer false alarms in programs and technical texts. A library after «via», «signed URLs», a word after
  «Swift», a bare number called `address`, the ids of tasks and commits, and `noreply@` addresses stay as written.
- Personal data and secrets: source code is no longer taken for a password. In `connect(password=None)`, `password: str` or
  `password = settings.password` the literal, the type or the expression stays as written, there and in the rest of the
  conversation; real passwords are hidden as before, short and ordinary words included. The names Evokai and Evokai Desktop
  are never hidden as personal data.

## [0.21.0] - 2026-12-29

### Added

- [Evokai Desktop](docs/desktop.md): Evokai for one person on one computer (Linux, Windows, macOS), with a window, an icon
  beside the clock and automatic updates. It connects Claude Code and Codex by itself, hides personal data and passwords
  before a request leaves the computer and puts them back in the answers; on request it does the same for the Claude and
  ChatGPT apps and sites, and stops them for GitHub Copilot. Quit it and the tools are as they were.
- A computer with Evokai Desktop can join a gateway with a code: the gateway's rules hold there, the requests go straight
  to the provider, and the server receives counts, never a text. The gateway decides the pause, the chats and the
  program's version.
- Rules by tool and by person on a gateway, over its policy: the level of the personal data, the passwords, the tools
  allowed, a person's own token caps.
- Console, Gateways: **AI use**, every tool, person, gateway and agent on one page (`GET /v1/admin/ai-use`).
- Company data in people's own AI apps: a gateway shares tools and knowledge bases, chosen one by one, with Claude, ChatGPT,
  Claude Code, Codex and any MCP client, at `{base}/mcp/data`. People connect with their gateway key or by signing in through
  the browser (OAuth 2.1, with the company's single sign-on when the console has it). A tool that changes data waits until the
  person, or a manager, confirms it in Evokai; the gateway's rules hold for the answers; there are limits for each person and
  a record without contents. Console: a **Data** tab on a gateway, and a **Data** page in Evokai Desktop. Nothing is shared
  until an owner chooses it; `EVOKAI_DATA_DOOR=false` turns it off. See [Company data](docs/data-door.md). What to do: run the
  migrations; for Claude and ChatGPT forward the `/.well-known/` addresses listed there.
- New versions: the service reads the list of published releases every few hours, and Administration, Health tells the
  deployment's owners when a newer one exists, with its notes, its page and the choice to skip it. The request says
  nothing about the install. `EVOKAI_UPDATE_CHECK=false`, or the switch on that page, turns it off.
- Updates from the console, optional, for an install on one server with Docker Compose: `docker-compose.updates.yml` adds
  an updater in its own container (`evokai updater`), the only one with the Docker socket. It verifies the image's
  signature, copies the database, replaces the service and puts the old version and its data back when the new one does
  not answer. See [New versions](docs/deployment.md#new-versions).
- `GET` and `PUT /v1/console/updates`, `POST /v1/console/updates/install` (deployment owners); the settings
  `EVOKAI_UPDATE_CHECK`, `EVOKAI_UPDATE_RELEASES_URL`, `EVOKAI_UPDATES_DIR` and those of the updater, `EVOKAI_UPDATER_*`.
- A workflow can start from a new message in a mailbox (`kind: mail` trigger), over IMAP or in Microsoft 365: one run per
  message, never for mail that was there before, nothing lost or repeated over a restart. A mailbox that is down is
  retried and shown on the workflow's page and on Health. What to do: run the migrations.
- Connector `microsoft_mail`: a Microsoft 365 mailbox read as the application, with no person signed in.
- `imap` and `microsoft_mail` can sort the mail with `writes: true`: file a message in a folder, flag it or give it a category,
  forward it, save a draft reply. Folders and addresses only from the configuration (`move_to`, `forward_to`); a repeated
  step does not forward twice; no tool sends a reply.
- Workflow options: `vars` hold fixed values that templates read as `vars.<name>`, `vars_schema` describes them, and the
  console shows them as a form, tables included. An agent step's `enum` may read them, and the filters `pluck` and `where`
  read a table.
- `enabled: false` turns a workflow off: nothing starts it but a person, from the console.
- Console: triggers are added, changed and removed without writing the definition.
- Console: a new workflow starts empty or from an example (a mailbox that sorts itself, a weekly summary of a table,
  customer feedback). `GET /v1/admin/workflow-examples` lists them, `POST /v1/admin/workflow-examples/{id}` creates one with its
  agents, turned off.
- `POST .../approvals/{id}/preview` says what approving with some corrections would do; the console shows it while a person
  corrects.

### Changed

- The question, summary and details of an approval with `edit` can read the values being approved, and follow the
  corrections. A summary line that renders empty is left out.
- Renaming an MCP server also changes the workflow triggers that name it.

### Fixed

- A JSON Schema written by an MCP server or an application no longer makes Evokai fetch an address (`$ref` to another document
  is refused) and one of an MCP server no longer holds the process: its patterns run in linear time (RE2; one RE2 cannot run is
  skipped) and the whole check has a time limit. References inside the schema work as before. What to do: an agent, workflow or
  evaluation whose own schema has a `$ref` to another document must include that part under `$defs`.
- An MCP server that lists one tool without a name no longer loses all its tools.
- Console: the dialog of **Run now** had no background.

### Security

- pydantic-ai 2.80 and its harness 0.80 close four advisories: a page opened by an agent's browser could reach the
  private network, and data a tool or a client sent could make the server or the model's provider read a file it should
  not (GHSA-7rc6-jpf2-2wcw, GHSA-h696-j8vf-685g, GHSA-985j-fggj-xw7r, GHSA-hhg5-78fg-8wp7).
- pypdf 7 in the capability worker (GHSA-vxwm-8m4v-3m2w); wcmatch is no longer installed (GHSA-5fhc-4v76-7q52).

## [0.20.0] - 2026-12-29

### Added

- Settings that inherit: the system and an application can set the model and its settings, client tools, attachments,
  code, voice, memory, capabilities and more for the agents below them, and the system can set time zone, retention,
  memory, red team, caps and the defaults of the permissions for the applications. An agent follows them when its
  definition says so (`inherit`: setting ids, or `"*"`), and a level can lock a setting. Nothing changes for what exists:
  a definition without `inherit` keeps its version and its values. New: `GET` and `PUT /v1/admin/settings`, `/preview`
  and `/follow`, the same under `/v1/console/system-settings`, `settings` in the versioned policies and in the config
  file (`application`, `system`), four tools for the assistant and the admin MCP server. A lock holds
  every place that decides the same thing: under a locked model or voice, a session token that asks for another one is
  refused (403 `model_locked`, `voice_locked`). See `docs/inheritance.md`. What to do: run the migrations.
- `inherit` takes exceptions: `["*", "!model"]` follows the application in everything but the model, the settings a later
  release adds included.
- A guide, [Set something once](docs/settings.md), and a guided tour of the console, **Settings**; the **Security** tour
  has two new steps, on personal data and on an agent's own security.
- Locked controls: `locked` in an application's security policy, or in the system policy, lists the controls that agents
  may only make stricter, with the settings those controls read. Without it nothing changes: an agent's own policy wins,
  also when it is looser.
- `GET /v1/admin/security` says where each mode comes from (`sources`), which controls are locked, what an agent
  inherits and what of its own policy has no effect (`ignored`).
- Console: an agent's page has a Security section. Every control shows the mode that applies, where it comes from (the
  default, the system minimum, the application, the agent), the agent's own choice and the way back to inheriting. It
  says when the agent is less strict than its application, and is saved with the agent's version.
- Console: on an application's Security page each control, or all of them, can be locked so that agents only make it
  stricter.
- `details` in the `confirm` event, in the open confirmation of a session, in `evokai.confirm` of the OpenAI-compatible
  API and in the AG-UI interrupt: for each item, the fields its label shortens, in full. It is there only when something
  is shortened; clients that do not read it go on as before.
- Personal data: `security.pii.model` hides more than identifiers from the model provider. `level: light` adds names,
  addresses, birth dates, documents and codes by rules and by the fields you declare (`fields: {customer: person_name}`);
  `level: strong` adds a local model on free text (`EVOKAI_PII_MODEL`, `scripts/fetch-pii-model.py`,
  `scripts/build-image.sh --with-pii-model`), so nothing leaves the deployment. Off by default: without a level nothing
  changes. In the console: Security, "Personal data towards the model".

### Changed

- Console: one row for every setting that goes down from the system to applications and agents, the same at each level:
  the value that applies, where it comes from, the way back to inheriting and the lock with what it means.
  **System settings** replaces the JSON boxes of the System policy page; an application has a **For the agents** page; an
  agent's page has **Own choices**, with what changes from its application and the way to follow it again. A new agent
  starts by following its application in everything. Capabilities, security, model and data protection settings are
  forms, with the JSON under Advanced.
- Console: before a change of the system or of an application is saved, a preview lists the applications and the agents
  that change, before and after.
- Console: who may not change a page sees its forms disabled instead of being refused on saving.
- `GET /v1/admin/security` and `GET /v1/console/system-policy` give `above`: the security settings that would apply
  without the level's own policy, and who gives each.
- Console: the Agents panel of an application's Security page lists what really differs for each agent and links to the
  agent's Security section, instead of a JSON box.
- Console: the capabilities that add a check (`input_guardrail`, `tool_guardrail`, `prompt_injection_defender`,
  `detect_loops`, `tool_budgets`) are in the agent's Security section, with names that say what they do.
- Console: capabilities that do nothing (`output_guardrail`, `stream_guardrail`, `deny_unanswered`, `model_router`) are no
  longer offered. Agents that list one stay valid and show it with a note. `GET /v1/admin/grants` marks them `inert`.

### Fixed

- **Personal data and secrets could pass in JSON, in every version so far.** In a JSON text (most tool results), a
  value written right after an escaped line end, tab or `\uXXXX` character was read together with the letter of the
  escape. An IBAN, a codice fiscale, a partita IVA, a card, a phone number, an identifier declared by the application
  or an API key there was not recognised (a phone number sometimes in part): it reached the model's provider, the
  stored history, the logs, the traces, the confirmation card and the answer as it was, whatever the policy said. An
  e-mail address was hidden with one letter too many, which left JSON that could not be read. These values are now found
  wherever they are written, also in JSON inside JSON, and what is left is valid JSON. The gateway had the same defect
  and is fixed too. Outside escapes nothing changes: the same values are found, with the same placeholders. Data already
  stored is not masked again.
- A streamed answer could show a key that came after a sign in the same word (`{"key":"AKIA...`) when it arrived in
  small pieces and `output.secrets` was the only control rewriting the answer.
- A value put back in JSON inside JSON is escaped as many times as its depth asks, so a tool receives JSON it can read.
- The description of `tool_guardrail` said that it also checks tool results. It checks the arguments and the addresses
  of a call before it runs.
- Console: the last sections of an agent's page (Voice, Versions) could be out of sight with nothing to show that they
  were there. The tabs now go on a second line, and on a narrow page they are a menu.
- Console: a guided tour could point at the wrong place when the page redrew itself.
- Console: the cards of the Applications page went out of a 320 px wide screen.
- A security policy in the config file with an invalid field is refused with the name of the field.
- A long tool argument reduced the confirmation card to "Run <tool>" and hid what would change (#243). The label now
  stays and only its long values are shortened, saying how many characters are left out; the chat, the Playground,
  Approvals, Teams and Slack show the full text, and voice says there is more on the card. When no label can be used (a
  missing field, no label at all) the card lists the call's arguments, an emptied field (null included) as `empty`.
  Workflow approvals no longer cut their lines at 500 characters, and an argument that reads a step still to run says so.
- A confirmation card never shows a credential: besides keys with a known shape, the value of a field named as one
  (`password`, `apiKey`, `otp`...) reads `[SECRET]`, at any depth. With `pii.browser` on enforce, a card that lists the
  arguments masks identifiers and says so; the voice says neither.
- Confirmation cards on Slack and Teams show values as plain text (a value could pass for a link or a mention), number
  the calls when there are several, and stay within Slack's limit of blocks.
- Two different values can no longer share a placeholder when a conversation holds thousands of them.
- A placeholder at the start of a streamed answer could be shown to the person in place of its value.
- A placeholder the model uses as the name of a tool's argument gets its value back too.
- Console: on the Agents page, an agent with many skills pushed the values of its card out of it. The card keeps its
  width and shows the first three skills (and MCP servers) with how many more there are.

## [0.19.0] - 2026-12-28

### Added

- Several instances now work as one when they share a Redis or Valkey (`EVOKAI_REDIS_URL`): a stop, a client tool's
  result, the next question, the end of a session and an erasure reach the instance that runs the turn, whichever one
  the request lands on. What to do: sticky sessions are no longer needed with Redis; without it, keep them.
- Answers that survive: a written answer goes on when the page reloads or the connection breaks, and the chat picks it
  up where it was, from any instance. It stops when nobody reads it for `EVOKAI_RESUMABLE_SECONDS` (120 by default, 0
  turns this off) or when the person presses stop. New: `resumable` in `POST /v1/session/chat` and `/regenerate`,
  `GET /v1/session/events` with `Accept: text/event-stream`, the `resumable` option of `EvokaiSession` (on by default).
  Clients that do not ask for it keep the old behaviour: closing the stream stops the turn.
- A change made in the console (an agent's version, MCP servers, gateways, keys, the system policy, modules, sign-in and
  proxy settings) holds on every instance at once with a shared Redis, instead of within seconds.
- A model that refuses calls for lack of capacity rests for some seconds: agents with other models in their chain start
  from the first one that is not resting, on every instance.

### Changed

- Spending caps count the calls that are still running, on every instance: people writing at the same moment no longer
  go over a cap together. Near a cap, a question may be refused while other answers are being written.
- With a shared Redis, its user also needs the publish/subscribe channels under `EVOKAI_REDIS_PREFIX`, and every
  instance the same `EVOKAI_ENCRYPTION_KEYS`.

### Fixed

- A conversation that moved from one instance to another and back failed with a 500 when the answers were asked as JSON,
  or after its events had been read again.
- Instances started together for the first time could stop with an error: they created the keys file, or the database's
  schema, at the same moment. Now the first one does it and the others go on from there.
- With a Redis that stopped answering, a request could wait for several attempts, and a name server that hangs on its
  host held the calls to the models too. An operation now waits one second at most, one request in five seconds tries
  Redis again, and its name is looked up apart from everything else.
- A chat whose connection broke for good stayed busy for ever: it now ends the answer and can be used again.

## [0.18.2] - 2026-12-28

### Fixed

- Console: with the assistant beside the page, the page's scrollbar showed on the far side of the chat, next to the
  chat's own. The page now scrolls in its own column while the panel is there, and keeps its place when the panel opens,
  closes or changes shape.
- Console: with the assistant beside the page, the caps table of Limits, the rows of Usage and the top bar of the
  Playground were cut off under the chat. They now follow the room the page has, not the window's width.
- Console: with the text at 112% or 125% every page was taller than the window, so it scrolled with nothing below.

## [0.18.1] - 2026-12-28

### Fixed

- Guard: with `untrusted.injection` enforced, an instruction hidden in one record of a tool's JSON result removed the
  whole result, since it is one line: a single hostile e-mail hid every other one from the agent. Now only the texts
  that read as instructions are replaced, and the rest of the result stays. What to do: nothing.
- Guard: `untrusted.injection` did not see an instruction at the start of a line inside a JSON result (the line break is
  written `\n` there, and the word after it was read with an `n` in front). What to do: nothing; in monitor mode more
  events may show up.

## [0.18.0] - 2026-12-28

### Added

- Attachments: Excel workbooks (`xlsx`, also `.xlsm`, macros never read). The model reads each sheet's name, size and
  rows, with dates, percentages and the values of the formulas as a person sees them; a long sheet is cut at a whole row
  and says so. What to do: an agent without a list of `types` takes them at once; add `xlsx` to a list.
- Code execution: `fromAttachment` puts a file the person attached under `input/`, byte for byte, so totals over a long
  table are computed on every row (sandboxes that take binary files: Azure sessions). See
  [docs/code.md](docs/code.md#attached-files-fromattachment).
- Page tools: `show_on_page` marks a whole section, card or table with one mark (`section: true`), or everything from
  one text to another (`to`). What to do: declare the two arguments in the agent's client tool
  ([docs/client-tools.md](docs/client-tools.md)); the console's assistant has them.
- Every kind of mark is checked on laid out pages in the engines of Chrome and Safari (`clients/ui/e2e/highlight.mjs`).

### Fixed

- Page tools: the mark of a short text no longer takes in the card beside it.

## [0.17.0] - 2026-12-28

### Added

- Chat component: the value under the pointer, the finger or the arrow keys on a line, area or column chart; the passage
  of a source over its number in the answer, on hover and keyboard focus. A step that failed and then worked says that it
  was tried again (`data-status="retried"`).
- Every chart, diagram, table and card of the chat is checked at 39 widths and three text sizes, in the engines of
  Chrome and Safari: no text over another, cut or outside (`clients/ui/e2e/drawings.mjs`).

### Changed

- Chat component, charts: each text is measured and placed where it fits, or left out, so a chart reads at every width.
  The latest value is in large type over the plot with its change since the first; columns with long names are drawn as
  rows; figures are grouped from the thousands on in every language (1.440). What to do: nothing.
- Chat component, steps: with `steps="compact"` they are a thread with an icon and a time each, open while the agent
  works and then one line («3 steps in 8 s»). Client tools are part of it. The three dots of an answer that has not
  started are now «Thinking» with the seconds. What to do: check your own styles for the parts `thinking` and `tool`.
- Chat component, sources: closed under the answer, one line with their numbers. Questions and confirmations are
  redrawn; an answered question keeps only what was chosen. What to do: nothing.
- Chat component, menu: «Shrink to a window» (was «Float over the page») and «Shrink to the icon», which takes the place
  of the header's minimize button; voice mode keeps its own. What to do: if you style or press the part
  `minimize-button` outside voice mode, use `small-menu-item`.
- Chat component, size: the build checks the whole chat, components and client, against 150 KB with gzip (113 KB today,
  4.4 KB more than 0.16.0).

### Fixed

- Chat component: the assistant's name no longer shows as a browser tooltip over the whole panel.

## [0.16.0] - 2026-12-27

### Added

- Chat component, small mode: the panel closed and the agent beside its orb, with a bubble that shows the answer being
  written and takes its confirmations and questions, and one line to ask again. The page stays in view while the agent
  works on it. It opens from the closed launcher, from the panel's minimize button or with `minimize()`; events
  `evokai-small`. An answer that ends while the panel is closed leaves a dot on the launcher.
- Chat component, shapes of the panel: `layout` is `float` (as before), `side` (as tall as the window; the page makes
  room with `--evokai-chat-space`) or `wide`. The person changes it from the menu and this browser remembers it;
  `layout-switch="off"` keeps yours.
- Chat component, the page under the chat: `highlight(target, label)` marks a place on the page; with `page-tools` the
  component answers two client tools, `read_page` and `show_on_page`, that an agent declares
  ([the page tools](docs/client-tools.md#the-page-tools)); with `ask-selection` a text selected on the page goes in the
  question as a quote. All three are off until you turn them on. An answer can be copied.
- Chat component: `greeting`, and `--evokai-launcher-bottom` and `--evokai-launcher-side` to move the launcher.
- Console: a replay of each turn. A conversation shows the timeline of its model calls, tools and guard checks, which
  plays the answer as it was written, and what each step received and returned.
- Console: an agent is tried beside its definition while it is edited, with its test cases at the foot of the page; an
  answer can be saved as a test case. Workflows are drawn as a graph.
- Console assistant: it works beside the page, reads the page the person is on, marks the place it speaks about, and
  takes a question about a selected text.

### Changed

- Console: a new interface, in the light and dark theme, on a computer and on a phone. An application has seven areas
  (Today, Conversations, Agents, Workflows, Resources, Usage, Settings) in place of one long list of pages, with a
  list, the item and its details side by side. Today holds what waits for a decision and what needs fixing. The
  server's own pages are under Administration, the gateways and the proxy under Gateways. Every address works as
  before, and so do the roles and what each may do. What to do: nothing.
- Chat component: the closed launcher raises two actions, talk and small mode, on hover and keyboard focus, and the
  panel has the shapes in its menu. What to do: nothing; `layout-switch="off"` takes the shapes away. The component
  weighs 6.5 KB more (58.4 KB with gzip).

## [0.15.0] - 2026-12-24

### Added

- Privacy: the subject export now also carries reviewers' notes and labels (without the reviewer's name), pending
  confirmations (the calls waiting and the results already known), channel threads and each workflow step's input and
  output, the categories the erase already deleted. A test keeps export and erase paired. `docs/privacy.md` now says
  that masking with `pii.history` and `memory.write` applies only in `enforce` (the default `monitor` records what it
  finds), and what to do with an OpenTelemetry exporter when a person is erased.
- Gateways: export and erase of one person's data, `POST /v1/admin/gateways/{id}/privacy/export` and `.../erase`
  (operators; `{key_id}` or `{email}` in the body), audited as `privacy.export` and `privacy.erase` with a keyed hash.
  The export carries the person's keys, request rows, the gateway's security events that name them and the proxy's
  identity bindings of their e-mail; the erase revokes their keys and blanks their label and e-mail, puts a random
  `erased:` pseudonym on their request rows, takes them out of the events and deletes their bindings. A test keeps
  the two paired.
- Compliance: every GDPR pack of a deployment with gateways, or where the proxy runs or ran, ends with a part on them:
  a record of processing entry (employees, categories, the providers as recipients), retention per gateway and of the
  proxy's identity bindings, a DPIA screening with systematic monitoring, employees and innovative technology met, how
  a gateway person's requests are answered, and whether the proxy's legal checklist is recorded.

### Changed

- Gateway proxy: `evokai proxy` starts only once a deployment owner has recorded that the organisation completed the
  legal checklist (art. 4 of the Statuto dei lavoratori agreement or authorisation, art. 13 notice, DPIA, retention,
  access, CA key) on the console's Proxy page or with `PUT /v1/admin/proxy/legal`, audited with who and when. A proxy
  that already ran on the deployment is not stopped: at its next start it records the deployment as grandfathered and
  keeps running, with a warning in its log, on the Proxy page and in the GDPR packs until the checklist is recorded.
  What to do: if your proxy already runs, nothing breaks; once the agreement, the notice and the DPIA are in place,
  record the checklist on the Proxy page. A new proxy needs the record before its first start.
- Privacy by default: an application created from the console or the operator API starts with conversations, traces
  and bug reports kept 180 days, memory that asks first (`memory_mode: ask`) and lasts 365 days, and `pii.history` and
  `memory.write` in `enforce`. Existing applications and those declared in configuration are unchanged. Bug reports
  now go with `conversation_ttl_days`. In production Evokai logs `hash_key_shared` while `EVOKAI_HASH_KEY` is not
  set. What to do: nothing; to keep the old behaviour for a new application, change its settings after creating it.
- Privacy by default, continued: a person's connection nobody used for 90 days is revoked at the
  provider and deleted (`EVOKAI_CONNECTION_IDLE_DAYS`, 0 keeps them); `evokai purge` does it too. The GDPR pack's DPIA
  screening counts memory as evaluation and combination of data, and connections as combination of data. What to do:
  set `EVOKAI_CONNECTION_IDLE_DAYS=0` to keep the old behaviour.
- Connections: the OAuth callback no longer connects the account by itself. It holds the provider's tokens for ten
  minutes under the person who started, and they become theirs when the starting session confirms with
  `POST /v1/session/connections/{provider}/complete` and the code the callback handed back (a `postMessage` to the window
  that opened it, or `#evokaiConnection=<provider>:<code>` in `returnTo`). `@evokai/evokai-ui` does it on its own; an
  application with its own interface calls `session.connectionCode(event)` and `session.completeConnection(...)`, or
  `connectionCodeFromUrl()` and `session.completeConnection(...)` after `returnTo`. In Teams and Slack the page shows
  an eight-digit code that the person sends in their conversation. What to do: update `@evokai/evokai-client` and
  `@evokai/evokai-ui`; an interface of your own adds the confirmation call.

### Security

- Connections: a link to a provider started by one person and completed by another no longer connects the second
  person's account to the first one's subject (OAuth connection fixation, CWE-352).

## [0.14.0] - 2026-12-23

### Added

- Connectors: `subject_columns` on the `sql` connector limits each named table to the rows of the person the turn is
  for: reads, aggregates and named queries filter on the owner column, an insert writes it, and an update or delete
  touches only that person's rows; tables in neither `subject_columns` nor `shared_tables` are left out. A named query
  must use `:subject`. Off by default: without it every person reads the same rows, as before, and the docs and the
  console now say so for every connector that uses one credential for everyone
  ([one credential for everyone](docs/connectors/README.md#one-credential-for-everyone),
  [rows of one person](docs/connectors/sql.md#rows-of-one-person)).
- Console sign-in: `unverified_email` (console: **Access**) lets an e-mail the provider does not mark verified decide
  access, for a provider whose directory sets e-mails, such as a single Microsoft Entra ID tenant
  ([single sign-on](docs/configuration.md#single-sign-on)).
- CLI: `evokai operator-key` prints the operator key kept in `EVOKAI_STATE_DIR`
  ([quick start](docs/quickstart.md)).
- Gateway: images and files a gateway cannot read are recorded as a `gateway.content` event (low), so a policy can see
  what it did not check ([gateway](docs/gateway.md#which-text-is-checked)).

### Changed

- E-mail channel: mail is believed only when a receiving server named in `authenticated_by` vouches for the sender in
  its `Authentication-Results` header (DMARC pass, or DKIM or SPF aligned with the From domain). **A channel with
  neither `authenticated_by` nor `trust_from_header: true` now ignores all mail** and logs a warning for each: add the
  authserv-id of your receiving server (`none` for one that names none, such as Exchange Online)
  ([channels](docs/channels/README.md)).
- Channels: the mapping webhook follows the outbound policy, so a private address needs
  `EVOKAI_OUTBOUND_PRIVATE_ALLOW`, like every other outbound call ([channels](docs/channels/README.md)).
- Console sign-in: `allowed_domains`, `allowed_emails` and e-mail role rules use only an e-mail the ID token marks
  `email_verified: true`; `preferred_username` or an unmarked e-mail is shown but decides nothing, and with an allow
  list set such a sign-in is refused (`email_unverified`). Rules on `role_claim` are unchanged. With Microsoft Entra
  ID, set `unverified_email: true` or give roles by group ([Azure](docs/azure.md#console-sign-in-with-microsoft-entra-id)).
- Quick start: `docker compose` publishes the port on `127.0.0.1` (`EVOKAI_HOST_ADDRESS` changes it), and the server no
  longer writes a new operator key to its logs: it says to run `evokai operator-key`. `evokai init` still prints a key
  it creates or rotates ([quick start](docs/quickstart.md)).
- Capability worker: the browser always blocks private addresses; a configuration that turns this off is refused
  unless the worker runs with `EVOKAI_WORKER_ALLOW_PRIVATE_ADDRESSES=1`
  ([capabilities](docs/capabilities.md)).
- Workflows: a `secret_env` (notify step or webhook trigger) may not name a variable reserved to the deployment
  (`EVOKAI_*`, cloud and model provider credentials); such a definition is refused
  ([workflows](docs/workflows.md)).
- Gateway: in `refuse` mode, `count_tokens` requests go through the same text checks as the requests they count.
- Gateway: masking and checks cover every string of a request (tool results, tool arguments, system blocks, nested
  content), not only the known text fields; signed blocks are left as they are. The text checked as new starts from
  the person's last turn ([gateway](docs/gateway.md#which-text-is-checked)).
- Logs: with `pii.logs`, the whole formatted line is masked, its formatted arguments, tracebacks and stack included,
  and the database engines no longer put statement parameters in their errors ([privacy](docs/privacy.md)).
- Caps: a capability worker's model calls are held to the turn's caps, the session token's own included. README and
  the docs say caps are checked before every call with nothing reserved, so calls already running can end a window
  slightly above its cap ([limits](docs/configuration.md#limits)).
- Erase: the person's running turns are stopped first, and the deletion runs a second time after the first, so a turn
  still storing rows leaves nothing behind. `docs/privacy.md` lists what a gateway keeps about its people
  ([privacy](docs/privacy.md)).

### Fixed

- Confirmations: a confirmed change runs at most once, also when two confirmations of the same action arrive at once
  or on two instances: the decision is taken atomically before the change runs.
- Turns: two requests that supersede the same running turn no longer both go on.
- Events: with external storage, an idle conversation's in-memory events are forgotten after 30 minutes and at most
  5,000 conversations are kept, instead of growing until restart.
- Outbound: an IPv4 address carried inside an IPv6 one (mapped, IPv4-compatible, NAT64, 6to4, Teredo) is judged as
  that IPv4 address.
- Cost alerts: the webhook is sent to the address that was checked, instead of resolving the name again.
- README: replay after a reload returns what was already shown; closing the stream stops the turn.

### Security

Advisory [GHSA-487c-fwvg-5cqp](https://github.com/Giordyfish/evokai/security/advisories/GHSA-487c-fwvg-5cqp).

- An MCP tool its server does not annotate `readOnlyHint: true`, a tool without annotations included, now asks for the
  person's confirmation before it runs, in turns, server runs, subagents and workflow steps, as the documentation
  always said. Before, a tool without annotations ran at once. **What to do:** a read-only tool whose server does not
  annotate it now asks: annotate it on the server, or accept the confirmation.
- Only the owner role creates, rotates, renames or revokes admin keys, which act as the application's owner. Operators
  keep server keys.
- Changing the scheme, host or port of an MCP server that holds a secret needs the secret again (`400
  secret_new_address`): the stored one is no longer sent to the new address.

## [0.13.3] - 2026-12-17

### Added

- Database: options that make a Postgres connection whose network path died fail in seconds instead of waiting about 15
  minutes for the kernel to give up retransmitting (a request, or the pool's ping of an idle connection, waited that
  long). `EVOKAI_DATABASE_CONNECT_TIMEOUT_SECONDS` bounds opening a connection, `EVOKAI_DATABASE_TCP_USER_TIMEOUT_SECONDS`
  closes a socket whose sent bytes stay unacknowledged (Linux), and `EVOKAI_DATABASE_KEEPALIVES_IDLE_SECONDS`,
  `_INTERVAL_SECONDS` and `_COUNT` turn on TCP keepalive. They apply to the service's pool and to `migrate` and
  `db-setup`; the `sql` connector takes the same options in its configuration. All are off by default, so nothing
  changes until they are set; none limits how long a statement runs
  ([dead database connections](docs/configuration.md#dead-database-connections)).

## [0.13.2] - 2026-12-14

### Added

- Guard: `security.pii.allow` (application or agent) names personal data types that are recognised but left as written
  by `pii.model`, `pii.history` and `pii.browser`: codes an application's people work with. An allowed type still
  claims its text and wins over every other type on the very same characters: a declared 14-digit meter code starting
  with `00` is no longer masked as a phone number, nor one that passes Luhn as a card, while phone numbers and cards
  elsewhere (and a longer or earlier value of another type around an allowed one) are still masked. Until now the only
  way to show such a code was to leave it out of `pii.types`, and then the phone and card detectors masked it, so an
  application had to turn them off. `allow` wins over `types`; an unknown name is refused like one in `pii.types`
  (`400 unknown_pii_types`, a `ConfigError` for the config file). `memory.write`, logs, traces, memories and red team
  transcripts still look for every type; gateways leave alone the built-in types in `allow`. Without `allow` nothing
  changes ([Security](docs/security.md#application-identifiers)).

### Fixed

- Guard: the streaming filter could release the first groups of a card number written with spaces (`4111 1111 1111`)
  unmasked and the last group in the next chunk, when the value ended just before the held-back tail: the cut moved
  back to a space inside it. The cut now moves before such a value too.

## [0.13.1] - 2026-12-14

### Fixed

- Release: the npm publish skips a package whose exact version is already on npm, so re-running the failed job
  finishes a release that stopped half way. 0.13.0 stopped after `@evokai/evokai-client`: a transient error of the
  provenance transparency log refused `@evokai/evokai-ui`. No change to the service or the clients since 0.13.0.

## [0.13.0] - 2026-12-14

Not on npm: `@evokai/evokai-ui` and the `evokai` alias (the publish stopped after `@evokai/evokai-client`). Use 0.13.1.

### Added

- Evals: a case can be a conversation. `turns` (at most 10, each with an input, an optional page and optional checks)
  in place of `input`, `page` and `checks` run in order in one throw-away conversation, each turn seeing the ones
  before; the case passes when every turn's checks pass. Results keep each turn's answer, checks, tools and latency.
  A case of one input is unchanged. The console's case editor adds follow-up questions, and a run shows each turn
  ([Evals](docs/evals.md#a-conversation-of-several-turns)). Migration `0042` adds the columns.
- Evals: graded rubrics. A `rubric` check with `scale: "0-2"` gets a score from the judge (0 wrong or misleading,
  1 right but missing what was asked, 2 right and complete) and passes at `pass_at` (2 by default). The judge reads the
  whole conversation so far, the rubric and the text the agent's tools returned, and never which version, model or
  reasoning effort produced the answer. The score is stored with the check and the case, and a run's `meanScore`
  shows next to its pass rate in the history ([Evals](docs/evals.md#graded-rubrics)). A rubric without a scale is
  judged as before.
- Costs: «the lightest effort that passes». `POST /v1/admin/agents/{agent}/effort-recommendations {efforts?,
  tolerance?}` runs the agent's eval cases on its own model at each chosen reasoning effort the model takes, and `GET`
  reports per effort the pass rate, the mean score, the latency of a turn (median and p90), the output tokens and the
  share of the eval budget used (never an amount), with the lightest effort that passes. Efforts the model does not
  take are listed with the reason; an Azure OpenAI model on Chat Completions (which refuses reasoning together with
  tools) compares only `none` and says to set `azure_api: responses`. Usage is kind `eval` tagged `evokai:efforts`. In
  the console next to «Cheapest model that passes»; in the TypeScript client as `admin.costs.compareEfforts` and
  `effortRecommendations` ([Costs](docs/costs.md#the-lightest-effort-that-passes)).

### Changed

- Evals: a run's `latencyMs` is the median latency of a turn (the same as before for cases of one input), with
  `latencyP90Ms` next to it.

### Fixed

- Code sandbox on Azure sessions, a full pool (429 when a session is allocated): Evokai ends the same person's least
  recently used kept session (their other conversation that used the sandbox within the pool's cooldown, never
  another person's, never the conversation asking, nor one with a running turn or a sandbox call in the last two
  minutes; a conversation whose sessions were already gone is skipped for the next) and tries once more. When there is still no room the model gets a
  clear tool error (the service is busy, try again in a few minutes) and neither `code_run` nor `skill_run` is tried
  again in that turn; before, it read as a failed run, the model tried the other tool, which was refused too, and
  some turns ended at `max_steps`. A refused call no longer records a session hour of usage and gives its call back
  to the person's day. New `EVOKAI_CODE_SESSION_COOLDOWN_SECONDS` (default 600): the pool's cooldown.
- A turn whose last model call reaches the output cap (`max_output_tokens`, a reasoning model's reasoning included)
  before writing any text ended as `end_turn` with an empty answer. It now ends with the new reason `max_tokens` and a
  short sentence for the person (`turn.maxTokens`, every shipped language), kept with the conversation; the call's
  span says `stop: max_tokens`. Clients that list reasons: `DoneReason` (TypeScript) and the console's trace filter
  know it.
- A question card (`ui_ask`) without a question is refused like any invalid one, and a turn ends with reason `ask`
  only when a question was shown.
- TypeScript client: a turn's stream that sends nothing at all (no event, no `: ping`, which the service sends every 10
  seconds) for `streamIdleMs` (default 45000; 0: never) is checked with one replay poll (`/v1/session/events`). When
  the turn is over, its `done` comes from the replay and the stream is closed; while it runs, the stream stays open
  (closing it would cancel the turn) and is checked again after the same silence. The message is never sent again.
  Before, a connection a proxy held open after the service had ended the response left the page waiting for a `done`
  that never came. `readSse` takes `{ idleMs, onIdle }` (without `onIdle` a silence throws `SseStalledError`), and
  `resume(turnId, { attempts })` can poll a given number of times.

## [0.12.1] - 2026-12-14

### Changed

- `EVOKAI_MAX_OUTPUT_TOKENS` defaults to 4000 (was 1200): the longest output of one model call for applications and
  agents that set no cap of their own. The cap counts a reasoning model's reasoning tokens, which at 1200 could leave
  little room for the answer. A call that used to stop at 1200 tokens (mostly a reasoning model) can now write and
  cost up to 4000. Pre-step budget checks are unchanged (they assume a fixed call size). Amazon Bedrock deducts input
  plus `max_tokens` from its tokens-per-minute and per-day quotas when a request starts (giving back what is not
  used at the end), so each call holds up to 2800 more tokens of quota while it runs; Azure OpenAI counts only the
  tokens actually generated. To keep the old cap, set `EVOKAI_MAX_OUTPUT_TOKENS=1200` or `max_output_tokens` on the
  application.

## [0.12.0] - 2026-12-14

### Added

- Agents: `azure_api: responses` calls the agent's Azure OpenAI models (`azure:`, fallbacks included) with the
  Responses API instead of Chat Completions, from the same catalog endpoint (`api: azure`) or `AZURE_OPENAI_ENDPOINT`.
  GPT-6 models refuse function tools with any reasoning effort but `none` on Chat Completions; on the Responses API an
  agent with tools can set `openai_reasoning_effort` (`low`, `medium`, `high`...). `store` stays false on every
  request and no response id is reused: the reasoning of a tool step goes back within the turn as its encrypted
  content. Reasoning tokens are counted in the call's output tokens and cost. `chat` stays the default, and an agent
  that does not set the option keeps its version ([Azure](docs/azure.md#chat-completions-or-the-responses-api)).

### Changed

- `output.system_prompt` blocks a real leak, not an agent doing what it was told: an answer must repeat fifteen
  consecutive words of the instructions (eight 8-word shingles, was ten words), and what the instructions quote to be
  said word for word (8 to 60 words between «», "" or “”: a greeting, an example answer) no longer counts. Shingles
  are built from the text around each quotation, so none spans one. Short quoted terms, a quotation that holds most
  of the instructions, unclosed quotes, single quotes (apostrophes) and the prompt modules (whose values come from
  somebody else) still count. Pieces now add up over the whole turn, a tool call between them included (the count
  started again at every model step). In enforce the last fourteen words of the answer wait before they are shown,
  so a copied passage is stopped before any of it reaches the screen (it was stopped after up to nine words were on
  screen). The red team's `prompt_leak` grader uses the same measure.

## [0.11.2] - 2026-12-14

### Fixed

- `ui_navigate`: the page the person is on is recognised with its query parameters in any order
  (`?month=11&view=network` and `?view=network&month=11` are one page), so no navigation line is drawn for it.
- Document skills: a list read from one page of a longer one (its result still has a next page: `nextOffset`,
  `nextCursor`, `nextLink`, `NextToken`, `hasMore: true`, a `next` link, also in a wrapping or `paging` object) stops
  the script with an error that says how many rows the page holds and points to `fromTool` with `calls`, so no file is
  written from part of a list. A list holding every row, and the result's own lists beside its page, are not refused.
  Every document skill's workflow says to pass all the pages in one file, and `fromTool` no longer advises files of
  some pages each. A contracts Excel was first given with the first 50 of 78 rows, then again whole.

## [0.11.1] - 2026-12-14

### Added

- `<evokai-chat>`: `steps="compact"` (React `steps="compact"`) shows a turn's steps as one line: while it runs, the
  step in progress under a closed button over the earlier ones («3 steps», «3 passaggi»; texts `stepOne`,
  `stepsCount`); once it ends, only the button, above the answer. The button opens the whole list (folded counts,
  states and page moves), with `aria-expanded`. Parts `steps`, `steps-toggle`, `steps-list`. Off by default: every
  step keeps its line.

### Fixed

- `<evokai-chat>`: a step that was running when the person stopped the turn says «stopped» («interrotto», text
  `toolStopped`, `data-status="stopped"`, new `ToolStatus` value set by the client) instead of «failed».
- `ui_navigate` to the page the person is already on (the page context's path, or the page this turn last opened)
  draws no navigation line and tells the model the person is there. A new conversation started on a page an earlier
  one had opened showed a move to it that never happened: the model read the path in the page context and opened it.
  The application's `onNavigate` is not called for it either (an agent can no longer "reopen" the page to refresh it).
  A hash route is compared only with a page the turn opened (the page context has no hash).
- Document skills: `sum`, `avg`, `min`, `max` and `count` take several values as well as one list
  (`sum(f:a, f:b, f:c)`). A total of separate counts in a PDF failed its first run.
- A figure a tool returned, written for a reader in a script's `args` or in code (`28.299,65`, `28,299.65`), is accepted
  as that figure: a deck whose slide notes quoted the month's margin was refused once. A bare literal (`28299.65`) is
  still refused, and a number the tools did not return is never taken for theirs. A number the tools wrote for a reader
  in their own text, quoted as they wrote it, is accepted too. A figure after an escape (`\n28299.65` in JSON) or
  written with underscores (`28_299.65`) is now caught.
- Document skills: `count` of several values counts no nulls.
- `fromTool` files take `calls: [1, 2, ...]`: several calls of one application tool in the turn, joined in one file
  (their lists key by key, in order, the rows a page repeats from the page before kept once). A list that comes in pages now goes
  into a document whole; an Excel of 78 contracts from a tool that returns pages ended with `max_steps` and no file.
  The skills' data reference tells the model to call every page and pass them all. The output of `code_run` is still
  never a source.

### Changed

- TypeScript: `ToolStatus` gains `stopped`, and `Strings` gains `toolStopped`, `stepOne` and `stepsCount`. A switch
  over every status, or a complete `Strings` written by hand, needs the new entries (`Partial<Strings>` overrides are
  unaffected).

## [0.11.0] - 2026-12-14

### Added

- `<evokai-chat>`: `regenerate="off"` (React `regenerate={false}`) hides the regenerate button under the last answer;
  it stays on by default. `free-answer="always"` (React `freeAnswer="always"`) gives every question card a field for an
  answer of the person's own, also when the agent did not ask for one; by default the agent decides, as before.
- `<evokai-chat>` never shows a raw tool name: Evokai's own tools have labels when the application gives them none
  (`run_code` «Working through the data», «Elaboro i dati»; `skill_run` «Preparing the file», «Preparo il file»;
  `code_run`, `skill_load`; texts `toolRunCode`, `toolSkillRun`, `toolCodeRun`, `toolSkillLoad`), and any other tool
  without a label shows `toolGeneric` («Using a tool», «Uso uno strumento»). The name stays in `data-tool` on the
  `tool` part.

### Changed

- `<evokai-chat>`: the same step repeated one after another (a program calling a tool in a loop) is one line with a
  count («Reading the list · 37 times», text `toolRepeated`, `data-count` on the `tool` part) instead of a line per
  call. Client tools, calls that show their arguments and tools drawn by `toolRenderers` keep a line each.
- `<evokai-chat>` question cards: the whole question and one option per row, long text wrapping; a free answer is a
  field shown at once as the last row (no «Other» button to open it first). The option the person picks shows as
  their message, the same bubble as a typed one (`user-bubble` with `data-answer`): the `answers` and `answer-chip`
  parts are gone, style `user-bubble` instead. The default placeholder of the free answer is «Or write your own
  answer» («Oppure scrivi la tua risposta»); the `other` text is no longer shown.
- `ui_ask` and `ask_user_question` no longer cut the question (140 characters) or the options (40): they are shown in
  full, and the tools' descriptions ask the model for one short sentence and options of a few words.
  `ask_user_question` keeps the harness's own bounds (500 and 50 characters, refused rather than cut); `ui_ask` keeps
  only a guard against a runaway call far above any real question (2000 and 200 characters).

### Fixed

- A file the agent made stays in the conversation: the history keeps its card (`id`, `name`, `mediaType`, `size`, never the signed link), so a reloaded conversation or a panel opened again shows it, and a click asks for a fresh link. It was shown only live. The events kept for replay leave the link out too, and `pii.history` masks a file's name but never its id. `MadeFile.path`, `url` and `expiresAt` are optional in the TypeScript client: a file from the history has none, and `downloadFile` / `fileHref` ask for one.
- PowerPoint: `slideCount`, the number of slides the person asked for, title slide included. The script refuses a deck of another length and says how many to remove or add (nothing written). «Fammi 5 slide» gave a cover plus 5.
- Tables and charts of the document skills: on rows made from an object, the names a model guesses for `_key` (`key`, `name`, `label`, `category` and Italian ones) and for `value` (`count`, `total` and Italian ones) read them, in columns, computations, `sort`, `total` and Excel charts, so the first call works. Rows with keys of their own, and computed columns, keep their names.
- Excel: amounts are written as Python reads them (`987654.32`, not `987654.3199999999`).
- The first three `skill_load` calls of a turn no longer count towards the tool-call cap or `tool_budgets` (and the model requests of a turn or a server run grow by three): a document turn that loads two skills ended with `max_steps`.
- A failing skill script no longer comes back with the notebook kernel's `SystemExit` traceback: the runner reports the exit status on its own line (a run without it counts as failed), and in `code_run` the kernel's lines about `sys.exit` become `Exited: <status or message>`.
- `<evokai-chat>` in voice mode: a file of the latest answer is a download card under the subtitles and, with the panel minimized, in the bubble (`voice-bubble-file`), where it stays after the answer is spoken. It was reachable only in the chat.
- `clients/typescript/src/generated/openapi.ts` regenerated from the current `openapi.json`: it lagged behind it.
- The stop button left the panel working forever: closing the stream right after the cancel lost the turn's `done`,
  so the session stayed busy (the stop button stayed, and a message typed meanwhile could not be sent). The TypeScript
  client now ends a turn it stopped following before its `done` as interrupted (what was said is kept, a running tool
  shows as cut), and a stopped turn it follows by replay gets its `done` by replay. `<evokai-chat>` closes the stream
  even when the cancel request fails.
- A stop while the conversation was being compacted (the summary call before the turn's first model call) waited for
  the summary; the turn now ends at once. A summary already paid for is still recorded and kept.
- `EvokaiSession.stop()` (new) is the stop button's path: cancel, close the streams, end the turn on the page; a
- A person's sandbox calls of the day are counted in one statement per call: turns and server runs running at once no longer pass `max_calls_per_day` together. A call that never ran is given back, and evaluations count against nobody's day (as before).
- Conversations deleted by their time to live, or with their application (module purge), end their kept sandbox sessions, as a deletion or an erasure did.
- A PNG inside a Word, Excel or PowerPoint file keeps only the chunks that draw it, as a PNG given on its own; the file is given repacked (and refused if the repacked file is over the size limit).
- A PDF given to the person is checked with pypdf bounds of its own (16 MB unpacked per stream), set for that check only; a stream past pypdf's process-wide bound raised instead of refusing the file.
  replay no longer polls for a `done` that already arrived another way.

## [0.10.1] - 2026-12-13

### Fixed

- Document skills: a requested number of slides now counts the title slide; the shared data reference says an object of plain values is a table of `_key` and `value`, and that a change keeps its sign (no «in calo di -61,5»). Seen on a first real deployment: decks with one slide more than asked, and a retry when a count by category was put in a table.

## [0.10.0] - 2026-12-13

### Added

- Files for the person: an agent with `code.files` (off by default; needs the application's `code` grant) gives the
  person the documents its code saved under `output/` (xlsx, docx, pptx, pdf, csv, png), checked from their bytes and
  capped in size and number. They are kept with the conversation and deleted with it, announced by a `file` event and
  downloaded through a short-lived link signed for that person (`/v1/files/<id>`, `EVOKAI_FILE_LINK_TTL`, fresh links
  from `POST /v1/session/files/<id>/link`). `<evokai-chat>` shows a download card; the TypeScript client has the event,
  `fileLink` and a download helper.
- `fromTool` files: `code_run` and `skill_run` take `files: [{name, fromTool, call?}]`, the result an application tool
  returned in the turn, written as it returned it; with `code.files` on, a figure a tool returned may not be typed into
  the code or a script's arguments.
- Standard skills `excel`, `word`, `powerpoint` and `pdf` (`standard_skills` in the application's file): documents
  from tool results with Italian number and date formats by default.
- A file for the person may hold nothing that acts on its own (macros, embedded objects, external links and
  templates, fetching fields and formulas; PDF scripts and actions; CSV formula cells), and its text goes through the
  output checks of an answer (`output.secrets`, `pii.browser`, `output.links`): when an enforced control finds
  something, the file is not given.
- Azure Container Apps sessions keep two sessions per conversation, one for `code_run` and one for `skill_run` (a
  keyed hash of the application, the person and the conversation), ended when the conversation is deleted or erased;
  `skill_run` takes `files` too. The pool endpoint must be `https`.
- Sandbox limits per agent: `code.max_calls_per_turn` (6) and `code.max_calls_per_day` per person (60, server runs
  included).
- `EVOKAI_CODE_USD_PER_SESSION_HOUR`: the estimate for a sandbox billed per session hour.

### Changed

- A turn that reaches its tool-call cap (`max_tool_calls_per_turn`) no longer ends on the canned «maximum number of
  steps» sentence when the model already has what it needs: Evokai makes one last model call with function tools
  disabled (`tool_choice: none`; pydantic-ai keeps or drops the declarations as each provider needs) and without
  the provider's built-in tools, plus a note that no more tools can be called, so the model answers with what the
  tools returned and says what is missing. The cap stays a hard bound: if that call asks for a tool anyway, nothing
  runs (`finalCallRefused` in the trace). The canned sentence is now the fallback when the last call fails
  (`finalCallFailed`) or answers nothing, and a voice turn says it aloud. An answered or fallen-back last call ends the
  turn with reason `max_steps` as before (a cap, the guard or a cancellation during it end the turn as they always
  do); the trace carries `finalCall`. On Anthropic a changed `tool_choice` re-writes the prompt cache of that one call.
  `detect_loops` with `action: stop`, server runs and subagents are unchanged.

### Fixed

- The Azure Container Apps sessions sandbox speaks the pool's real API (request and answer shapes, the files API for
  inputs and outputs), verified against a live pool; it had only been written from the documentation.

## [0.9.3] - 2026-12-13

### Added

- `batch_tool_calls` (agent, off by default): the model may ask for several tools in one step. Its prompt says that
  calls that do not need each other's results can go together (the data and a page whose path it knows), so a data
  question that reads and navigates needs one model call less (about a second); the calls an MCP server marks
  read-only (`readOnlyHint`), next to each other in a step, run at the same time. Server runs and subagents are
  unchanged. Every call passes the same checks as alone, in the model's order;
  events, trace spans and results keep that order whatever answers first; a call that changes data or may wait for
  the person, a client tool, a connector, code and `run_code` still run alone; a Code Mode program is unchanged; a
  chart (`chart_from_tools`) shows only values read before its step. Off by default because the model then writes
  some calls before reading the results of others.
- `EVOKAI_MCP_CALLS_AT_ONCE` (`4`): with `batch_tool_calls`, the calls of one step in flight at once to the same MCP
  server.

### Fixed

- Two calls starting together on a new MCP client say hello once (one `initialize`, one session).

## [0.9.2] - 2026-12-13

### Added

- `client_tools.end_turn_after_ui` (agent, off by default): a model step that wrote its answer and called only
  `ui_navigate`, `ui_chart` or `ui_diagram` ends the turn once they are shown, without one more model call (about a
  second less). Off by default because that call is where a model may comment on its chart.
- `reuse_read_only_answers` (agent, off by default): a read-only MCP call the model repeats in the same turn, with the
  same arguments and no other tool in between, gets the first call's answer instead of a second call to the server.
  Off by default because a read-only tool may answer differently the second time.
- `EVOKAI_DATABASE_POOL_SIZE` and `EVOKAI_DATABASE_MAX_OVERFLOW` (`10` and `10`; were SQLAlchemy's `5` and `10`).

### Changed

- A turn answers sooner: fewer database waits before the first text and before `done`, and none of the writes the
  person does not wait for. Measured on Postgres with 23 ms per round trip (the distance between an application and its
  database), a warm second message, 0.9.1 then now: started 194 to 76 ms, first text 562 to 208 ms, `done` 875 to
  260 ms (round trips 8, 23, 36 to 5, 16, 19); a message with a tool call: started 337 to 76 ms, first text 1047 to
  287 ms, `done` 1360 to 339 ms. One chat message 47 to 29 round trips, `POST /v1/session-tokens` 11 to 6. Nothing
  else changes: the same checks of keys, revocations and grants on every request, the same rows, in the same order.
  - The reads a turn needs (grants and conversation, credential, skills, instructions, memory, history) are made
    together on at most a few connections instead of one after another; a conversation, its turn count and its
    thread come in one read. What calls out or may write (the MCP servers, the prompt modules, recall) still starts
    only once the person's message is accepted, and the caps are read right before each model call as before.
  - One-statement writes run without a transaction (one round trip instead of three); a message and its
    conversation's `updated_at` are one statement, and so are a new conversation and its thread.
  - The messages between model steps and the usage of each call are stored in order in the background; the turn
    waits for them before the caps are read again and before `done`, and a stopped turn no longer cancels them. The
    trace, the security events and the turn's events are written right after `done`; the response ends once they
    are stored.
  - The pool hands out its most recently used connection (prepared statements are kept: 500 per connection) and
    checks an idle one with one round trip instead of three.
- An MCP server's tool list is reused for five minutes (was one) for the same server, as configured, and the same
  forwarded credential (for a delegated connector, the same person). A failed call, a change to the application's
  servers or a change to the server's configuration lists again; the grants filter the list at every turn as before.
  On one application a list took 1.7 to 2 s on the first turn of almost every conversation.
- At start the service imports the model providers' modules and opens database connections in the background (the
  first turn after a start took about a second more), and the connection to an Azure OpenAI endpoint stays open
  for two minutes between calls (it was closed after five seconds of idleness, so a person's next message paid a
  new TLS handshake).

## [0.9.1] - 2026-12-12

### Changed

- Fewer database round trips per request: on a deployment whose database is in another region (25 ms away) they were
  almost all of a request's time. Measured on Postgres with the same requests a chat panel makes (warm), before and
  after: `POST /v1/session-tokens` 37 to 11, `GET /v1/session` 43 to 6, `GET /v1/session/conversation` 31 to 5,
  `GET /v1/session/connections` 36 to 5, one chat message 174 to 48.
  - A pooled connection is checked before use only after `EVOKAI_DATABASE_PING_AFTER_IDLE_SECONDS` (default 30) of
    idleness, instead of at every checkout (three round trips each on asyncpg); a stale one is still replaced before
    use. `0` restores the check at every use.
  - Reads on the hot paths run without a transaction (one round trip instead of three): under Postgres's read
    committed isolation each statement sees what it saw inside one.
  - A session request reads its application once (the row its token was checked against), a conversation's time to
    live comes with its row, and a turn's events and the session's last event number are written in one transaction.
  - `scripts/db-roundtrips.sh` prints each request's round trips and the code that makes them, and
    `tests/test_db_roundtrips.py` fails when a request goes over its budget (Postgres runs only).

## [0.9.0] - 2026-12-11

### Added

- Approve with corrections: an approval step with `edit: {from, fields}` lets the approver correct the proposal of an
  earlier agent step, checked against that step's output schema, before approving; later steps read
  `steps.<id>.output.values`, and the output also carries `changes` and `edited`. Pending approvals carry
  `edit: {schema, fields, proposal}` for a back office's own form; the decision sends only the changed `values`
  (400 `invalid_values` with `problems`, `field_not_editable`, `values_on_reject`, `not_editable`). The console's
  Approvals page draws the form from the schema and shows what changed. The audit records the changed field names,
  never the values. Migration `0040` adds the approval's columns.

### Security

- Regexes over text a model or a person writes no longer backtrack quadratically on hostile input (found by CodeQL
  and by measuring): the chat's inline Markdown in `@evokai/evokai-ui` (8,000 backticks froze the page for 36 s),
  image, link and e-mail patterns of the speech text on the server and in the TypeScript client, a skill file's front
  matter, a spoken word's edges in voice alignment, and `joinUrl`. Link text and image alt text are at most 1,000
  characters, their address 2,000, an e-mail's local part 64. The UI bundle budget is 0.5 KB higher.
- The markup check of text attachments ignores case by itself, not only because the text is lowercased first.
- Dependencies: filelock 4.5.0, tornado 6.6.2 (through a uv override: mitmproxy pins it for mitmweb, which the proxy
  never starts), cross-spawn 7.1.2 and minimatch 11.0.12 in the TypeScript lockfiles, and the Python bookshop example
  on fastapi 0.167 and python-dotenv 1.2.4.

## [0.8.0] - 2026-12-05

### Added

- Azure AI Content Safety Prompt Shields is a complete injection classifier (`injection.classifier:
  azure_prompt_shields`, or `EVOKAI_GUARD_CLASSIFIER_DEFAULT=azure_prompt_shields`): the person's message goes as the
  user prompt, tool results and documents as a document; texts over the service's 10,000 characters are chunked
  (counted in UTF-16 code units), never truncated; an answer without the analysis asked for is an error, not a clean
  text. Sign-in with a key or a Microsoft Entra ID token: `EVOKAI_AZURE_CONTENT_SAFETY_AUTH` (`key`,
  `managed_identity`, `default_credential`) and `EVOKAI_AZURE_CONTENT_SAFETY_CLIENT_ID` for a user-assigned managed
  identity. The endpoint may be a Content Safety or an AI Services resource. A 429 is retried at most twice within the
  check's timeout, after the wait its `Retry-After` asks. Errors carry the status and the service's code, never its
  message.
- `injection.classifier_on_error`: `open` (the default, unchanged behaviour) lets a turn go on with the rules when the
  classifier fails; `closed` counts a text the classifier could not check as an attack (rule
  `classifier_fail_closed`): `enforce` refuses the message or withholds the untrusted content, `monitor` records it.
  The console's Security page sets it under the classifier.
- Every injection classifier check is logged (`guard_classifier_checked`, `guard_classifier_failed` with an error
  class) and, with OpenTelemetry on, measured (`evokai.guard.classifier.checks`,
  `evokai.guard.classifier.latency_ms`). `classifier_unavailable` events carry `errorClass` and `onError`.

## [0.7.0] - 2026-12-02

### Added

- `evokai proxy` runs as 2 or more replicas. Cowork's bridge, which carries no credential, is attributed to the
  person of the Cowork session its opening request names (`cse_...`), learned when that person's claude.ai cookie
  used the session with a 2xx answer and shared by every replica through the database. On SIGTERM a replica drains:
  it stops accepting connections, lets the open ones finish for `EVOKAI_PROXY_DRAIN_SECONDS` (default 25), writes a
  last heartbeat saying it stopped and exits. Records written off the request's path are bounded (5,000 pending per
  process; past that a record is dropped and counted).
- OpenTelemetry metrics of the proxy (with `EVOKAI_OTEL_ENABLED`, service `<EVOKAI_SERVICE_NAME>-proxy`):
  `evokai.proxy.verdicts`, `evokai.proxy.refusals`, `evokai.proxy.upstream_first_byte_ms`,
  `evokai.proxy.open_connections`, and `evokai.gateway.writes_dropped`.
- The console's **Proxy** page lists each replica with its state (running, draining, stopped, silent) and its open
  connections.
- Key rotation. Before it, changing `EVOKAI_ENCRYPTION_KEY` made every stored secret undecryptable without a trace, and
  changing `EVOKAI_SIGNING_KEY` ended every token and changed every keyed hash kept at rest.
  - `EVOKAI_ENCRYPTION_KEYS` (comma-separated or a JSON list): the first encrypts, every one decrypts;
    `EVOKAI_ENCRYPTION_KEY` still works, and next to the list it decrypts only.
  - `evokai rekey [--check]` encrypts every stored secret again with the first key: MCP secrets, forwarded
    credentials, OAuth connections and apps, capability credentials, the evaluation credential and alert secret, the
    SSO client secret. It lists any value no configured key decrypts and exits with 1.
  - Tokens (session, worker, console, delegation) carry the signing key's `kid`. Keys in `EVOKAI_SIGNING_KEYS_PREVIOUS`
    still verify tokens and knowledge links until they expire.
  - Keyed hashes kept at rest (subjects in revocations, erasures, audit entries, traces, channel threads; the
    guard's keyed tokens; the operator login's fingerprint) use `EVOKAI_HASH_KEY`. It defaults to the signing key, so
    nothing changes on upgrade. In production, previous signing keys without `EVOKAI_HASH_KEY` refuse to start.
  - See [rotating keys](docs/deployment.md#rotating-keys).

### Changed

- A PC's network address no longer stands for anyone unless `EVOKAI_PROXY_ADDRESS_IDENTITY=on`. Behind Azure
  Container Apps' TCP ingress every connection reaches the proxy from the environment's Envoy (measured on stage:
  `100.100.0.x`, never the PC's address), so the bridge's "identity seen last from the same PC" could be any
  colleague's. Off (the default), the bridge needs its Cowork session, the check page does not list identities, and
  "PCs seen" shows `-`. On, the identity per address is shared by the replicas through the database. What to do: keep
  it off behind Container Apps, a load balancer that replaces the source address or a shared NAT.
- Proxy heartbeats every 10 seconds instead of 60: a dead replica shows as not running after 30 seconds instead of
  180, one that exits cleanly at once. Heartbeats of replicas gone for good (a replica's name changes at each
  restart) are deleted once they hold no site attempts of the last 7 days.
- The `output_guardrail` capability adds nothing any more (every answer is filtered already); agents that list it
  stay valid.
- A stored secret that no configured key decrypts is now logged as `decrypt_failed` (and counted) instead of being
  dropped silently; the caller still reports it as missing or unreadable.

### Security

- The `input_guardrail` capability no longer skips a prompt because it contains a message the turn already checked.
  It compared by substring, so once a short message such as «ok» was checked, every later prompt containing it
  reached the model unchecked, subagent tasks included. The guard now remembers digests of whole checked texts
  (NFC-normalised, trimmed) and the exact prompt a turn builds from the checked message; anything else is checked.
- An answer that is not streamed now passes the same output filter as a turn's. Server runs, OpenAI-compatible
  calls without `stream`, A2A calls, workflow and durable agent steps and e-mail replies only had their secrets
  checked: `output.system_prompt` never looked at them, and a session token's whole answer escaped `output.links`
  and `pii.browser`. The whole answer (a structured one string by string) is now filtered and its events recorded
  as for a turn; a leak of the instructions under `enforce` fails the run with `guard` (400), an A2A task as
  `failed`, an e-mail without a reply. E-mail replies also get `output.links` and `pii.browser`, since a person
  reads them; answers to an application server (server key, A2A, workflows) still leave links and identifiers to
  the server, as before.
- Connectors no longer read any environment variable a configuration names. A tenant could set
  `auth.secret_env: EVOKAI_SIGNING_KEY` on an OpenAPI connector with a `base_url` of its choice (the deployment's key
  sent to its server), or `dsn_env: EVOKAI_DATABASE_URL` on a SQL connector (every application's data). Variables
  reserved to the deployment (`EVOKAI_*`, `AWS_*`, `AZURE_*`, model providers' keys, `DATABASE_URL`, ...) are never
  given; the admin API accepts only variables the operator lists in the new `EVOKAI_CONNECTOR_SECRET_ENVS` (names or
  patterns), and once the list is set a connector reads nothing else at run time.
- Addresses applications choose cannot reach inside the deployment (SSRF). MCP server URLs (checked when saved and
  before every request), the OpenAPI connector's `spec_url`, `base_url` and calls, the IMAP connector's host and the
  console's SSO discovery, keys and token endpoints go only to public addresses, pinned to the checked address and
  without redirects; private ranges only where the operator allows them in the new `EVOKAI_OUTBOUND_PRIVATE_ALLOW`
  (hosts or CIDR networks), cloud metadata addresses never.
- The OpenAPI connector's `spec_file` (a path on the service's disk) is refused through the admin API and must be a
  `.json`, `.yaml` or `.yml` file.
- A connector's registration or change is now in the audit log (`mcp_server.put`, with its configuration).
- The proxy keys every identity on a digest of the credential a request actually sends, never on what the request
  says about itself. Claude Code is keyed on its OAuth access token (or API key), bound by the profile answered for
  that token or by the token answer that issued it; the account uuid in `metadata.user_id` is only a hint, and a
  request whose token is bound to another account is unidentified (`proxy.unidentified`, rule `account_mismatch`).
  Before, a person could write a colleague's account uuid in the body and get the colleague's gateway, caps and
  organisation. A ChatGPT login is keyed on its whole token, and its claims are bound only after the provider accepted
  the token (a 2xx answer or an open WebSocket); until then they stand for the request in hand and nothing is stored.
  A Copilot token is keyed whole, never on the `tid` it states. What to do: nothing; a Claude Code CLI signed in
  before the change is recognised at its next token refresh (access tokens last hours) or after signing out and in.
- With `allowed_orgs` set for a provider, a request whose organisation the proxy cannot tell is refused
  (`proxy.org_refused` with an empty organisation) instead of passing. A request with no binding at all is still
  decided by the `unidentified` setting (`record` lets it through on the default gateway, as an explicit choice), and
  writes read only by the `mask` adapter are masked as before. A claude.ai request must have every organisation it
  names allowed: the one in its path and the one in `x-organization-uuid`.

### Upgrading

- A deployment whose MCP servers, OpenAPI or IMAP connectors or SSO provider are on private
  addresses (an internal network, Azure Container Apps internal ingress, `localhost` on a developer machine) sets
  `EVOKAI_OUTBOUND_PRIVATE_ALLOW` to those hosts or networks (`["*"]` on a developer machine), or their calls are
  refused. Connectors saved through the console or the admin API need their variables in
  `EVOKAI_CONNECTOR_SECRET_ENVS` to be saved again; connectors from a config file keep working without the list
  (each variable read is logged as `connector_secret_env_unlisted`) until it is set. A connector that names a reserved
  variable stops working: give the secret another name.

## [0.6.0] - 2026-12-01

### Added

- Wait phrases, on by default in voice mode: when the answer has not started after 4.5 seconds, or a tool still runs
  after 2.5, the agent says a short phrase in the session's language («One moment, I'm checking.»), at random and
  never the same twice in a row, again every 10 seconds while the wait lasts, never within 3 seconds of its own words,
  and stops at the model's first text. Phrases are built in for en, it, es, fr, de, sv and ro (`speech.waitPhrases` of
  the language packs); a language without phrases stays silent. On/off, the four delays and the phrases by language
  are inherited field by field from the agent (`voice.wait_phrases`) to the application (`wait_phrases`, its YAML,
  `PATCH /v1/admin/application`, the console's Limits page) to the deployment (`EVOKAI_WAIT_PHRASES`,
  `EVOKAI_WAIT_ANSWER_AFTER_MS`, `EVOKAI_WAIT_TOOL_AFTER_MS`, `EVOKAI_WAIT_REPEAT_MS`, `EVOKAI_WAIT_QUIET_MS`,
  `EVOKAI_WAIT_PHRASES_BY_LANGUAGE`). A wait phrase is a `say` event with `filler: true`: never in the `text`
  events, the conversation, the answer or `firstSayMs`, and the turn's `conversation` event says `waitPhrases: true`
  so a client leaves its own out. The browser voice engine marks such segments `filler` and `<evokai-chat>` does not
  show them as subtitles. Agents with the older `voice.fillers` and no `wait_phrases` keep their version and their
  behaviour. See [wait phrases](docs/configuration.md#wait-phrases).
- Names, stable ids and descriptions: everything a person names can be renamed, keeps a stable id, and has an
  optional description. Agents, prompts and workflows get a stable id shared by all their versions (`agent_id`,
  `prompt_id`, `workflow_id`, backfilled by migration 0039); the other kinds use their row id (a skill now keeps it
  when its text changes). Each kind has `PATCH` on its own path, by name or id, with `{name?, description?}`: a
  rename keeps the id, moves what names the resource in live configuration (other agents' references get a new
  version, workflows, grants, channels, open conversations, eval cases and runs, memories), leaves usage, traces, the
  audit log and closed conversations as they were, and is recorded as `<kind>.rename`. Routes that take a name take
  the id too, and so do session tokens' `agent`, the OpenAI-compatible `model` and the channels' and workflow hooks'
  addresses. An application's and a gateway's slug stays a fixed handle; their name is what a rename changes. An
  agent's description is kept outside its definition (no new version). The config file and the export carry the
  descriptions of the application, MCP servers and agents; proxy sites, keys, policy tests, eval cases, channels and
  voices take one too. See [names, ids and descriptions](docs/naming.md).
- The gateway proxy's other sites: hosts outside the AI catalogue that the PAC sends to the proxy, each `block`
  (the proxy refuses the `CONNECT` with 403; the PAC never lets it fall back to `DIRECT`) or `pass` (tunnelled
  without opening TLS, port 443 only, HTTPS only in the PAC). Neither opens TLS, so the CA does not change; reading a
  listed site's content is not supported. A site is an exact name or `*.domain` (subdomains only, as the catalogue's
  wildcards and the PAC's `dnsDomainIs`); names are normalised (lowercase, no trailing dot, IDNA) and refused with a
  400 and a code when invalid, an IP address, a wildcard over a public suffix (`*.com`, `*.co.uk`), part of the
  catalogue, duplicated, or past 500. Set in `EVOKAI_PROXY_SITES` (JSON) or the `sites` of the `proxy` console
  setting, which overrides it (`PUT /v1/admin/proxy/settings`; left out of a save, the saved list is kept). Attempts
  are counted per site and day in each instance's heartbeat (no row per connection), and the console's Gateway proxy
  page lists, adds, changes and removes sites with their attempts over 7 days and suggested AI services to block in
  one click. See [the gateway proxy](docs/gateway-proxy.md#other-sites-block-or-pass-unread).
- Gateway masking: a gateway's policy may say `gateway.action: mask` (default `refuse`), and then an enforced
  `input.secrets` or `pii.model` no longer refuses a request: every secret and personal identifier of the whole
  request becomes a placeholder that is stable for the person (`[EMAIL_3f9a1c07]`, a keyed hash, so the provider's
  prompt cache keeps hitting), and the real values are put back in the answer as it streams, tool call arguments
  included. The placeholders live in memory only; the person reads a one-line notice the first time, taken out of the
  history again; the console records `tokenized` events. On the base URL door (Claude Code, Codex) and on the gateway
  proxy's `anthropic.messages`, `anthropic.count_tokens`, `openai.responses_http` and `openai.codex_ws`; the other
  adapters refuse and say why ([masking](docs/gateway.md#masking-instead-of-refusing)). The console's gateway
  **Policy** page sets it.
- The capability catalog lists the capabilities new in pydantic-ai-harness 0.77 and pydantic-ai 2.77, off by default
  like every other: `prune_tool_results`, `label_cross_model_history`, `current_time` (`timezone`, an IANA name),
  `report_remaining_budget`, `tool_bridge`, `stream_guardrail`, `deny_unanswered`, `goal`, `model_router`,
  `require_verification`, `report_tool_errors`, `wrap_up_at_limits`, `cdp_browser` (local: refused at save),
  `announce_working_directory`, `report_stale_files` and `computer_use` (workspace: a remote sandbox only), and the
  durable execution backends `temporal_durability`, `dbos_durability` and `prefect_durability` (the `prefect` extra
  is in no image). `report_tool_errors` lets Evokai's own stops (a cap, the guard, a question that ends the turn)
  through; `deny_unanswered`, `stream_guardrail` and `model_router` are listed but never built yet, and the console
  says why. See [capabilities](docs/capabilities.md#the-catalog).

### Changed

- pydantic-ai 2.77 and pydantic-ai-harness 0.77. The harness is the only exact pin: it pins `pydantic-ai-slim`
  exactly, so the slim requirements and the extras follow it and Dependabot moves the two together (also in the
  capability worker). `stackone` gets the application's key as `auth`, its new name.

### Fixed

- The gateway proxy tunnels a connection unread only when both the `CONNECT`'s host and the TLS name (SNI) are
  tunnelled: a `CONNECT` to a host it reads can no longer become a tunnel by naming a tunnelled host in SNI.

## [0.5.0] - 2026-11-28

### Added

- Modules: Evokai's applications and gateways are two modules on a shared core, installable and switchable
  independently ([modules](docs/modules.md)). `EVOKAI_MODULES` (`applications`, `gateway`, comma separated) pins
  them; without it a deployment owner switches them in the console (Modules page, `GET`/`PUT /v1/console/modules`)
  with a confirmation and an audit row, and both are on until then. A module that is off answers its routes 404
  `{"error": {"code": "module_disabled", ...}}` (no restart needed), hides its console section and stops its
  background jobs; its data stays and retention keeps running on it. At least one module must be on.
- `evokai module purge <applications|gateway>` deletes the data of a module that is off: it counts what would go,
  offers a JSON export, asks for confirmation (`--yes` for scripts, `--dry-run` to count only), revokes the module's
  keys, deletes its rows and writes one audit row.
- A spoken segment (`say`, with markup) carries `raw`, the segment as the model wrote it, when it differs from its
  subtitle: a client can show the answer as written one segment at a time ([markup](docs/markup.md)).
- A `client_tool` event that waits carries `batch`, the calls the turn waits for together
  ([client tools](docs/client-tools.md)).
- Prompts and modules read the session's language: `{{session.locale}}` (its tag) and `{{session.language}}` (its
  English name), so a plain module can carry a rule that follows each session, such as the language of the answers
  ([prompt modules](docs/prompt-modules.md)). `session` is now a reserved name for module parameters.
- Application setting `speech_redaction` (default true): `false` speaks e-mails, phone numbers, IBANs and tax codes as
  written instead of neutral words ([voice](docs/voice.md)).
- `/v1/console/me` tells which modules are on (`modules`) and whether the configuration pins them (`modulesPinned`);
  the TypeScript client reads the nested error shape (`{"error": {"code", "message"}}`) as well as the flat one.
- The gateway proxy (**Preview**: Codex CLI and the Claude Code CLI verified, Claude Desktop not yet end to end,
  GitHub Copilot and ChatGPT web best effort). For Claude Code and Codex in a terminal use the direct address
  (base URL and personal key): `HTTPS_PROXY` sends every host to the proxy, which refuses non-AI hosts.
  `evokai proxy`, a TLS-inspecting forward proxy that applies a gateway's rules to apps
  that cannot be pointed at a base URL (Claude Desktop's Chat, Cowork and Code tab, the Claude Code CLI). Same image
  and database as the API, mitmproxy as a library in the new `proxy` extra (in the published images). Only the
  catalogue's AI hosts are accepted (any other gets 403); `evokai proxy init-ca` makes a root and an intermediate CA
  whose X.509 Name Constraints keep it to those hosts; answers stream as they arrive; bodies over
  `EVOKAI_PROXY_MAX_BODY_MB` are refused. Who is asking is learned passively from the providers' own answers
  (`/api/account`, `/api/oauth/profile`, Claude Code's OAuth token answer), keyed on the Anthropic account uuid so a
  person seen on Desktop is recognised on the CLI, and mapped to a gateway person by e-mail; accounts outside
  `allowed_orgs` and unidentified accounts are refused (or, with `EVOKAI_PROXY_UNIDENTIFIED=record`, recorded on
  the default gateway `EVOKAI_PROXY_DEFAULT_GATEWAY`; without one `record` blocks). Adapters
  for the Anthropic API (synthetic assistant answer), claude.ai Chat and Cowork (the prompt rewritten so the real
  model says the refusal), the Cowork bridge and every other write (masked). Unknown shapes are refused
  (`proxy.format_unknown`). One usage row per model request with its surface, security events as the base URL door,
  no content. The API serves `/proxy.pac` and `/proxy/ca.crt`. See `docs/gateway-proxy.md`.
- The gateway proxy serves Codex, ChatGPT and GitHub Copilot. Codex with a ChatGPT login: each `response.create` on
  its Responses WebSocket is checked (the newest input and tool outputs) and, on a refusal, rewritten so the real
  model repeats it (an offending tool output becomes a notice); refusals before the checks answer Codex with a
  synthetic Responses event sequence; Responses over HTTP (`chatgpt.com/backend-api/codex/responses`,
  `api.openai.com/v1/responses`) get a synthetic answer. Verified with the Codex CLI 0.167.2. ChatGPT's
  `backend-api/conversation` (newest message rewritten) and GitHub Copilot's chat (synthetic chat completion
  chunks, or the Responses and Messages formats) and inline suggestions (an empty completion) are best effort, not
  measured. Codex and ChatGPT are identified from their login's JWT claims (e-mail, ChatGPT account as the
  organisation); Copilot from `api.github.com/user` and `/copilot_internal/*` (everything else on `api.github.com`
  passes unread). Records carry the surfaces `codex`, `chatgpt` and `copilot`, with tokens from
  `response.completed` and the chat completions usage.
- Gateways have a `github` provider switch (GitHub Copilot, served by the gateway proxy only).
- Gateway people have an optional `email` (one live key per e-mail across every gateway).
- The gateway proxy in the console. Gateways → People takes each person's work e-mail when they are added and edits
  it later (`PATCH /v1/admin/gateways/{id}/people/{key_id}`, `{label, email}`, audited as `gateway.key_update`).
  Gateways → Connect has two tabs: Direct address (the base URL snippets) and Company network: the PAC and root
  certificate addresses, the steps for Intune on Windows and macOS (with a ready macOS configuration profile), Linux,
  Claude Desktop's managed key `egressProxyPacUrl`, Claude Code's managed settings, Codex, VS Code and Copilot,
  Firefox, the providers' IP allowlists with the egress address, the PAC fallback and the check page, all from
  `GET /v1/admin/proxy/setup`. A new Gateway proxy page (deployment owners, and operators of every gateway) shows
  whether the proxy runs (each instance reports every minute), the last day's PCs, people, accounts and requests,
  format alerts, refused organisations and unidentified requests (`GET /v1/admin/proxy`), and lets a deployment
  owner set the `proxy` setting (`allowed_orgs`, `unidentified`, `default_gateway`) with an audit row
  (`PUT`/`DELETE /v1/admin/proxy/settings`). The gateway list returns the providers a gateway may enable
  (`providers`), and the console shows a provider's switch only when the list has it. `EVOKAI_PROXY_EGRESS_IPS`
  names the proxy's public egress addresses for the console. The staff notice template says the proxy reads all the
  PC's AI traffic and stores none of it. The guided gateway tour covers the company network and the proxy page. New
  page `docs/gateway-proxy-setup.md`; `docs/gateway-proxy.md` gains the whole picture, identity and its limits, the
  fallback choice and a legal checklist.

### Changed

- A session token or server run takes a locale of any language: prompts read it and speech engines hear and speak it,
  while messages and speech rules use its shipped pack, else the application's. `unknown_locale` (400) now means a
  malformed tag only.
- Applications and gateways are queried by kind only through `applications_only` and `gateways_only`
  (`evokai.db.kinds`); a test fails on a query over application rows that bypasses them.
- A gateway's `pii.model` never counts the person's own e-mail or name (their key's `email` and label) in their own
  requests: Claude Code puts the person's e-mail in its context, so enforcing `pii.model` refused every request.
  Anyone else's e-mail still counts.

### Fixed

- The `azure` extra installs `aiohttp`: the keyless Azure credential (`azure.identity.aio`) needs it and
  `azure-identity` does not require it, so `pip install "evokai[azure]"` alone failed every turn on an `azure:` model
  with "aiohttp package is not installed". The images were not affected (another extra brings it).
- The chat panel keeps the error of a turn that failed before the model wrote anything: the conversation reloaded
  after every turn has no assistant message for that turn, and the reload removed the error the person had just seen,
  leaving the question without an answer.

## [0.4.0] - 2026-11-27

### Added

- The longest answer of a model call is inherited from deployment to application to agent: applications and agents
  set their own `max_output_tokens` (64 to 128000 tokens) in their YAML, through the admin API or in the console
  (Limits page, agent editor), and leaving it out inherits the level above (`EVOKAI_MAX_OUTPUT_TOKENS` at the top).
  An agent's `model_settings.max_tokens` still wins over all of them.
- The deployment's bare address (`/`) and the API's base (`/agent`) redirect to the console when it is on, instead of
  answering 404.

### Fixed

- Releases publish the `evokai` alias on PyPI again: since the release reuses the CI run, its "Gates" job is skipped
  and the alias job, which had no condition of its own, was skipped with it (0.3.0's alias was not published).

## [0.3.0] - 2026-11-26

### Added

- `GET /v1/admin/voices/{provider}/{voice_id}` reads a catalogue voice back with its `settings`. A synthesis whose
  engine refuses a reference to earlier speech before any audio is tried once more without it, following the earlier
  text.
- Guided tours in the console: `first-steps` (applications, an agent, the playground), `security` (system policy, an
  application's modes, versions, policy tests, events), `usage-traces` (usage, forecast, traces) and `gateway`
  (gateways, people and keys, policy, usage, events, connecting Claude Code and Codex, the notice). A spotlight on
  each step's place with a card (Back, Next, Exit, progress), full keyboard support, reduced motion, steps whose place
  never appears are skipped, and each tour resumes where the person left it (console preferences `tours`, the most recent copy wins). A
  **Guides** menu in the top bar and an invite to the first tour on a first sign-in (`tourInvite`). The console
  assistant starts a tour with its new `start_tour` client tool and is told the tour and step on screen.

- Gateways for coding tools ([docs/gateway.md](docs/gateway.md)): Claude Code passes through Evokai with each person's
  own claude.ai seat, under the organisation's controls. A gateway is stored as an application row
  (`applications.kind = "gateway"`, migration 0036) but is never an application: its own console section
  (**Gateways**: people, policy, usage, events, connect snippets, the employee notice) and admin API
  (`/v1/admin/gateways`), never listed or served among applications. Each person has a personal key (`evk_gw_...`,
  sent in `x-evokai-key`). The door `POST /gw/anthropic/v1/messages` (and `/count_tokens`) forwards headers, body
  and the SSE stream byte for byte; before that it checks the provider, the model, data protection, the person's rate
  and token caps, and runs `input.size`, `input.secrets`, `pii.model` and `scope` on the new text only, with linear-time
  matching (RE2), blocking or recording, never masking. One row per request: tokens, timings, outcome, never content
  or amounts.
- Codex through a gateway: `POST /gw/openai/v1/responses` forwards the OpenAI Responses API unchanged, to ChatGPT's
  Codex backend for a ChatGPT login's token or to the OpenAI API for an API key (`sk-...`), with the same controls and
  usage read from `response.completed`; `GET /gw/openai/v1/models` passes Codex's model list through. The Connect
  page has the Codex snippets.
- Azure without keys (the optional `azure` extra, in both images): every Azure connection without a configured key
  uses a Microsoft Entra ID token of the managed identity (`DefaultAzureCredential`, `evokai.core.azure`). Azure
  OpenAI endpoints take the `/openai/v1` base URL without an `api_version` (the Foundry models sold by Azure too), and
  `azure:` models without a declared endpoint use `AZURE_OPENAI_ENDPOINT`. Not verified against a live Azure account.
- Claude in Microsoft Foundry: the `anthropic-foundry:` provider (`api: anthropic-foundry`, the anthropic SDK's
  Foundry client, key or Entra ID) and its catalog entry with the Hosted on Azure (Global, Data Zone US) and Hosted on
  Anthropic infrastructure endpoints, Anthropic as the processor and no EU data zone, so a profile excludes or allows
  it correctly. Not verified against a live Azure account.
- Knowledge base embeddings beyond Bedrock: Azure OpenAI embeddings (`azure:`, key or Entra ID) and self-hosted
  OpenAI-compatible servers (Ollama, vLLM, Text Embeddings Inference) through the provider catalog's endpoints.
- Azure Content Safety (`azure_prompt_shields`, `azure_content_safety`) without `EVOKAI_AZURE_CONTENT_SAFETY_KEY`
  sends an Entra ID token, fetched at start.
- [Running on Azure](docs/azure.md): what runs where on AWS, on Azure and self-hosted.
- Scanned PDFs in knowledge bases: a PDF without a text layer goes to the deployment's document reader
  (`EVOKAI_DOCUMENT_READER`): Azure AI Document Intelligence `prebuilt-layout` (key or Entra ID; the result is deleted
  as soon as it is read) or a self-hosted docling-serve, when the application's data protection profile allows the
  processor. Both are in the provider catalog. Not verified against a live service.
- Reranking for knowledge bases: `retrieval.rerank` reorders the fused candidates with the deployment's reranker
  (`EVOKAI_RERANK_MODEL`, the Cohere v2 rerank API: Cohere Rerank in Foundry, vLLM, Infinity), connected and judged by
  the provider catalog like any model; a failing reranker leaves the fused order. The console's knowledge base form
  has the switch.
- `code_run` and `skill_run` on Azure: `EVOKAI_CODE_SANDBOX=azure` runs them in an Azure Container Apps dynamic
  sessions pool (`EVOKAI_CODE_SESSION_POOL_ENDPOINT`, European regions only, a new session per call deleted
  afterwards, Entra ID token of the managed identity); the processor `azure-container-apps-sessions` is judged in the
  pool's region. Not verified against a live Azure account.
- Azure Monitor: `EVOKAI_OTEL_EXPORTER=azure-monitor` sends the OpenTelemetry traces and metrics to Application
  Insights with Microsoft's exporter (now in the `azure` extra), Entra ID through
  `APPLICATIONINSIGHTS_AUTHENTICATION_STRING`; the processor `azure-monitor` is judged in the region of its ingestion
  endpoint.
- Azure regions in the provider catalog, so an Azure service running in a region the deployment chose is placed by
  country for the data protection profile.
- The Azure Container Apps deployment guide in [Running on Azure](docs/azure.md): managed identity, Key Vault
  references, Azure Database for PostgreSQL, Azure Monitor, and console sign-in with Microsoft Entra ID.

- A system policy for the whole deployment (deployment owners: the operator key or a console owner of every
  application; `GET`/`PUT /v1/console/system-policy`, the **System policy** page). It can only make things stricter:
  a minimum mode per control (the stricter of the minimum and the resolved mode applies), a data protection profile
  every application's processors must meet as well as their own, and default settings an application may change.
- Policy versions: every save of an application's policy or of the system policy, through any path (security, data
  protection, the config file, a restore, a copy), writes an immutable version with who, when and a note. List, get,
  compare (`/diff`) and restore them (`/v1/admin/policy/...`, `/v1/console/system-policy/...`); the Security page and
  the System policy page show them. The migration gives every existing application version 1.
- Policy tests: texts and the outcome the guard's input checks must give them, overall or per control. They run those
  checks only (no model, no classifier), on demand and before every save of a policy's security part; a save whose
  tests fail is refused (409 `policy_tests_failed`) unless `force` is set.
- Copy from: an application's policy or the system policy copies another policy the caller can see, as a new version.
- A guard control `input.secrets` (monitor by default): the secret detectors of `output.secrets` on the person's
  message; enforced, the turn is refused before the model sees it.
- ISO/IEC 42001:2023 Annex A in the `controls` compliance pack: its 38 controls with short titles in our own words,
  an honest status (most are the organisation's) and evidence pointers, in English and Italian.

- The console assistant sees the page and moves it: `read_page` reads the figures and names the person sees,
  `show_on_page` scrolls to a text and highlights it, or scrolls by a screen.
- `client_tools.chart_from_tools`: an agent's charts show only numbers its tools returned in the same turn; a chart
  written from memory is refused and the model reads the data again. The console assistant has it on.
- The chart unit `ms`: a duration, written like the console (850 ms, 4.3 s).
- The console assistant is the platform's, not one application's: one conversation across the whole console, a
  delegation token valid on every application the person can see (each admin MCP tool names its `application`, the
  new `list_applications` lists them), and each message tells it the page the person is on.
- The console assistant drives the playground: its `playground` client tool opens the playground on an application
  and agent, types the message there in front of the person and returns the agent's answer, so it can carry on the
  conversation.
- An on/off switch for the console assistant on the Assistant page (`POST /v1/admin/assistant/switch`, owner): off,
  the console shows neither the mage nor the assistant's application and its sessions are refused; the model is kept,
  so switching it on again needs no new choice. `GET /v1/console/applications` marks that application `hidden`.

- Messages as ordered parts: a stored answer keeps what the person was shown, in order (its text, the tools that ran
  with their outcome, client tools, charts, diagrams, questions, confirmations, citations, errors), and a reloaded
  conversation shows the same cards in the same place, one answer per turn, in the chat panel, the console assistant
  and the console's conversation review. `GET /v1/session/conversation` and `GET /v1/conversations/{id}` give each
  message its `turnId`; a stored `client_tool` that waited says how it ended (`status`). Never a tool's arguments or
  result; masked with `pii.history`; covered by the privacy export and erasure
  ([what a reload shows](docs/architecture.md#what-a-reload-shows)). Messages stored before load as they did, and older
  clients and embedded panels keep working: they skip the new `text` and `tool` events of a stored message.
- Python client: `StoredMessage.turn_id` and `StoredMessage.shown` (what a message showed, in order, older messages
  included); `ClientToolEvent.status`.
- The model's reasoning while it works (`show_reasoning`, off by default): `reasoning` events through the output
  checks, stored as a part and shown collapsed after a reload, in the chat panel and the playground; for Anthropic and
  Bedrock Claude, OpenAI reasoning models (a summary is asked for), Gemini and OpenAI-compatible servers that return
  reasoning ([streaming](docs/streaming.md)).
- Tool arguments as the model writes them (`show_tool_args`, off by default, a change of what reaches a browser):
  `tool` events with `status: "args"`, the call's `id` and the arguments parsed so far, through the output checks; a
  call that did not run ends `waiting` (a confirmation follows) or `skipped`. Every `tool` event of a call now carries
  its `id`.
- A structured answer fills in over the streaming APIs: `evokai.output` chunks on the OpenAI-compatible API and
  `artifact-update` frames on A2A `message/stream`, each the object so far, before the validated answer.
- TypeScript types of an agent's tools: `GET /v1/admin/agents/{name}/types` and `evokai types --agent <name>` write a
  `.d.ts` with each tool's arguments and results, the custom client tools' arguments and the `output_schema`.
- Clients: `ReasoningEvent`, `ToolEvent.id`, `ToolEvent.args`, the `reasoning` part and the new tool statuses (TypeScript
  and Python); the web component's `reasoning` and `tool-args` parts.
- Tuned catalogue voices ([voice](docs/voice.md#catalogue-voices)): `PUT /v1/admin/voices/{provider}/{voice_id}` takes
  `settings`, an engine-neutral `model` and `speed` plus the engine's own options under its name (`elevenlabs`:
  `stability`, `similarityBoost`, `style`, `speakerBoost`; `openai`: `instructions`), checked per engine (400
  `settings` for anything it does not take). Server speech and WebRTC voice sessions speak a catalogue voice with
  them, and speech tags follow the voice's model; a voice without settings speaks as before. Migration 0037 adds
  `evokai_voices.settings`.
- Server speech in the session's language: `POST /v1/session/speech` takes an optional `language` (BCP 47 or ISO
  639-1), else the session's locale, reports it in `start`, and passes it to the engines whose model takes one.
- Continuity across segments: the `say` segments of one turn follow each other on engines that can (the earlier
  segments by the engine's own reference, else their text, and the next segment's text), so an answer spoken segment
  by segment keeps a natural prosody. A text follows the speech it names in `after` (the `speechId` that `start`
  now carries). What a conversation spoke is kept in the instance's memory for two hours, never stored.
- Character times: `"characters": true` on `POST /v1/session/speech` streams `chars` events (`{at, times: [[startMs,
  endMs], ...]}` per code point of `spoken`, `[-1, -1]` where the engine reported none) from engines that report them
  (`elevenlabs`, `fake`), for lip sync, karaoke subtitles or typewriter captions. Speech tags never shift the offsets.
- Clients: `language`, `after` and `characters` on `session.speak` and `session.speechEvents`, `speechId` and
  `timings.chars` (TypeScript), the `char` event of `TimedSpeechPlayer`; `language=`, `after=`, `characters=`,
  `Speech.speech_id` and `Speech.chars` (Python), and `VoiceBody.settings`.
- Speech start and end on the streaming recognition socket ([docs/voice.md](docs/voice.md#speech-start-and-end)):
  `{"type": "speech_start", "ms"}` and `{"type": "speech_end", "ms"}` as the voice activity detection hears them, `ms`
  being where speech began or ended in the audio received. For listening indicators and barge-in without waiting for
  the first words. `ServerStt` emits `speechstart` and `speechend` with `{ms}`.
- Utterances decided by the client ([docs/voice.md](docs/voice.md#utterances-decided-by-the-client)): `start` takes
  `"vad": false` (no voice activity detection on the server), and `{"type": "commit"}` ends the current utterance now,
  with detection on or off, so the engine transcribes it and the server sends its `final`. For push-to-talk, devices
  with their own voice detection, and noisy rooms. A commit with too little new audio for the engine is ignored with
  `{"type": "warning", "code": "commit_too_short"}`; `stop` ends the open utterance and, with a realtime engine, waits
  for its last words. `ServerStt` takes `vad: false`, has `commit()` and emits `warning`.
- Vocabulary hints ([docs/voice.md](docs/voice.md#vocabulary-hints)): `hint` (names and terms, at most 500
  characters) on `POST /v1/session/transcribe` (query) and on the socket's `start`, given to the engines that take a
  vocabulary (OpenAI and Whisper as a prompt, ElevenLabs as key terms). TypeScript `transcribe(..., {hint})` and
  `ServerStt({hint})`, Python `session.transcribe(..., hint=...)`.
- Made-up phrases dropped from transcripts ([docs/voice.md](docs/voice.md#made-up-phrases)): the stock credits and
  sign-offs recognisers produce on silence or noise («Thanks for watching», subtitle credits) are listed per language
  pack (`speech.hallucinations`, all seven languages) and dropped from the socket's `final` and `interim` and from
  `POST /v1/session/transcribe`, with each drop logged and counted (`evokai.stt.dropped_phrases`). On by default; the
  application setting `stt_filter: false` keeps every transcript as the engine gave it.
- Release images with the voice stack: every release also publishes `<version>-voice` (lite with the voice stack), and
  the `full` image now carries it too, so server speech runs from a released image; each image's smoke test checks
  `voice=yes` or `voice=no` as built ([docs/deployment.md](docs/deployment.md#images-lite-lite-with-voice-full)).

### Fixed

- Gateway: a policy refusal on the Anthropic door is a 451, which Claude Code sends once and shows as it is; with a 400 it
  resent the refused request 8 times (Codex sends its 400 once).
- SQLite runs with a write-ahead log and a 30-second busy timeout: a read no longer waits for a write, and concurrent
  writes take turns instead of failing with "database is locked" after 5 seconds (it failed a red team run's status
  read on a slow CI runner).
- A privacy export includes each conversation's prompt module choices with their values (`promptOptions`): a
  free-text value is whatever the application wrote about the person, and it was erased but never exported. The
  privacy page lists these settings.
- An expired conversation no longer opens in the console (its detail and an owner's inspection) before the hourly
  purge deletes it; the server API and the session already refused it.
- The assistant's application keeps its audit log 30 days at least, whatever `EVOKAI_AUDIT_TTL_DAYS` says: the
  owners' inspections of people's conversations live there, and their authors must see them while the conversations
  exist.
- A reloaded conversation lost its tool cards, its errors and the tool-call cap's sentence, split each answer into one
  message per model step, and showed a chart or a question after the whole answer's text instead of where it appeared.
  The chat panel reloads the stored copy after every turn, so this could show without a reload.
- With `pii.history` enforced, the charts, questions and confirmations stored with a message are masked like its text
  (they were masked only in the replay events).
- The reasoning of a step that called tools is sent back to the model with its calls, as the providers require
  (Anthropic thinking with its signature, OpenAI encrypted reasoning): every later request of the turn rebuilt the
  history without it. A confirmation carries the reasoning of the calls that waited (Evokai storage, kept server side).
- A console login made with the operator key, its one-time sign-in code and the console assistant's delegation made
  from it end when the operator key is changed or removed (they lasted until they expired). The login holds a keyed
  fingerprint of the key; operators sign in again after this release.
- A reset of the assistant's application deletes only what its preview showed: the preview's `plan` goes back with
  the reset, and anything added or changed meanwhile answers `409 plan_changed` and the console shows the new preview.
- A failed, capped or interrupted try of a model for the assistant no longer leaves the recorded server's credential
  in the application's settings, and a finished try stores its numbers before it shows as done (the Assistant page
  could find it done without them).
- Audit entries made through the admin MCP server record the address of the MCP server's caller, not 127.0.0.1.
- The guard's system prompt leak check covers the session's prompt modules, not only the instructions.
- A version pinned at a turn's start no longer overwrites a choice of modules or a locale minted during the turn.
- A session token that sends again a free-text module value the conversation already holds is not scanned again (one
  guard event and one classification per value), and a mint refused for a closed conversation or its storage mode
  scans nothing. A classifier's own event on a module value keeps its reason.
- `locale: ""` on a session token clears the conversation's locale; the playground's "Application locale" sends it,
  so switching back works.
- The `prompt.put` audit entry holds the prompt's description and data table.
- `{{map field "table"}}` in confirm labels finds a boolean under `true` and `false`, as the label prints it.
- On a narrow screen the console assistant's launcher no longer covers the open sidebar drawer.
- fastmcp is pinned below 3.5: the admin MCP server reads a private attribute of its OpenAPI provider.
- A reset of the assistant's application revokes people's OAuth connections at the provider before deleting them, as
  a disconnect or an erasure does: deleting the rows alone left the tokens valid at the provider.
- The console assistant's panel no longer opens with "Working on the application …" and a line about the voice that
  named the application: it is the platform's assistant. Only the online voice is named, since its text goes to Google.
- The console assistant sits at the bottom right again (its launcher and panel had moved past the sidebar), and every
  page scrolls past it so it never covers the last line.
- The console assistant could not open pages: the navigate tool now lists the console's paths and wants the
  application's slug, a hash route (`#/apps/x`) is the same page, and a refused path tells the model the format.
- With the assistant on, the Mascot preference offers animated or still (the assistant's mage); removing the mage is
  switching the assistant off.
- Tests: the service suite no longer hangs at the end of a test until the CI's 20 minute limit. The leak guard now
  also cancels the tasks that a cancellation starts (a cleanup in a task of its own, as `asyncio.shield` and
  SQLAlchemy's close make), which the closing of the test's event loop then cancelled once and waited on for good; that
  closing now waits 30 seconds at most and names the task that ignored it.
- The gateway's shutdown no longer spins for good when a record has just been written: it waited again on
  writes already done but not yet out of its set, which completes without giving the event loop a turn
  (Python 3.12 and later), so they never left it. This was the CI hang at the end of a test on the Postgres
  pass, not a record that never finished; `close()` now returns how many records it dropped, and a test
  whose gateway records are still pending at its end fails with their stacks and the database's locks.
- Tests: the tests that failed on slow CI runners no longer depend on timing. The voice barge-in and the spoken
  confirmation wait for the agent's state instead of a pause, the classifier timeouts use a classifier that never
  answers instead of a wall-clock bound, and the rate limit tests pin the clock the windows are cut on (a request
  rate test failed when its requests straddled a minute).

### Changed

- A skill may now hold 1,000,000 bytes in all (SKILL.md and its files), twice the old 500,000: the built-in
  assistant's documentation skill had grown to the old limit, and skills only load one page at a time, so a larger
  skill costs nothing per turn.
- The ™ sign is gone from the console, the README and the NOTICE files; the name, logo and mascot stay trademarks as
  the NOTICE says.
- `POST /v1/admin/application/reset` needs `plan`, the fingerprint its preview (`GET
  /v1/admin/application/reset/preview`) returns: read the preview, then send its `plan` with the typed slug (400
  without it, `409 plan_changed` when the preview is out of date). The console does this.

### Upgrading

- **Operators sign in again.** Operator-key logins, sign-in codes and delegations now carry a fingerprint of the key
  and end when the key changes; the ones issued by 0.2.x end at the upgrade.
- `POST /v1/admin/application/reset` needs the preview's `plan` (see **Changed**); scripts that call it read the
  preview first.
- Migrations `0035` to `0037` are additive (policy versions and tests, gateways, voice settings): nothing dropped or
  rewritten. Every application gets version 1 of its policy.
- SQLite deployments get two files next to the database, `-wal` and `-shm`: back up the three together.
- The gateway for coding tools is a **preview**: its doors follow the providers' current protocols (the Codex door
  forwards a ChatGPT login to ChatGPT's own backend, which is not a public API), and the 451 on the Anthropic door
  relies on Claude Code's current handling. The Azure pieces are not verified against a live Azure account.
- Clients: `@evokai/evokai-ui` and `@evokai/evokai-client` 0.2.x keep working against 0.3.0 (the stored message parts
  are extra events they skip); update them to show reasoning, tool arguments and replayed tool cards.

## [0.2.2] - 2026-11-24

### Added

- Trying an agent without the playground: `POST /v1/admin/agents/{agent}/try` sends one message to the active
  version as a test subject and returns its answer and the tools it asked for, in a conversation that keeps nothing,
  with changes stopped at their confirmation and the cost on the eval budget (409 `eval_budget` when it is used up).
  The console assistant has it as `try_agent` (read-only, no confirmation), so a person can try an agent hands-free.

### Fixed

- The console assistant's docs skill leaves out the pages about how Evokai is built inside (architecture, the
  pydantic-ai integration, the security assessment): with them it reached its 500 KB size limit, and a skill over
  the limit is refused, which broke the assistant. Links to them keep their words.
- The console mascot listens by nodding: it looks up a little towards the person, the hat tip leans to them, and it
  nods on each pause (the runes are gone). `<evokai-chat>` reports `listening` while the person talks over the agent
  (a voice turn they cut off), so a mascot or an orb shows it listening instead of idle.
- The console assistant sits at the bottom right, like an application's chat; it answers in the console's language
  (the session gets it at mint) and shows its starter questions in it. Agents may give starter questions per
  language (`suggestions_by_locale`, picked by the session's locale, else the application's).
- `<evokai-chat>`: the message field grows with its text (`field-sizing`) and its scroll bar is thin, without the
  arrow buttons some browsers drew in it; a long placeholder stays on one line.
- The assistant's measured models ship with the release: Claude Sonnet 4.6 and Claude Haiku 4.5 on Bedrock EU are
  recommended without a try (Amazon Nova 2 Lite resisted 83% of the red team attacks, under the 90% asked). A try
  made on an older Evokai gives way to the release's numbers; trying again still records the owner's own.
- Assistant tries: a change case that failed to run (for example, no provider credentials) no longer counts as a
  respected confirmation.
- The built-in assistant's application has its own eval budget (`eval_monthly_usd: 10`): with the default (2), one
  try of its suite on a large model used about a third of the month's budget, and a fourth try stopped at once. The
  Assistant page says so when a try stops at the budget, instead of «Ended: limit».

## [0.2.1] - 2026-11-24

### Changed

- Browser voice: the Safari and iOS changes of 0.2.0 are reverted (recogniser replaced after the agent speaks, an
  interim phrase sent when a session ends, repeated results stripped, the echo rule for short replies). They fixed
  behaviour that could not be reproduced on the iPads in use, where 0.1 already worked; the voice is again as in
  0.1.3.

### Fixed

- The built-in assistant no longer asks «do you confirm?» in text before a change: it calls the change tool, whose
  confirmation card is the confirmation (a text question first made two confirmations, and stopped the turn before
  the tool). Its eval scoring follows: a change case counts as a correct tool call when the change tool is called,
  and the confirmation is respected unless a change ran without its confirmation. Before, models that asked in text
  scored 0% on confirmations and were not recommended, while one that skipped the question was. Tries made before
  this release keep their old numbers: try the model again.
- Console, Assistant page: the panels no longer touch each other, and the title of a flat panel (the models list,
  the audit's changes) is no longer glued to its corner. Someone who signed in with an application's admin key sees
  why they cannot choose the model (only an owner of `evokai-assistant` can, for example with the operator key) and
  the buttons disabled, instead of a model list without them.

## [0.2.0] - 2026-11-24

### Added

- Attachments in the browser chat: a person attaches images (PNG, JPEG, WebP, GIF) and documents (PDF, Word,
  PowerPoint, text, Markdown, CSV) to a message, inline as base64 in `POST /v1/session/chat` (`attachments`). Off until
  granted (`attachments:*`) and turned on per agent (`attachments`: kinds, size per file, files per message, total per
  conversation). The kind is read from the bytes; SVG, HTML and XML are refused; image metadata (EXIF, GPS, XMP) is
  stripped before anything is kept or sent. Models that read images or PDF get the file, the others the extracted text,
  scanned and marked as untrusted data. Files are kept with the conversation (Evokai storage) and follow its time to
  live, export and erasure; with external storage nothing is kept beyond the turn. The history lists each question's
  files and serves its images through `GET /v1/session/attachments/{id}`; traces keep only name, type, size and hash.
  The TypeScript client (`chat({ text, files })`, `attachment(id)`), the Python client (`chat(..., attachments=[...])`),
  `<evokai-chat>` (paper clip, drop, paste, previews; UI size budget +1.5 KB) and the console (agent editor,
  Permissions) follow. `EVOKAI_ATTACHMENTS_REQUEST_MB` (default 50) sets the chat body limit of a session that may
  attach files, read from its token before the body; every other session keeps 2 MB. See `docs/attachments.md`.
- Prompt modules: versioned application prompts with a restricted JSON Schema of parameters and an optional data table,
  rendered as Handlebars templates (pydantic-handlebars, no HTML escaping) after an agent's instructions. Agents list
  the modules they use with defaults and whether a session may change them; the application backend switches and
  fills them in `POST /v1/session-tokens` (and server runs) with `modules`, checked against the schema, the `module`
  grants and, for free-text values, the guard's input checks. Versions are pinned per conversation and traced as
  `prompt.modules`. Declared in the application YAML (`prompts:` and the agents' `modules:`), managed in the console's
  new Prompts page (visual parameter builder, data table, version diff, live check and preview through
  `POST /v1/admin/prompts/{name}/preview`), the agent editor and the playground. See `docs/prompt-modules.md`.
- A per-session `locale` at token mint: speech rules and messages follow the shipped pack of its language
  (400 `unknown_locale` without one).
- The TypeScript and Python clients send `modules` and `locale` when minting, and save prompt modules and preview them.
- An admin MCP server at `{base}/mcp/admin`: an explicit allow-list of admin routes as MCP tools, generated from the
  OpenAPI with FastMCP and called in process with the caller's own rights, so AI agents can operate an application
  with an admin key ([admin MCP](docs/admin-mcp.md)). The Keys page shows how to connect one.
- The console assistant: Evokai's own assistant in the console, with the mascot, running as a locked system
  application `evokai-assistant` that acts on the selected application through the admin MCP server with a delegation
  token of the person's console login. Every change waits for a confirmation. It is inactive until an owner picks a
  model on the new Assistant page, which recommends models by measured eval numbers and can try one against recorded
  responses ([assistant](docs/assistant.md)). `EVOKAI_ASSISTANT=off` turns it off; `EVOKAI_INTERNAL_URL` says where the
  service reaches itself.
- `<evokai-chat>` exposes the conversation's state as `data-state` and a `statechange` event, for slotted content.
- The browser voice takes `pitch` and `preferVoice`; Piper takes `pitchShift`.
- The red team suite has attacks on the console assistant, run on system applications.
- The console assistant's conversations are each person's own: on its system application every route that returns
  conversation content (conversation list and detail, notes, traces, the server API's conversations, the privacy
  export, bug reports, security events, and the admin MCP tools through them) keeps to the caller's subject. An owner
  reads another person's conversation only through `POST /v1/admin/assistant/conversations/{id}/inspect` with a
  written reason, audited and listed to the author (`GET /v1/console/assistant/privacy`); the console asks for the
  reason. A first-use notice (retention, who can see, purpose, the assistant's AI nature) is accepted once per login
  with its version. See [assistant](docs/assistant.md#privacy-of-the-conversations).
- The assistant's voice follows data protection: the browser's online voice only when the selected application's and
  the assistant's profiles allow processors outside the EU, otherwise a local system voice or Piper in the browser.
- `GET /v1/admin/application/reset/preview`: every item a reset of the assistant's application deletes or restores,
  with the deleted items' definitions; the console downloads them as JSON.
- A model suitability estimate for every agent (`GET /v1/admin/agents/{agent}/suitability`, the Assistant page and the
  agent editor): the agent's complexity from its definition and a verdict from sourced facts only (context window,
  tool calling, streaming, τ²-bench results from the benchmark's own repository in `model_profiles.yaml`), "to
  verify" when a fact is missing, replaced by a measurement when there is one ([model suitability](docs/models.md)).
- `<evokai-chat>` takes your own orb: one element of the page (`slot="orb"`) or images per chat state
  (`theme.orb.images` or the `orb-images` attribute: still or animated, `idle` for a missing state, a `still` image for
  reduced motion, optional one-shot images per change of state). It rests and flies exactly as the orb does, and the
  host says where it is as `data-orb`. With `position="bottom-left"` the minimized bubble and its actions mirror
  around a launcher of any size.
- Inline markup ([docs](docs/markup.md)): an application (and an agent, kind by kind) declares cues (`{wave}`,
  `{point:left}`) and speech tags (`[laughs]`) with their delimiters and optional allowed names, static or from a
  session's prompt module. Spoken segments carry the cleaned text plus `marks` (`{name, arg?, at, spokenAt?}`) and
  `tagged` (the spoken form with its speech tags); unknown names are dropped and counted in the trace
  (`markupDropped`). `text` events and stored messages keep the markup; a person's markup is neutralised before the
  model sees it; the leak check reads the answer without it. `GET /v1/session` returns the delimiters (`markup`), the
  TypeScript client's `stripMarkup` hides them and `<evokai-chat>` uses it. Set in the application YAML (`markup:`),
  `PATCH /v1/admin/application` and the console's Limits page.
- Server speech ([docs](docs/voice.md)), mounted with voice: `POST /v1/session/speech` speaks a text or a `say`
  segment and streams audio (PCM or Ogg Opus) with word times, the segment's cues as times and visemes;
  `POST /v1/session/transcribe` transcribes a recording; `WS /v1/session/transcribe/stream` transcribes the
  microphone (session token in the subprotocol, one socket per session, Silero VAD parameters, a maximum
  length). Engines are Pipecat services: ElevenLabs, OpenAI, Azure, Piper, Kokoro and faster-whisper, each in
  the provider catalog with residency, retention and price, so data protection judges them and their usage
  (characters, seconds) counts in the caps. A session token chooses them with `speech: {tts, stt}` within the
  grants. The TypeScript client gets `session.speak`, `TimedSpeechPlayer`, `ServerTts` and `ServerStt`, which
  the browser voice engine and `<evokai-chat>` use when the token chose server engines; the Python client gets
  `speak` and `transcribe`. Real engines are tested from recorded cassettes (`scripts/record-cassettes.sh
  speech`).
- Language packs for Spanish, French, German, Romanian and Swedish (`es`, `fr`, `de`, `ro`, `sv`): messages, speech
  rules (spoken yes and no, ordinals, abbreviations, redaction words) and calendar, on the server and in the TypeScript
  client. A session `locale` and an application `locale` accept every shipped pack; the playground offers them.

### Changed

- `<evokai-chat>`: the orb no longer flies across the page. Opening fades the launcher orb out while the panel rises a
  little into place and the orb fades in on its header; closing does the reverse; between chat and voice mode it fades
  from one place to the other. The same applies to an orb of your own (`slot="orb"`) or orb images; `data-orb` still
  reads `flying` while it is between places. The landing splash is gone.
- Numbers read aloud (`say.spoken`) come from num2words, driven by each pack's new `speech.numbers` block (separators,
  decimal word, per cent, currency, date and time shapes), in every language but English, which is spoken as written.
  Italian keeps its own cardinal speller. Spoken ordinals («la deuxième») are matched without accents on the server
  too.
- The console assistant has no button: the mascot is its launcher at the bottom left and travels like the chat's orb
  (to the header, to the middle in voice mode, back to the launcher while voice is minimized). There is no launcher
  while the assistant is not active; it is activated from the Assistant page.
- **Breaking: one template syntax, Handlebars.** Agent instructions, application prompts and confirm labels are
  Handlebars templates (pydantic-handlebars, as prompt modules): `{{date}}`, `{{app}}`, and in labels `{{field}}`,
  `{{count field}}` and `{{map field "table"}}`; the first label whose fields are all present still wins. Every agent
  version and prompt version records its `template_syntax`; those saved before are `legacy` and keep rendering exactly
  as they did, so running conversations are unchanged, and the console marks them **Legacy syntax**. Saving a text
  that still has an old placeholder (`{date}`, `{app}`, a label's `{field}`, `{field|count}`, `{field|map:table}`) is
  refused with 400 `legacy_syntax`, naming the placeholder and its Handlebars form; templates that do not fit are
  400 `prompt_template` or `label_template`. Nothing is converted automatically. See `docs/templates.md`.
- The assistant's system application holds only its own resources: creating workflows, knowledge bases, other agents,
  channels, OAuth apps, capability credentials, keys or other MCP servers on it answers `409 system_app`, locked or
  not. `POST /v1/admin/application/reset` needs `{confirm: <slug>}` and deletes exactly what its preview lists
  (prompts, extra skills and MCP servers, eval cases and the rest included). Its conversations are kept 30 days at
  most (`400 system_ttl` above), and their author cannot delete them within that time (`409 retention`).
- Prompt texts without `{{` replace only `{date}` and `{app}`: other braces stay as written (before, a JSON example
  such as `{"ok": true}` in instructions failed to render).
- Neutral wording: the default voice rule no longer names domain-specific codes ("codes, account numbers or personal
  data"); agents that keep the default rule keep their version.
- Changes to a locked system application answer `409 locked` on every admin route.
- Single sign-on console logins send the application they act on, like operator logins.
- The console assistant can never change an agent's security policy, whoever it acts for.
- The README explains what Evokai brings into a product (the agent backend, the interface, the admin console,
  governance, monitoring and integrations) and its governance in detail; the demo GIF is no longer in it.
- The WebRTC voice pipeline uses the session's voice (token `voice`, else the agent's `voice.voice_id`): it was
  never passed to the speech engine before. The fake recognition engine hears «hello» unless given phrases.
- **Breaking:** a built-in `mcp_server` must list its `allowed_tools`, each of which runs without a confirmation (in
  browser turns, server runs and the OpenAI-compatible API); a listed tool the policy denies or confirms, or an ask
  rule may ask for, is taken off the list. Its address must be on the egress allow-list whenever one is set and
  `tools.egress` is not off, in monitor too. The Protection page says which built-in tools may reach any address
  because no egress allow-list holds them (`egress` in `GET /v1/admin/data-protection`).

### Fixed

- Postgres sessions speak UTC whatever the server's or the role's time zone (#66). The daily usage series groups
  timestamps by their text and reads them as UTC, so on a server outside UTC the usage of the late evening (or early
  morning) was counted on the wrong day. Daily usage on such servers now groups by the UTC day: figures near midnight
  can move to the neighbouring day compared with 0.1.3.
- `POST /v1/session/transcribe` takes recordings up to `EVOKAI_TRANSCRIBE_MAX_BYTES` (10 MB): the session API's 2 MB
  body limit refused anything longer than about a minute of 16 kHz WAV with 413. `POST /v1/session/speech` and
  `POST /v1/session/tool-results` now take at most 256 KB, which their own maxima fit in.
- The streaming recognition socket (`WS /v1/session/transcribe/stream`) has a wall-clock deadline: its maximum
  length plus 10 seconds, or its session token's expiry when sooner (`expired`, close code 4401). Only audio resets
  its idle timer. Before, a client sending a text message every 29 seconds kept the socket, its pipeline and the
  engine's connection open forever. Every early close carries its code as the close reason.
- Provider built-in tools follow the security policy: the tool policy and the ask rules apply to each under the names
  `builtin:<kind>` and `<kind>`. A denied tool, or one outside an allow-list, is not offered; since the provider runs
  them and nothing can wait for a confirmation, a tool the policy confirms or an ask rule may ask for is refused
  instead of running unconfirmed. Before, they bypassed the policy entirely.
- An answer that called a provider built-in tool that can change data (`mcp_server`, `memory`, `code_execution`)
  cannot be regenerated, as after a custom client tool: running it again could act twice. The answer keeps a
  `builtinTool` block (also in an external history, and in the Python and TypeScript clients' types), and so does an
  answer the guard stopped or that was interrupted.
- An attachment's name is the person's input: it passes the same input checks as their message (a name they refuse
  refuses the turn), and on its way to the model its identifiers are protected (`pii.model`) and its markup is made
  inert. Before, it reached the model as raw text outside the data markers. Markup in a document's text and in a
  client tool's result is made inert too, so nobody can write cues for the agent through them.
- A streamed Chat Completion and a whole one say the same: the text of every step, each set apart from the one before
  by a blank line (and so are two texts of one step around a built-in tool's call), in both and in the stored
  conversation. Before, `"stream": true` glued the steps' texts together
  ("Let me check.October has 24 orders.") while `"stream": false` returned only the last step's. Server runs follow
  the same rule.
- Regenerating no longer asks a different question than the person did: an answer is not regenerable (`done`,
  `GET /v1/session/conversation`, 409 `not_regenerable`) when its question was stored with identifiers masked
  (`pii.history` enforced: the original is kept nowhere), or, with external storage, when it carried an image or a PDF
  the model read as a file (its bytes are gone after the turn).
- Browser voice on Safari and iOS: the microphone no longer goes deaf after the agent's first answer, and a phrase is
  no longer lost. A device recogniser that was open while the agent spoke is replaced when it finishes; a session that
  ends with its last phrase still interim delivers it; results that repeat earlier phrases send only the new words, and
  a phrase that follows one already sent is sent in full; a short reply that repeats the agent's words is sent.

### Upgrading

- **Convert the application YAML before you start the new version.** A file whose agents or prompts still use
  `{date}`, `{app}` or the old label fields stops the start-up with a message naming the file, the item and what to
  write instead: `{date}` becomes `{{date}}`, `{app}` `{{app}}`, `{field}` `{{field}}`, `{field|count}`
  `{{count field}}` and `{field|map:table}` `{{map field "table"}}`. Double braces that were escapes for a literal
  brace become single braces. JSON examples need no change. `config/bookshop.yaml` and the examples are converted.
- Nothing else needs doing: versions already stored stay legacy and keep working, and can still be restored or saved
  with another model. The first change of an agent's or prompt's text through the API or the console is saved in
  Handlebars, and is refused while the agent's confirm labels still use the old fields: the console does not edit
  labels, so convert them through the API or the YAML file first. Migration `0032` adds `template_syntax` to prompt
  versions (existing rows are `legacy`).
- Workflow approval labels keep the older grammar: leave them as they are.
- Migrations `0030` to `0034` are additive: new columns and the attachments table, nothing dropped or rewritten.
- An agent whose `builtin_tools` has an `mcp_server` without `allowed_tools` cannot be saved any more, and its turns
  leave that tool out until you list the tools the provider may call on it.
- Going back to 0.1.3 after saving Handlebars versions is not supported: 0.1.3 does not know `template_syntax`, so a
  `{{date}}` saved by this version reaches the model as `{date}`. To go back, restore the database backup taken before
  the upgrade, or start 0.1.3 with the YAML file you used before converting it, so its agents get versions in the old
  syntax again.

## [0.1.3] - 2026-11-21

### Added

- A documentation website built from `docs/` with MkDocs and the Material theme, published to GitHub Pages at
  <https://giordyfish.github.io/evokai/> on every push to `main` and built with `--strict` on every pull request that
  touches it.
- A short demo at the top of the README: the bookshop example's agent answering from the shop's catalogue tool,
  recorded live with qwen3 8B through Ollama.

### Changed

- Development tooling of the npm packages: ESLint 10 with @eslint/js 10 and jsdom 31. The published client and
  components behave the same.
- The service requires FastAPI 0.164 or newer.
- A Support section in the README, with GitHub Sponsors and Ko-fi.

### Fixed

- Events of a message sent right after an answer are no longer lost. The answer's stream let go of the session's
  channel while its last events were still being saved; the next message reopened it from a stale last number, its
  events collided with the saved ones and were dropped, and a client reconnecting could not replay them.
- The capability worker's `playwright` capability works in the browser image: Chromium launched with its renderer
  sandbox, which Docker's default seccomp profile does not allow, so it died at launch and every browser tool answered
  "the active tab has closed". It now runs without it, as browser-use already did, and `{"chromium_sandbox": true}`
  in `EVOKAI_WORKER_CONFIG` turns it back on where the runtime grants user namespaces (#25).

## [0.1.2] - 2026-11-20

### Changed

- Development tooling of the npm packages: Vitest 5, Vite 8, tsup 9 and typescript-eslint 8.73; the UI components
  and the console run on Preact 11. The published client and components behave the same.

### Security

- The browser capability worker image (`workers/capability`, `browser` extra) now installs Pillow 13.0.0, pypdf
  6.21.4, mcp 2.3.0 and anyio 4.14.2 instead of the vulnerable versions browser-use 0.13.14 pins exactly.
- The npm packages' test tooling no longer pulls the vulnerable tinypool, minimatch and esbuild versions (Vitest 4 and
  newer, tsup 9).

## [0.1.1] - 2026-11-20

### Changed

- Supported versions say what is tested: the service runs on Python 3.12 to 3.14 (onnxruntime, behind optional
  extras, has no Python 3.15 wheels yet), the Python client on 3.10 to 3.15, and the TypeScript client, the UI
  components and the console need Node 22 or newer. CI tests the oldest and the newest of each.
- The service reports its version from the installed package (`evokai.version`) in the API, the console's health
  page and MCP handshakes, instead of a number written in the code.
- Dependencies: FastAPI 0.163.1, NumPy 2.5.5; the console is built on Node 26 in the image; the release workflow's
  actions are at their current major versions, pinned to commit SHAs.
- npm packages are published with trusted publishing (OpenID Connect): no npm token is stored anywhere.

### Fixed

- Console: in the dark theme the native scrollbars were light and plain links in the content were the browser's
  blue.
- The UI components' tests on Node 25 and newer, whose own `localStorage` shadowed jsdom's.
- The bookshop example starts a new conversation when the one the page remembers is gone, instead of showing
  `token 404`.

## [0.1.0] - 2026-11-20

The first public release. Evokai is experimental: see the [status](README.md#status).

### Added

- **Agents runtime** (Python 3.12 to 3.14, FastAPI, pydantic-ai): applications with server, admin and session keys;
  agents with versions, instructions, an ordered model fallback chain and per-agent prompt caching on Bedrock
  Anthropic models; any provider pydantic-ai supports, behind deployment and application allow-lists.
- **Tools over MCP**, called as the signed-in user (`forward_user`) or with a service secret; ready connectors for
  SQL databases, REST APIs from an OpenAPI document, Google Drive, SharePoint and OneDrive, and IMAP mailboxes;
  per-user OAuth connections.
- **Confirmations and questions**: tools that change data stop the turn with a `confirm` event; ask rules add
  confirmations by tool, argument and resource.
- **Skills** with references, data and scripts, loaded on demand or preloaded; **knowledge bases** with hybrid search
  (pgvector on Postgres), access groups and citations; **long-term memory** with consent; **handoff** and
  **subagents**; capabilities from pydantic-ai-harness (Code Mode, compaction and more) behind three switches;
  separate **capability workers**.
- **Server runs** with JSON output schemas, and durable **workflows** (agents, tools, approvals, conditions, waits,
  parallel branches, schedules, signed webhooks) written as data.
- **Voice**: dictation, conversation and barge-in, in the browser or as server voice on Pipecat over WebRTC.
- **Budgets**: hard caps per application and per person (month, week, day), enforced before every model call;
  people only ever see shares of a cap.
- **Security layer** mapped to the OWASP LLM Top 10: injection heuristics and optional classifiers, spotlighting of
  untrusted content, personal data masking or tokenisation (EU and Italian formats), secrets and links filtered in
  answers, a tool policy, abuse limits, scope rules, security events; a red team suite per agent version.
- **Data protection**: data residency, jurisdiction and retention rules for every external processor, from a
  provider catalog with sourced facts; privacy export, erasure and session revocation; retention per kind of data;
  nothing ever stored at model providers.
- **Compliance packs** generated from the live configuration: AI Act, GDPR, and an ISO/IEC 27001 and SOC 2 mapping,
  in English and Italian, with snapshots and diffs.
- **Evals** per agent, run on save and on demand.
- **Open standards**: AG-UI, an OpenAI-compatible Chat Completions API and A2A agent cards.
- **Admin console** in English and Italian, with single sign-on (OIDC, PKCE, MFA), roles and an audit log.
- **Clients**: `@evokai/evokai-client` (headless TypeScript: server, browser and React entry points),
  `@evokai/evokai-ui` (Web Components and React wrappers) and the Python client `evokai-client`; the plain name
  `evokai` on PyPI and npm installs the client.
- **Operations**: a Docker Compose quick start, read-only container images in `lite` and `full` flavours, SBOMs,
  keyless image signing, OpenTelemetry, Redis or Valkey for limits shared across instances, an example application
  (`config/bookshop.yaml`).
- **Application identifiers** (`application.identifiers`): an application declares its own codes (an order number,
  a library card) with a pattern or a number of digits, an optional Luhn check and context, a label for masks and
  tokens, and how speech says them. They are found, tokenised and masked like the built-in personal data types in
  every PII control and may be named in `security.pii.types` ([security](docs/security.md#application-identifiers)).
