# Evokai Desktop

Evokai Desktop is Evokai for one person on one computer. It decides what your AI tools may send: personal data and
passwords are replaced before a request leaves the computer, and put back in the answer you read. It is the same
program as the [server](deployment.md), with the same version, packed with everything it needs: no Docker, no database to
install, no account.

It is for a freelancer or anyone without a server, and for a company that wants its rules on people's own computers:
there the server decides them, and [the computer follows](#in-a-company).

## Install

| System | In a terminal (no warnings) | Or download |
| --- | --- | --- |
| Linux (x86-64, ARM) | `curl -fsSL https://github.com/Giordyfish/evokai/releases/latest/download/install.sh \| sh` | AppImage, `.deb`, `.rpm` |
| macOS 14 or newer, Apple processor (not Intel) | the same command | `.dmg` |
| Windows 10 or 11 (64-bit) | `irm https://github.com/Giordyfish/evokai/releases/latest/download/install.ps1 \| iex` | `-setup.exe` |

Everything is on the [releases page](https://github.com/Giordyfish/evokai/releases/latest), with the checksums. It
installs for you alone and never asks for an administrator's password (a `.deb` or an `.rpm` does, as every package).

**The installers carry no paid certificate from Microsoft or Apple.** When you download one with a browser, Windows
says it does not know the publisher (*More info*, then *Run anyway*), and macOS refuses it until you allow it in *System
Settings, Privacy & Security*. The terminal commands do not meet these warnings: they check the file's checksum instead.
Updates are always checked against Evokai's own key.

The Mac's installer may come some hours after the others of the same version. Until then a Mac keeps the version it has,
and the terminal command says so.

It needs about 730 MB on disk and 300 MB of memory, more while the window is open; the `strong` level adds about 0.8 GB of memory and a download.

![The Protection page: your AIs, each with Protect, Let through and Block](assets/screenshot-desktop.png)

## What it does

When it starts it finds the coding tools on the computer (Claude Code, Codex, Gemini CLI, Mistral Vibe, OpenCode) and
connects them by itself. Close and reopen the
sessions already open: the tools read their settings when they start. From then on:

- **Protection** shows whether your data is protected, in four tabs: *Your AIs*, each with *Protect*, *Let through* or
  *Block*; *What to hide*, with a box where you can try a sentence and see what an AI would read, your words and the
  text in pictures; *Windows and marks*, when Evokai asks you and what it writes in the answers; *Controls*, what an AI
  may read, do and answer. Under *What to hide* and *Controls*, *They hold for* gives one AI rules of its own.
- **Activity** shows how many requests went through, how many values of which kind were hidden, and which actions were
  stopped. Only counts are
  kept, never a text; you can delete them, and they go away by themselves after a while.
- **Settings**, at the bottom of the menu, has the rest: updates, starting with the computer and your company under
  *General*, then appearance and language, the modules and the status.
- **My agents** turns on the rest of Evokai, if you want to build agents of your own.

The window can be closed: Evokai stays beside the clock, with *Open*, *Open in the browser*, *Pause* and *Quit*. **Pause**
lets the tools talk to their providers directly for a while. **Quit** gives the tools their settings back exactly as they
were, and so does removing the program. The sessions that are open at that moment go on working, unprotected: they still
call the address they read when they started, so a small process stays there and passes everything on to the provider,
without reading, changing or recording it. It leaves when you open Evokai again (the same sessions are then protected
again), when you remove the program, when the computer is turned off, or after a week without use. If Evokai stops by accident, it starts again by itself, and so does the page in
its window. A window that cannot show its page says so, with *Try again* and *Open in the browser*.

### The tools

| Tool | How it is signed in | |
| --- | --- | --- |
| Claude Code | any way | connected by itself |
| Codex | ChatGPT or an API key | connected by itself |
| OpenCode | API keys of Anthropic, OpenAI, Google, Mistral | connected by itself; with a ChatGPT sign-in it goes straight to OpenAI whatever its settings say |
| Gemini CLI | a Gemini API key | connected by itself; with a Google account it goes straight to Google |
| Mistral Vibe | a Mistral API key | connected by itself; its web search and account services still go straight to Mistral |
| Claude, ChatGPT, GitHub Copilot, Microsoft 365 Copilot, Gemini, Le Chat, Grok, Cursor, Windsurf, Amp, Kiro | their own accounts | a separate switch: see [below](#chats-and-editors) |
| Zed, Cline, Kilo Code, Goose, Crush, Aider, Qwen Code, Factory Droid and others | an API key | by hand: *Protection, Another tool?* gives the address and the key to copy |

Gemini CLI reads one `.env` file. In a project that has its own (`.env` or `.gemini/.env`), it does not see the address
Evokai wrote in yours and goes straight to Google: copy the two lines there, or keep that project's key elsewhere.

A tool that cannot send an extra header can carry the key in the address. That address works on this computer only and is
never written in Evokai's logs; treat it as a password all the same.

### What is hidden

| Level | Finds |
| --- | --- |
| Nothing | nothing |
| Basic | e-mail addresses, phone numbers, IBANs, payment cards, tax codes |
| Light (the default) | also names, addresses, birth dates and documents, when the words around them make them recognisable |
| Strong | also names and addresses in free text, with a model that runs on this computer, downloaded once when you choose it |

Passwords and access keys (cloud keys, tokens, private keys, connection strings) are a switch of their own, on by
default. A value becomes a placeholder such as `[EMAIL_1]`, the same one for the same value, and comes back in the
answer and in the commands and files the tool writes. How it works, and what it cannot find, is in
[Masking instead of refusing](gateway.md#masking-instead-of-refusing): **no detector finds everything**.

**The mark** shows what Evokai touched, on one line, once for each message you write: 🔒 what it hid, 👀 what it only
reported, ⚠️ what you chose to send. Of a password only the ends are shown. *Evokai mark* turns it on or off, and it is never
sent to the AI. It is written in the language you chose for these pages.

| Where | In your message | In the answer |
| --- | --- | --- |
| Claude Code (2.1.287 or newer) | coloured in its place, with a line beneath that says what the AI read | the values put back are underlined, with a lock |
| Codex and the other tools | as you wrote it | one line opens it |
| Claude and ChatGPT | when you open the conversation again: 🔒 before each value, while Evokai still knows them | one line opens it |

In Claude Code it is a small component that Evokai writes in its own folder and names in `CLAUDE_CODE_PLUGIN_DIRS`, in the
same settings file as its address. It changes what is drawn, never what is stored or sent, and it goes away with the mark, with
*Let through* and with *Quit*. The sessions that were open when Evokai connected Claude Code show the line in the answer instead:
open a new one to see the colours.

The coding tools' AI is told that Evokai put the placeholders there, so it does not take them for something you wrote. In the
chats there is no place to tell it.

### Text in pictures

*Text in pictures*, on the *Protection* page, is off at first. Turned on, Evokai reads the text of the pictures your tools
send (a screenshot, a photo of a document), on this computer, and paints over what it hides in messages, your own words
included. What reads them is downloaded once (18 MB). Until it is here, and for a picture that cannot be read, *Unread requests*
says what happens.

Text recognition misses text: small, blurred or handwritten writing may go as it is, and faces and signatures are never
covered. A picture you add to a chat in the browser is read too, and what is found is covered without asking; one that
cannot be read follows [your choice about files](#files). The pictures you add to a chat in an editor are sent on their own,
before the message, and are not read. How it works and its limits are in [Text in pictures](security.md#text-in-pictures).

### Your words

*Your words*, on the *Protection* page, holds what only you know, in one place:

- **Always hide**: the name of a project, a customer, a place. Each word is replaced wherever it is written whole, with or
  without capitals, in every tool and chat, at any level and also with the level at *Nothing*. `Aurora` is found in
  `aurora_config`, not in `auroral`. It becomes `[OWN_WORD_...]`, and comes back in the answer you read. The descriptions of the
  tools a request declares (an MCP server's, for example) are looked at too, for these words only; the names of tools and
  of their fields, patterns and grammars stay as they are, or the tool would stop working. Where a tool sends
  something Evokai cannot change (the messages of Claude's Cowork), a message with one of them is not sent.
- **Never hide**: your company, a product, your own e-mail or phone number. It stays as written, also inside something a level
  would hide. A password or an access key is hidden all the same: only a yes about that one lets it go.

Claude Code writes by itself, in almost every conversation, the e-mail of the account it is signed in with and the name in Git's
settings. Its provider has that account already, so **in Claude Code** they go as they are and nothing is announced about them:
the e-mail and the full name of the account, and the name and the e-mail of Git. Evokai reads them from Claude Code's file (`.claude.json`) and from Git's, again every
minute, and the page shows which they are. Everybody else's stay hidden, and so do yours in every other AI. Turn the switch off to
hide them there too; a word you put in *Always hide* is hidden all the same.

The values you chose to send as they are, or to hide without being asked, are under
[*When Evokai asks you*](#when-a-control-stops-a-message).

A word needs at least three letters or digits, and there is room for 200 in each list. The lists are in the same file as this
computer's keys, readable by your account only: they are not in the gateway's policy, in its versions or in any log, and the
record only counts how many times a word was hidden. They are looked for in the [files](#files) you give too, and in pictures
only when [their text is read](#text-in-pictures).
In a [company](#in-a-company), words the company never hides stay as written, your *Never hide* list and the switch for your own e-mail and name wait until you leave,
and your words to hide still hold: the company does not learn that you have any.

### Check it yourself

`evokai-desktop --check` in a terminal, with Evokai running, shows what would reach the AI providers now:

```text
Invented data, sent through each tool's own path to a provider made of code, here.
No AI provider was called.

Written:
  My name is Giulia Ferretti, write to ...

Claude Code: protected
  The provider reads: My name is [NAME_1b2c3d4e], write to [EMAIL_5f6a7b8c] ...
  You read back:      My name is Giulia Ferretti, write to ...
Codex: NOT PROTECTED, you let it through

Not protected: Codex.
```

A made-up name, e-mail, phone number, IBAN and access key take the real path of each tool: the address and the key written in
the tool's own settings, then the gateway, its controls and your choices. At the end, in place of the provider, there is a
piece of code that repeats what it received. No provider is called, nothing is recorded, and your own words are tried too but
only counted.

- **It ends with 0** when every tool found on this computer is protected, and with **1** when something is not: a tool you let
  through or that points elsewhere, a login that goes straight to its provider (OpenCode's with ChatGPT), a value that your
  choices hide and the provider would read, *Text in pictures* on before what reads them is here (unless *Unread requests*
  stops them), the pause, or Evokai not running. `--json` gives the same as data, for a script.
- What your choices leave out (the level at *Basic* leaves names) is listed as *Not hidden, by your choices*, and is not a failure.
- With the protection of the chats on, each app's message goes through the same decision as a real one, and the check looks at the
  computer's network settings and at the proxy. With it off, it says so and does not count it. It cannot see whether an app
  accepts the certificate: open `https://evokai.check` in that app's browser for that.
- It reads settings files. A variable set in one terminal, or a project with settings of its own, can still send that
  session elsewhere.

On macOS the program is `"/Applications/Evokai Desktop.app/Contents/MacOS/evokai-desktop" --check`. On Windows a program with a
window writes nothing in the terminal: use its engine,
`& (Resolve-Path "$env:LOCALAPPDATA\Evokai\Desktop\engine\*\python\python.exe")[-1] -I -m evokai.cli desktop check`. From a
source tree it is `evokai desktop check`.

### When a control stops a message

A small window can ask what to do with your message before it goes. *When Evokai asks you*, on the *Protection* page,
says when it opens:

| Choice | The window opens | Without an answer |
| --- | --- | --- |
| *Never* | never: a stopped message stays stopped, data goes hidden | |
| *When it stops a message* (the default) | when a control set to `enforce` stops your message, and when you write in a tool you blocked | the message is not sent |
| *Also before it hides data* | the same, and before a message of yours goes with something hidden | what would only be hidden goes hidden |

Passwords and personal data are normally hidden, not stopped: with the default choice they open no window. When you
change your mind, what you already chose still holds.

- **A control stops the message**, or **something would be hidden**: *Hide and send*, *Send in clear* or *Cancel*. It
  covers passwords, personal data, requests Evokai cannot read, long texts and topics; a forbidden command or an address
  is never asked about.
- **You blocked the tool**: *Let it work again*, which protects it as before and sends the message, or *Leave it
  blocked*. Then it is not asked again for ten minutes, however often the tool tries. In a company
  nobody is asked about a blocked tool.
- **Before hiding**, it asks about what you write, at every message, and about what the tool puts beside it (its memory
  of you, a file you named) once in each conversation: the window lists that apart, and the conversation goes on as you
  chose. Not about tool results, earlier messages, titles or token counts: what is found there goes hidden. It asks once per message, for all its data together, and never about [your words](#your-words). In Claude Code the message gets its mark once you
  have answered. A title the app asks for waits for your answer too: a message you cancel does not go that way.
- **An agent that writes to another agent** is not you. Evokai can tell the two apart in Claude Code (while it shows
  Evokai's mark in the conversation), in Codex, and in the chats: Claude, ChatGPT, Gemini, Microsoft 365 Copilot, Le Chat
  and Grok. In every other tool, and in Claude Code with the mark off, it does not ask before hiding: the data goes
  hidden. A Claude Code session opened before Evokai added its mark cannot ask either, nor can `claude -p`: *Protection*
  says so when one is in use; close it and open it again. Apps whose format nobody publishes (Gemini, Grok and the others) do not say which part you
  wrote, so there the window can also name something the app added.
- The window lists all the data, and each value has its own switch: click what the AI will read to send it in clear, or to
  hide it again. *Send like this* sends the message with your choices.
- The message waits for 55 seconds. The time stops as soon as you click or scroll in the window, and goes on after a
  minute without you doing anything. With *Timer* off, on the *Protection* page, the window stays until you answer: an app
  that waits too long may show an error of its own, but the message does not go without your answer. Closing the window is the
  same as not answering.
- *Wizard in the window*, on the same page, keeps the wizard animated, still, or out of the window.
- **A message you cancel, or that a control stops, in a coding tool**: Claude Code, Codex, Gemini CLI, OpenCode and Vibe go
  on showing it, and send the whole conversation every time. Evokai takes it out, so it neither goes nor is asked about
  with the next ones (it may once, if the tool shortens a long conversation right there), nor does a file Claude Code read for it, unless your new message names a file too. It keeps a digest of the message, never its words. While Evokai is closed, or paused, the tool talks
  to its provider by itself: what you cancelled goes with the rest. Start a new conversation if it must not.
- **A message you cancel, or that a control stops, in ChatGPT and Claude**: the site receives a request that only makes it
  repeat Evokai's notice, never your text, and the page shows what you wrote with its data covered. Evokai keeps those words
  in memory while it is open; after that, the conversation says *Message not sent*.
- **Your messages in a chat show what the service has**: `🔒 [EMAIL_1a2b3c4d]` in place of the value. In the answers the values
  come back, also when you open the conversation again another day: *Remember the hidden data of older chats*, on the
  *Protection* page, keeps them on this computer, in an encrypted file only you can read. Passwords, keys, payment cards
  and the [words of your list](#your-words) are never written there, so after Evokai is closed those stay covered. Turned off, the file is deleted and the values are
  known only while Evokai is open. Only ChatGPT tells its page at once what you wrote: in the others the page goes
  on showing what you typed until it reads the conversation again.
- *Remember the choice for this data* remembers the choice for that value. *Protection* lists what goes as it is and
  what goes hidden without asking, and takes either back; *Activity* can choose to send a value that was hidden (*Send
  as it is next time*). What is kept is the name that took its place, never the value.
- Without that box, the choice is about that message, with all the tool does to answer it: write the same value, a
  topic or a long text again, and you are asked again. The conversation it is in goes on as you chose until six hours
  without a message, or until Evokai is closed; no other conversation does. Gemini CLI, OpenCode and Vibe do not say which
  conversation a request is of: there the choice also holds for ten minutes in the others of the same tool. Taking back a value you send as it is holds
  at once, in the open conversations too.
- A value you hid stays hidden in the tools that can hide it, also when you send it as it is in one that cannot.
- In a [company](#in-a-company) the company decides for which controls you are asked, and none at first; nobody is asked
  before hiding. When it takes a control back, what you chose about it no longer counts. Each time it gets the kind of
  data, never the data.
- An answer that must be JSON (a title an app asks for, a form) has no mark: it would not be readable any more.
- Messages in a stream that cannot wait, as Cursor's conversations, are not asked about: they stay stopped, or go hidden.
  On a WebSocket Evokai asks only where the message says what you wrote, as in Microsoft 365 Copilot and Copilot. A
  message you cancel there is not sent: Microsoft 365 Copilot shows Evokai's notice as the answer, Copilot none.

### Other controls and your instructions

*Controls*, the last tab of *Protection*, has what Evokai gives its own agents: instructions hidden in the pages and files a tool reads,
forbidden commands and files, the addresses it may reach, the same action repeated, passwords and links in the answers,
how much text at once, and the requests Evokai cannot read. Each one is `off`, `monitor` (it records, and lets through) or
`enforce` (it steps in), and they are off until you choose them, except the limits and the unread requests, which only
record. *Your instructions* are added to every conversation.

*They hold for* chooses who a rule is for: all the AIs, or one of them, which follows the others except for what you change
there. *What to hide* has the same choice. What each control does, and what it cannot see, is in
[What a tool reads, does and answers](gateway.md#what-a-tool-reads-does-and-answers).

### The supervisor

Off until you turn it on, for what the controls cannot decide. A model reads the actions the controls let through and
answers whether to stop them, following what you write in *What it must stop*. It can only stop: it never allows what
you forbid.

- `monitor` records what it would have stopped, and nothing waits. With `enforce` the action waits for the answer, 20
  seconds at most. Without an answer the risky actions are stopped and the others go on.
- *Risky actions* are those that delete, publish, send data out or use passwords. *Every action* asks every time.
- *On this computer* uses Ollama or LM Studio, and nothing leaves it. *A provider of mine* uses an API key you write
  there, kept in Evokai's own settings file, which only your user can read. It is never the login of Claude Code or
  Codex, and the calls are paid to that provider.
- It reads the action and your last message with your data and passwords already hidden. The record says that it stopped
  something, never what it read or answered.
- *Try it* asks about a command that nobody runs. A model can be wrong both ways, and a small local one more often: use
  the forbidden commands for what must never happen.

When the computer follows a company that chose a model of its own server, the action goes to that server, with the data
hidden, and is not kept there. Personal data, passwords and keys never leave for it, also where the company's rules hide
nothing from the AI. Your last message goes with the action only once you have read that a supervisor is on: in the dialog
when you join, or on the page *Your company* when it is turned on later. The page says so.

### Chats and editors

Claude, ChatGPT, GitHub Copilot, Microsoft 365 Copilot, Gemini, Le Chat, Grok, Cursor, Windsurf, Amp and Kiro cannot be
pointed at another address, so protecting them is a separate switch, off until you turn it on. Evokai then reads their
messages on the way out, which needs two settings of yours: a certificate made on this computer, that works only for the AI
sites, and the system's automatic proxy address, that sends only those sites to Evokai. The program sets both and puts both
back. Reopen the apps afterwards.

What to know:

- **the files you give a chat are read before they leave**, and the window asks about them: see [*Files*](#files);
- **what Evokai cannot read** (voice, a message in a shape nobody knows) follows *Unread requests*, among
  the other controls: with `monitor`, the default, it goes on and you see it in the record; with `enforce` it is not sent;
- only the formats of Claude, ChatGPT and Gemini are known in detail, and were tried on their sites with real accounts at
  the end of December 2026. For the others, and when an app changes its format, Evokai opens the parts of a message, finds
  the texts and hides your data in them. That is a preview: tried with the transports these apps are known to use, not with
  real accounts, plans, apps and versions;
- the file with the values that come back is encrypted with a key kept in the same folder: it protects a copy of the file
  alone, not from a program that runs as you. Of the latest 50,000 values, the oldest go first;
- ChatGPT may send an answer over a second connection (a WebSocket) instead of the one that carried the question. Evokai
  reads both, and the page visitors without an account get. When the mark cannot be shown in an answer, it goes in the
  next answer of the same app, if you write there within fifteen minutes. An answer over the second connection may take
  long, so its mark waits for it up to an hour, or until you write again in that conversation. In both cases Evokai's log
  says which shape the answer had, never its text;
- **Claude Desktop can be sent through another proxy** by whoever manages the computer, with the managed settings
  `egressProxyPacUrl` or `egressProxyUrl` (`/etc/claude-desktop/managed-settings.json` on Linux, a configuration profile on
  macOS, `SOFTWARE\Policies\Claude` in the registry on Windows). It then ignores the system's proxy and Evokai does not see
  its messages, while claude.ai in the browser is read as usual. *Protection* says so next to Claude and does not count it as
  protected, and *Fix* takes the setting out ([below](#when-an-app-goes-elsewhere)). The app keeps the proxy it was opened
  with: *Close and reopen* appears on Linux while it is still open since before, if Evokai had seen the setting. When the
  setting points to your own company's Evokai, and this computer has joined it, *Protection* says that instead;
- Claude's Cowork cannot be masked: a message with something to hide is stopped there. So is a request of Kiro's that Amazon's
  signature protects: changed, it would be refused;
- an editor that sends a conversation as one long stream sees its connection close when a message is stopped: the reason is
  in the record;
- only what concerns your account, such as an invitation or a payment, goes as you wrote it. Copilot on a company's own
  GitHub address (`*.ghe.com`), and files an app uploads to a storage site that is not one of the AI sites, are not seen.
  The files you give to Microsoft 365 Copilot go to OneDrive: they are read when you
  [choose it](#files-given-to-microsoft-365-copilot);
- the first time a message or a file goes hidden, Evokai adds a few lines in English at the end of your message, which
  tell the AI what the placeholders are: a chat has no other place for them. The page does not show them. You see them where
  Evokai is not, as on your phone or while it is closed;
- a placeholder in the address of a link or a picture of another site stays: opening it would send the value there;
- what you save in a chat app (a title, a project, a memory) and what you type in its search are hidden too, without a
  question. Where your company refuses such data, here it is hidden;
- the coding tools' controls on commands, and the supervisor, do not act here. Those on the links and the secrets of an
  answer act in ChatGPT, Claude and Gemini, also when a conversation is opened again;
- your values come back only for your own programs: a page of another site, something another person published or shared, and
  another account of this computer (on Linux) get the placeholders;
- a proxy already set on the computer (a company's, a VPN's) is never replaced: the chats then stay as they are;
- a program that sends all it does through Evokai, as the Claude Code inside Claude Desktop, reaches every other site
  unread; only the AI sites you block are refused;
- on Linux it works with GNOME and KDE and needs `certutil` (`libnss3-tools` or `nss-tools`). Evokai also names its
  certificate in Claude Code's settings (`NODE_EXTRA_CA_CERTS`, in `~/.claude/settings.json`), because the Claude Code
  inside Claude Desktop does not read the browsers' certificates: open it again once. Editors do not read the
  browsers' certificates there, so Evokai names its own in the session's settings (`NODE_EXTRA_CA_CERTS`, in
  `~/.config/environment.d`): sign out and in again once. A value already set is left alone, and an editor is read only when
  it follows the system's proxy. Tried with VS Code 1.151: its own network and the extensions that use Node's `https` work;
  an extension that uses `fetch`, and a program not made with Node (Windsurf's language server), trust only the
  certificates of the whole computer. An administrator can add it there: copy
  `~/.local/share/evokai-desktop/certificate/root.crt` to `/usr/local/share/ca-certificates/evokai-desktop.crt` and run
  `sudo update-ca-certificates` (Debian, Ubuntu), or run `sudo trust anchor` with that file (Fedora, Arch);
- after an update that adds AI sites the certificate is made again, and the system may ask you to accept it. Then reopen the
  browser and the apps: they keep the old one until they are closed.

### Files

You can give an AI a file with data in it: Evokai opens it on this computer, hides the data **inside the file**, and the file
goes out with the same look and the same name (a value in its name is hidden too). It works for the chats, and for the
documents a coding tool sends whole.

| Files | What Evokai does |
| --- | --- |
| Word, Excel, PowerPoint, OpenDocument (`.docx`, `.xlsx`, `.pptx`, `.odt`, `.ods`, `.odp`), EPUB | changes the texts in place, with notes, comments, headers and the author's name |
| PDF | changes the words on the page, the links, the comments, the properties and the form fields, which are then drawn on the page |
| Text, CSV, Markdown, JSON, HTML, XML, code and the like | changes the text |
| Pictures | reads them when [*Text in pictures*](#text-in-pictures) is on; otherwise it cannot read them |
| Scans, recordings, old Office files (`.doc`, `.xls`, `.ppt`), files with a password, archives | cannot read them |

*Files you give to an AI*, on the *Protection* page under *When Evokai asks you*, says what happens:

| Choice | A file with data in it | A file Evokai cannot read or change |
| --- | --- | --- |
| *Ask for each one* (at first) | a window asks: you choose what to hide, value by value | a window asks |
| *Hide without asking* | goes hidden | a window asks |
| *Do not check* | goes as it is | goes as it is |

It is a choice of its own: it holds whatever you chose for messages, and for *Unread requests*. Where a company decides, its
rules hold instead.

- **A file Evokai cannot read goes only with your yes**, and so does one with pictures, scanned pages, pages whose words are
  only drawn, earlier versions that cannot be read, or other files inside: the window says which. No answer means no. The yes is for that file, on that site, that
  time.
- **A file the AI makes** has your values back when you download it, in the same formats. A value cut in two by the
  file's own layout may stay a placeholder, and so do the values in a preview the site draws somewhere else: Gemini shows a
  table through Google Drive.
- Claude keeps in the draft a file you said no to, and tries again each time you open a new chat: take it out of the draft
  and the question stops.
- In a coding tool the question comes once for each file. If you say no, the AI finds a line in its place that says so,
  and the work goes on; with your next message about that file you are asked again.
- Hidden words in a PDF are written with the nearest common font. When Evokai cannot change a PDF safely, it says so and
  asks, as for a file it cannot read.

### Files given to Microsoft 365 Copilot

Copilot at work does not keep your files on its own site: its page puts them in your OneDrive at work, in the folder
*copilotuploads*. Evokai does not look there by itself, so they arrive with everything in them. To have them checked, turn on
*Check the files you give to Microsoft 365 Copilot*, on the *Protection* page under the chats. It is off at first, because
that address holds all your documents and not only Copilot's:

- Evokai opens this computer's connections to your OneDrive at work (`*-my.sharepoint.com`). It reads only the files that
  Copilot's page sends, which it knows by the page they come from. Everything else passes unread and unchanged. Your
  company's shared sites (`company.sharepoint.com`) are not touched;
- it uses a second certificate, made on this computer and good for `sharepoint.com` alone. Your system may ask you to accept
  it. The certificate for the other AIs does not change. Turned off, the second one is removed;
- **the OneDrive program, Word and Excel use the same address.** One that does not accept the certificates you added to your
  system stops connecting or syncing. *Protection* says when a program refused it: turn the choice off and all goes back as
  it was. Load Copilot's page again after you turn it on.

What you chose for *Files you give to an AI* holds here too. On OneDrive stays the copy with the placeholders; the file on
your computer does not change. What is **not** covered:

- **the file's name**, which goes through another address: take personal data out of it first. For the same reason the window
  says only the kind of file;
- files already on OneDrive that you choose from Copilot, and those you use in Copilot inside Word, Excel or Teams;
- a file longer than 32 MB, which cannot be read: the window asks, and it goes only with your yes.

Copilot's page sends a long file in parts. Evokai keeps them in memory until the last one (and two minutes
more, in case OneDrive asks for it again), then sends the file whole: with a long file the page may seem still for a few
seconds. When you cancel a file, the page says it could not be uploaded.

### When an app goes elsewhere

An old setting (another gateway, a proxy of an editor, an administrator's file) can send an AI past Evokai, however well it
is set up. *Protection* then says so on that AI's row, does not count it as protected, and offers *Fix*:

1. it shows the file, the setting and the address the app goes to, and does nothing until you agree;
2. it keeps a copy of the file in `old-settings`, in Evokai's folder, and takes out that setting, with the keys and headers written for
   that address (they would go to the provider instead);
3. it connects the app again and looks whether it now goes through Evokai: another file that sends it elsewhere is shown next. If the file would end up saying anything else, or
   somebody changed it meanwhile, it is left as it was.

A file of the administrator's needs the computer's password, asked by the system's own window (`pkexec`, Linux only: on
Windows and macOS the page says what to remove by hand). On a computer a company manages, Evokai never touches these files:
the page only says what it found. What was already open has to be closed and opened again.

### The other AIs

**Protection, All the other AIs** blocks the AI services this computer should not reach, in the browser and in the apps: all
the others at once, those of companies based in one part of the world, those of one kind, or one by one, with exceptions.
The list has almost 300 services, each with what it is for, the company and its country, which is where the company is
based and not where it processes your data. A service added by a later version follows your choice.

It works on its own, with the chats protected or not, and asks for no certificate: Evokai opens nothing, it only refuses the
connection. For this it sets the system's automatic proxy address, as for the chats, and puts it back when nothing is
blocked any more.

What to know:

- the tools and chats Evokai can protect (Claude, ChatGPT, Gemini and so on) are not among «the others», protected or not:
  each has its own row above, and *Blocked* leaves them open. Block their sites one by one, with their
  own switch in this list. On the addresses Evokai is reading, that tool's choice decides; the service's other addresses
  stay blocked;
- *I choose* opens the list: search it, or pick a part of the world or a kind and block the whole group. Turning off one
  service of a blocked group leaves that one open;
- what programs are built on (model APIs, Hugging Face) is blocked only as *For developers* or one by one;
- a blocked site shows the browser's own connection error, not a page of Evokai's. The Protection page counts the attempts
  of the last 7 days, by service; they stay on this computer, and *Delete the record* on the Activity page deletes them too;
- a pause opens what you blocked, never what your company blocks. Quitting Evokai opens everything. If the program stops by itself, the system goes online directly
  once it reads the proxy address again; until then a blocked site stays blocked;
- it holds for the programs that follow the system's proxy: browsers and most apps do, a program of the terminal usually
  does not. A proxy already set on the computer is never replaced: nothing is blocked then, and the page says so;
- it knows services by their addresses: one that is not in the list, or an AI inside another product (a search engine's
  answers), stays reachable.

### Your agreement with the AI providers

Evokai does not take, keep or share your sign-in to an AI service: the request goes on with the login your own tool put
on it, and only the data to hide is replaced. As we read the providers' public pages in December 2026:

- **Claude Code and Codex**: sending their requests through another address is a documented setting of both. Anthropic's
  [gateway page](https://code.claude.com/docs/en/llm-gateway) says that the saved claude.ai login stays the one in use;
  OpenAI's does not say it for the ChatGPT login.
- **The chat apps and sites**: neither [Anthropic's](https://www.anthropic.com/legal/consumer-terms) nor
  [OpenAI's](https://openai.com/policies/eu-terms-of-use/) consumer terms speak of a program that changes your own
  messages on your own computer. Both forbid interfering with the service or going around its protections, and the
  provider decides what that means. This is why the switch is off until you turn it on.

This is not legal advice. A company should read its own contract.

## Updates

The program looks for a new version every six hours, by reading one public file that says nothing about you. When there
is one it tells you and waits: **Update now** or **Not now**. Tick *From now on, install new versions by themselves*
(or choose it in **Settings**) and it installs them in a quiet moment: no tool used for ten minutes, the window out of
sight. A version is accepted only with Evokai's signature. Your data is copied before the new version touches it: if
the new version does not start twice, Evokai goes back to the one before, with your data as it was, and does not try
that version again.

A `.deb` or `.rpm` install asks for the administrator's password at each update; the terminal command installs the
AppImage, which does not.

## In a company

A person of a [gateway](gateway.md) joins from their computer, in **Program, Your company**, in one of two ways:

- **Sign in.** The person types the server's address and goes on in the browser: with their work account when the
  console has [single sign-on](configuration.md#console-sign-in-and-roles) and their work e-mail is on the gateway's
  **People** page, else with their gateway key. The computer gets a key of its own, which opens nothing but what
  Evokai Desktop needs: nobody copies or sends anything.
- **A code.** On the People page a new key comes with a code (`evokai-join:...`) to paste. The code holds the server's
  address and the person's key: treat it like a password.

Before joining, the program says who the company is and what it will decide and see: also whether a supervisor on its
server reads what your coding tools do, whether it installs skills by itself, and, word for word, the instructions it adds to
your coding tools. When one of these changes later, the program tells you and the page *Your company* shows it. The sign-in
works only with the server you typed: when its page is another server's, nothing is sent.

From then on the gateway's rules hold on that computer: what is hidden for each tool and person, which tools and models
are allowed, the caps, and what the system policy locks. The requests go **straight from the computer to the AI
provider**: the server receives counts and events, never a text. On the gateway's **Policy** page, *Evokai Desktop* decides:

| Setting | Meaning |
| --- | --- |
| Company name | what the person reads |
| Pausing | whether the person may pause, or let a tool through |
| Claude and ChatGPT chats | the person chooses, always protected, or never read |
| Program version | each person decides (the default), the newest by itself, stay as they are, or a given version |

Below it, *Blocked AI sites on the computers* chooses the [AI services](#the-other-ais) those computers do not reach. The
providers the gateway enables are not blocked by a group, the others are. It adds up with the person's own choice: they can
block more, not less; protecting their chats does not open a site you block, and neither does a pause. It needs this version of Evokai Desktop or a later one: earlier ones ignore the list and apply the
rest of the rules.

A change on the server reaches the computers that are on **at once**: each keeps a request open, answered when the rules
change. The People page says how many computers already have the rules of now. What happened is sent every five minutes.
When the server does not answer, the last rules hold and the computer tries again by itself. The person can
leave whenever they want, and their own choices come back; the People page shows when each computer was last seen.
Revoking the key gives the computer back to the person, at once when it is on.

A tool that the company does not allow, or whose AI provider it has not enabled, says so on the Protection page: its
requests are refused.

### The MCP servers of the AI tools

An owner of the gateway can ask the computers which MCP servers their AI tools have (**AI use**, off by default). The
program then reads the settings of Claude Code, the Claude app, Codex, Gemini CLI, OpenCode, Mistral Vibe, Cursor,
Windsurf, Kiro, Amp and Visual Studio Code, and tells the company's server only, for each server: the tool, the server's name, whether it
is a program or an address, the program's name or the host, and whether it is blocked. Never a key, an argument, an
environment value or a path; a name that reads as a key is sent as `(hidden)`, and so is a program written after a `NAME=value` that cannot be told apart.
A server with both an address and a program is what its `type` says; without one it is listed as both, and blocking either blocks it. The person reads exactly what is sent in
**Program, Your company**, and the program says so before joining.

A server the company blocks is taken out of the tool's settings and kept, whole, in Evokai's folder
(`mcp-blocked.json`, readable by the person only); in Codex's settings it is turned off in place. It goes back when the company
allows it, when it stops asking, when the computer leaves, when the key is revoked, and with `evokai desktop restore`. A
server that was added again with the same name in the meantime stays as the person wrote it.

Where a block does not reach the settings, the list says so (*still in the tool's settings*):

- a project's `.mcp.json`, which belongs to everyone who shares the project. A program the project itself brings (`./tools/npx`) is
  another server than the one of that name people installed;
- a settings file with comments, which writing would lose, and Mistral Vibe's list;
- a tool, or a place, that is not in the list above: it is not seen at all.

There, and in a session that was already open, Evokai still stops the actions of the tools whose requests pass through
it, by the server's name in them: `mcp__<server>__...` in Claude Code and Codex, `mcp_<server>_...` in Gemini CLI and Visual
Studio Code, `<server>_...` in OpenCode and Mistral Vibe (where a block on `crm` also stops a server called `crm_x`).

An address that cannot be read (a variable in it) is listed as `(unknown)`, and a settings file that cannot be read, or is on
another computer's disk, as `(a file that cannot be read)`. Both count as servers nobody decided about: while the company
blocks the new ones, every server it did not allow is then stopped in that tool. A block does not hold while Evokai Desktop is
closed for a server added in the meantime: it is taken out at the next start.

### The company's skills

A company can offer [skills](gateway.md#the-companys-skills) to its people's coding tools: folders with a `SKILL.md`, which
tell an AI agent how to do something. They are on the **Protection** page, under *Your AIs*.

- By default each one waits for your **yes**. You read every file first; what it can run is told apart: programs in the
  folder, commands a tool runs by itself when it opens the skill, permissions and hooks the skill gives itself. A new version
  asks again, and until then the one you accepted stays.
- A company may install and update them by itself. The program says so before you join and tells you each time. If
  it is turned on after you joined, each skill still waits for your yes until you have read that it is.

Evokai writes them in `~/.claude/skills` for Claude Code and in `~/.agents/skills` for Codex, Gemini CLI, OpenCode and Mistral
Vibe, when those tools are on the computer. A skill of yours with the same name is never replaced; one you change becomes
yours, and is neither updated nor taken away. What arrives is written only when its SHA-256 is the one in the company's rules. When a
skill is withdrawn, when the computer leaves and with `evokai desktop restore`, only the folders Evokai wrote, as it wrote
them, are taken away. Files are written without the permission to run: a skill starts its programs with their interpreter
(`sh scripts/check.sh`).

What to know:

- it is a tool for people who agree to use it, not a lock: whoever runs the computer can quit the program or leave;
- token caps are counted by each computer on its own;
- requests made while paused, or by a tool let through, are not counted;
- the server's address must be `https` and reachable from the computer (a VPN is fine). The code holds the address the
  console was opened with: open it with the one people can reach.

### Install it on the company's computers

Install the program with what you already use (Intune, Jamf, a package manager), then write your server's address where
only an administrator can. The program then opens with an invitation to sign in: the person types nothing, and joining
stays their click.

| System | Silent install, as the person | Where the address goes |
| --- | --- | --- |
| Windows | `evokai-desktop-windows-x86_64-setup.exe /S` (in Intune: install behaviour *User*) | registry, `HKLM\Software\Policies\Evokai`, text value `Server` |
| macOS | the app from the `.dmg`, in *Applications* | a configuration profile for `io.github.giordyfish.evokai`, key `Server` |
| Linux | the `.deb` or `.rpm` | `/etc/evokai/desktop.json`: `{"server": "https://evokai.example.com"}` |

For example, on Windows as administrator:

```powershell
New-Item -Force HKLM:\Software\Policies\Evokai | Out-Null
New-ItemProperty -Force HKLM:\Software\Policies\Evokai -Name Server -Value 'https://evokai-desktop.example.com'
```

With more than one instance of the server, joining by signing in needs the shared state (`EVOKAI_REDIS_URL`), which also
tells every instance of a change at once. A reverse proxy must forward `/agent/gw/desktop*` and `/agent/data/*`, and allow an answer that takes 25
seconds (the usual limit is 60). A server that goes to sleep when nobody uses it stays awake while a computer is on.

## Where things are

| | |
| --- | --- |
| Data | Linux `~/.local/share/evokai-desktop`, macOS `~/Library/Application Support/Evokai Desktop`, Windows `%LOCALAPPDATA%\Evokai\Desktop` |
| Ports | 18787 for the console and the tools, 18788 for the chats, 18789 for refusing the blocked sites (another free one if one of the last two is taken), on this computer only (`127.0.0.1`) |
| Settings it changes | Claude Code's `settings.json` and Codex's `config.toml`; with the chats on, the certificate and the proxy address; with AI sites blocked, the proxy address. A copy of each file is kept in `backups` |

To remove it: Windows Settings, or `sh install.sh --remove` for what the terminal command installed. With a `.deb`, an
`.rpm` or a `.dmg`, quit Evokai and run `evokai-desktop --restore` first (on macOS
`"/Applications/Evokai Desktop.app/Contents/MacOS/evokai-desktop" --restore`): it checks that the AI tools are as they
were and that the chats' certificate is no longer trusted, which a package cannot do for you. Your data stays until you
delete its folder.

Evokai Desktop is for a computer whose accounts trust each other. Other accounts cannot read its files or its keys, and a
tool's settings file with your key in it is made readable by you only. Two things remain:

- on Linux and macOS *Open in the browser* passes a sign-in address, good once and for a minute, that another account
  could see at that moment; the program's own window does not;
- the tools call Evokai at an address of this computer, and cannot check who answers there. While Evokai runs, closes and
  starts, its port is never free (on Windows there is a moment when it closes). After a power cut the tools' settings still name
  that address until Evokai starts again: until then, a program of another account could answer in its place. Let Evokai start when
  you sign in, as it does unless you turned it off. On macOS and Windows another account can also use the proxy of the chats.

The console opens only from the program: the address by itself asks for a login that the program does for you.
`evokai desktop` does the same from a source tree, without the window.
