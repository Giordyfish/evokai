# @evokai/evokai-ui

A ready interface for Evokai agents that drops into any page: **`<evokai-chat>`** (a launcher orb and a chat panel,
with voice mode inside it) and **`<evokai-voice>`** (a full-screen voice stage, for a kiosk or a voice button of your
own), as Web Components with **React wrappers**. Transport, events,
voice and usage come from the headless client [`@evokai/evokai-client`](../typescript/README.md); this package draws.

What the panel does: answers in Markdown (tables, code, links that stay in your app), tool activity with your labels,
charts and schemas (the service's `chart` and `diagram` payloads), files the agent made (a card with a download button:
Excel, Word, PowerPoint, PDF, CSV, PNG), questions with options (keys 1 to 5), confirmations
before any change, starter questions, the conversation list, thumbs up and down, a usage ring that shows **shares of
the caps only** (there is no amount anywhere), dictation into the message box and voice mode: on-device recognition,
local speech, talking over the agent (it holds, resumes from the word it reached, or stops and listens), and strict
turns («Interrupt by speaking» off). With long-term memory on, it also asks the person once whether the agents may
remember things about them and shows what is remembered, to change or delete (see [Memory](#memory)).

## One orb, five views

There is only ever one orb on screen. It rests in the launcher (panel closed), in the header (chat) or in the middle of
the panel (voice mode). It never travels across the page: it hops, fading out where it was and fading in where it goes
(transform and opacity only). When something opens, the launcher orb fades out while the panel's box rises a little into
place, and the orb fades in on it; when something closes, the box sinks away while the orb fades out, and it fades in
again in the launcher. Turning voice on or off inside the open panel hops the orb between the header and the middle
while the chat and voice layers crossfade.

- **closed**: the launcher orb, bottom right (bottom left with `position="bottom-left"`).
- **chat**: the panel; the launcher is hidden while it is open, so on a desktop the panel reaches the bottom margin.
  On a phone the panel is full screen.
- **small**: the panel closed and the agent beside its orb: a bubble with the answer being written (and its questions
  and confirmations, decided there), and one line to ask again. The page stays in full view while the agent works on
  it. It opens from the button that comes up over the launcher, from the panel's menu or with `minimize()`;
  a click on the orb opens the panel, Escape closes the bubble.
- **voice**: voice mode inside the panel, the page behind still visible and usable: the orb (the user's voice swells
  it, the agent's moves the plasma, a ring turns while it thinks), the status, the subtitles (said and still to say),
  the latest charts under them, keyboard, mute and end, and «Interrupt by speaking». The header shows the phase and a
  **minimize** button next to close.
- **minimized**: the panel closes and the conversation goes on in the launcher orb, which follows the voice. A bubble
  beside it shows the status, the agent's line or what the user is saying, and a chip for the latest chart («Open»
  brings the panel back). Hovering the orb (or moving the keyboard focus to it) raises mute, restore and end above it;
  a click on the orb restores the panel. End stops voice and leaves the panel closed.

Hovering the closed launcher (or moving the keyboard focus to it) raises two actions above it: talk, which starts voice
mode without opening the panel, where this browser can listen, and small mode. On a touch screen the launcher opens
the panel, which offers both. An answer that ends while the panel is closed leaves a dot on the launcher.

Closing the panel from voice mode ends voice; closing it any other way while voice is on (`close()`, Ctrl/⌘+J, the
React `open` prop) minimizes it, and `open()` restores it. The view is on the host as `data-view` (`closed`, `chat`,
`small`, `voice`, `minimized`), and where the orb is as `data-orb` (`launcher`, `head`, `center`, `flying`). With
`prefers-reduced-motion` every change is instant.

With `position="bottom-left"` everything mirrors: the launcher and the panel sit on the left, the minimized bubble
opens to the right of the launcher and the hover actions rise above it.

### Your own orb

The orb can be replaced, and whatever replaces it lives exactly as the orb does: it rests in the launcher, the
header and the middle of voice mode, hops between them in the same way (fading out where it was, in where it goes,
while the box rises or sinks), speaks from the launcher while voice is minimized with the bubble beside it and the
actions above it, and with reduced motion it changes place at once. There is still
one of it on screen: it is never copied, only moved. In order of precedence:

1. **An element of yours**: one child with `slot="orb"`. It is laid out in a square box of 168 CSS pixels (the
   orb's largest size, in the middle of voice mode) and scaled to each resting place, so draw it at that size. The
   component draws nothing on it (no plasma, no ring, no swell) and never re-creates it: follow the host's
   `data-state`, `data-view` and `data-orb` (or the `statechange` event, and `controller.voice.signals` for the
   voice's envelope) to animate it, and keep it still yourself with `prefers-reduced-motion`. It receives no pointer
   events: a click on it is a click on the launcher.
2. **Images per state**: `theme.orb.images`, or the `orb-images` attribute (JSON, it wins over the theme). One image
   per chat state (`idle`, `listening`, `thinking`, `tool`, `confirm`, `speaking`, `done`), still or animated (GIF,
   WebP, APNG); a state without one shows `idle`. With reduced motion `still` is shown for every state, or without
   it the first frame of the state's image. `transitions` plays a one-shot image for `ms` milliseconds when the
   state changes, by pair (`"confirm>tool"`) or from any state (`"*>done"`). An `orb-images` that is not valid JSON
   (or has no `idle`) is ignored. In React pass them as `theme={{ orb: { images } }}`.
3. The built-in orb.

A mascot from images only, no code:

```html
<evokai-chat base-url="/agent" token-url="/api/agent/token" title="Ada" position="bottom-left" orb-images='{
  "idle": "/mascot/idle.webp",
  "listening": "/mascot/listening.webp",
  "thinking": "/mascot/thinking.webp",
  "tool": "/mascot/working.webp",
  "confirm": "/mascot/asking.webp",
  "speaking": "/mascot/talking.webp",
  "still": "/mascot/still.png",
  "transitions": { "*>done": { "src": "/mascot/happy.webp", "ms": 2600 } }
}'></evokai-chat>
```

Draw the images square, with the figure filling the frame: they are shown at 168 pixels in voice mode and scaled
down to the launcher and the header (resize those places with a skin, for example
`.oslot.launch{min-width:72px;min-height:72px}`). An element of your own:

```ts
const figure = document.createElement('div')
figure.slot = 'orb'
figure.append(myCanvas)                      // drawn at 168 x 168
chat.append(figure)
chat.addEventListener('statechange', (e) => figure.dataset.state = e.detail.state)
```

## Three shapes of the panel

`layout` says how the open panel sits on a page wider than 700 px (on a phone it is always full screen):

- `float` (default): over the page, in the corner of the launcher.
- `side`: as tall as the window, on the side of the launcher. The page can make room: while the panel is beside it, the
  custom property `--evokai-chat-space` on `<html>` holds its width (else `0px`). The inner edge is dragged, or moved
  with the arrow keys, to widen it.
- `wide`: in the middle of the page, for long answers and tables.

```css
main { margin-right: var(--evokai-chat-space, 0) }
```

When the window scrolls, its scrollbar stays at the window's edge, past the chat. Let the page's own column scroll
(`height: 100vh; overflow-y: auto`) and its scrollbar is at the page's edge.

The person changes it from the header menu, and this browser remembers the choice (with `storage-key`);
`layout-switch="off"` takes it out of the menu and keeps yours.

**The chat as a page.** `layout="page"` makes the panel fill the element's own box, always open, without the launcher, the
close button and the menu of shapes: give the element a height.

```html
<evokai-chat layout="page" style="height: 100dvh" base-url="/agent" token-url="/api/agent/token" title="Ada"></evokai-chat>
```

## The page under the chat

**Point at a place.** `chat.highlight('#invoice-1042')` (a selector or an element, and an optional label) brings it into
view: a dot leaves the orb and a border with the assistant's name settles on the place for a moment, following it while
the page scrolls. It returns `false` when there is nothing to mark. On a phone an open panel goes small first, so the
place can be seen.

**Let the agent do it.** With `page-tools` the component answers two client tools on its own: `read_page` (the path, the
title and the visible text of `page-selector`) and `show_on_page` (`text`: a text the page shows, found and marked;
or `scroll`: `up`, `down`, `top`, `bottom`). Declare them on the agent as
[client tools](https://giordyfish.github.io/evokai/client-tools/#the-page-tools); a handler of yours with the same name
in `tools` wins.

**Fill in a form together.** With `form-selector="#visit"` (or the property `form`) an agent with `client_tools.forms`
reads the form the person has open and writes values in it; what the person is typing, or has changed since, stays
theirs, and only they submit it. Filled fields have `data-evokai-filled` until the person changes them. See
[A form filled together](https://giordyfish.github.io/evokai/client-tools/#a-form-filled-together).

**Ask about a text.** With `ask-selection`, selecting text inside `page-selector` shows a button: the text goes into the
message box as a quote, over the question. It is sent as a Markdown quote at the start of the message, and drawn as a
quote in the conversation. Anything under `data-evokai-ignore` is left out.

## Install

```bash
npm install @evokai/evokai-ui @evokai/evokai-client
```

## Use it

Your backend mints the session token with its server key ([client README](../typescript/README.md)); the page needs
an endpoint that returns the mint response for the signed-in user:

```html
<script type="module">
  import { defineElements } from '@evokai/evokai-ui'
  defineElements()
</script>

<evokai-chat
  base-url="https://agents.example.com/agent"
  token-url="/api/agent/token"
  conversations-url="/api/agent/conversations"
  title="Ada"
  app-name="Inkwell Books"
  locale="en"
  theme="evokai"
></evokai-chat>
```

`token-url` is called with `POST {"conversationId": string | null}` (same-origin cookies included) and must answer
what Evokai's `POST /v1/session-tokens` answers (`token`, `conversationId`, `expiresAt`, `usage`, `suggestions`); add
`"restarted": true` when you replaced an expired conversation. `conversations-url` (optional) answers
`{"items": [{"id", "title"}]}`, for example from `EvokaiServer.conversations.list({subject})`.

Evokai must accept the page's origin: list it in the application's `allowed_origins`. Pages on another origin than
Evokai call it directly (the service answers CORS for its session routes, for allowed origins only); a same-origin
proxy works too.

### React

```tsx
import { EvokaiChat } from '@evokai/evokai-ui/react'

<EvokaiChat
  baseUrl="/agent"
  tokenUrl="/api/agent/token"
  title="Ada"
  theme={{ light: { brand: '#0b3d91' } }}
  toolLabels={{ order_get: 'Reading the order' }}
  onNavigate={(path, e) => { e.preventDefault(); router.push(path) }}
/>
```

`ref` gives the element: `open()`, `close()`, `toggle()`, `minimize()`, `send(text)`, `startVoice()`,
`highlight(target, label?)`, `isOpen`, `isSmall`, `layout`. The attributes below are props in camel case (`askSelection`,
`pageTools`, `layoutSwitch`).

## Attributes, properties, events

| Attribute | Default | Meaning |
| --- | --- | --- |
| `base-url` | | Where Evokai is mounted, base path included |
| `token-url` | | Your token endpoint (or the `getToken` property) |
| `conversations-url` | | Your conversation list (or `listConversations`); without one the history button is hidden |
| `title`, `app-name` | `Assistant`, none | The assistant's name (`{title}` in the texts) and your application's (`{app}`) |
| `locale` | `en` | `en` or `it` for the texts (other languages show English texts); speech rules and voices also in `es`, `fr`, `de`, `ro`, `sv` |
| `theme` | `evokai` | A preset (`evokai` or `neutral`) or, as a property, a `Theme` object |
| `unstyled` | | Drop the default look; only the tokens and a reset remain (see [Skins](#skins)) |
| `scheme` | system | `light` or `dark` |
| `position` | `bottom-right` | `bottom-left` moves the launcher and the panel, and mirrors the bubble |
| `orb-images` | | Images per chat state in place of the orb (JSON, see [Your own orb](#your-own-orb)) |
| `voice` | on | `off` hides voice mode |
| `regenerate` | on | `off` hides the regenerate button under the last answer |
| `free-answer` | `agent` | `always`: every question card has a field for an answer of the person's own (`agent`: only when the agent asks for one) |
| `steps` | `all` | `compact`: the steps are one thread, open while the agent works and then one line («3 steps in 8 s») above the answer, which opens them |
| `layout` | `float` | `side` or `wide`: [how the open panel sits](#three-shapes-of-the-panel) |
| `layout-switch` | on | `off` takes the shapes out of the header menu |
| `small` | | The [small mode](#one-orb-five-views) is on (reflects `minimize()`) |
| `greeting` | from the texts | The line over an empty conversation |
| `ask-selection` | | A question can be asked about the text selected on the page |
| `page-tools` | | The component answers `read_page` and `show_on_page` ([the page under the chat](#the-page-under-the-chat)) |
| `developer` | | The [developer panel](#the-developer-panel), when the session token allows it too |
| `form-selector` | | The `<form>` of the page the agent helps fill in ([the page under the chat](#the-page-under-the-chat)) |
| `shortcut` | `j` | Ctrl/⌘ + this key toggles the panel; `none` |
| `storage-key` | `evokai` | Remembers the open conversation (and the «Interrupt by speaking» choice, the shape and the width of the panel) in this browser; empty: nothing |
| `page-context` | on | `off`: no page text is sent with messages |
| `page-selector` | `main` | The element whose text is the page (the components are never part of it) |
| `open` | | The panel is open (reflects `open()`/`close()`) |

Properties: `getToken(ctx)`, `session` (an `EvokaiSession` of yours), `listConversations()`, `getPage()` (or `null`),
`theme`, `strings` (any text, see `Strings`), `toolLabels` (a map or a function), `formatValue(value, unit, locale)`
(how chart values are written: plain numbers by default, `pct` with a percent sign, `ms` as a duration (850 ms, 4.3 s); units such as `eur` are your
application's business figures, never Evokai's costs), `voiceOptions` (microphone sound, rate, barge-in), `skin`
(your CSS inside the component), `icons` (replaced icons), `tools` (your [client tools](#your-client-tools-and-tool-cards))
`toolRenderers` (your own tool cards), `form` (the page's form, a `<form>` or a `PageForm`) and `fetcher`.

### The developer panel

For who integrates the chat: what arrives and what is sent, in the chat itself. It needs both the attribute on the page
(`<evokai-chat developer>`, React: `developer`) and a session token minted with `developer: true`, so it never shows to
the people your backend does not choose:

```ts
await evokai.mint({ subject: user.id, agent: 'assistant', developer: user.isDeveloper })
```

A bar over the message box opens five views: **Events** (every event of the session, with its time), **Tools** (your
client tools with their arguments and results, the service's with name and status), **Sent** (the last message as it left,
with the page and the form), **Errors** and **Times** (first event, first text, end, for each message). «Copy all» puts
everything in the clipboard, for a report. It holds only what the browser receives or sends anyway: no prompt, no tool
output of the service, never the session token. It is kept in the page's memory (the last 300 events) and its code is
downloaded only when it may show. To build your own, `session.on('*')` has the events and `session.onRequest(fn)` the
body of each message.

### Your client tools and tool cards

`tools` answers the agent's [custom client tools](https://giordyfish.github.io/evokai/client-tools/); `toolRenderers`
draws a tool's activity with your own element instead of the default line (server, MCP and client tools alike;
`ui_chart` and `ui_diagram` replace the built-in visuals). A card gets only what the events carry: a client tool's
arguments and the result your handler returned, a server tool's name and status (and its arguments as the model
writes them, for an agent with `show_tool_args`: `status` is then `args`, `waiting` or `skipped` until it runs).
Return `null` to keep the default. A tool step never shows a raw name: Evokai's own tools (`run_code`, `code_run`, `skill_run`, `skill_load`,
`knowledge_search`) have labels in the texts when `toolLabels` gives none, any other tool shows `toolGeneric`, and
the name stays in `data-tool`; the same step repeated one after another is one line with a count
(`toolRepeated`, `data-count`). A step that was running when the person stopped the turn says so (`toolStopped`,
`data-status="stopped"`), and one that failed and then worked says that instead (`toolRetried`,
`data-status="retried"`). With `steps="compact"` (React: `steps="compact"`) the steps (tool lines and page moves, not
tools drawn by `toolRenderers`) make one thread, open while the agent works; then a button with `aria-expanded` opens
it (`stepOne`, `stepsCount`, `stepsTime`). `evokai types --agent <name>` writes the arguments' and results' TypeScript
types of an agent's tools ([streaming](https://giordyfish.github.io/evokai/streaming/)).

```js
chat.tools = { kiosk_light: ({ on }) => lights.set(on) }
chat.toolRenderers = {
  kiosk_light: (part) => {
    const card = document.createElement('my-light-card')
    card.state = part.status === 'done' ? part.result : null
    return card
  },
}
```

The regenerate button under the last answer appears while the service says it can be regenerated
(`ChatMessage.regenerable`); `regenerate="off"` (React: `regenerate={false}`) hides it.

A question card shows the whole question and one option per row (long ones wrap). When the agent offers a free
answer, or always with `free-answer="always"` (React: `freeAnswer="always"`), its last row is a field for an answer
of the person's own. The option the person picks shows in the conversation as their message, like a typed one (the
`user-bubble` part, with `data-answer`).

Events (bubbling, composed): `evokai-open`, `evokai-close` (also when voice is minimized), `evokai-small`
(`detail.small`), `evokai-layout` (`detail`: `layout` and `space`, the room taken in px), `evokai-event` (every session event, `detail` is the
event), `evokai-navigate` (`detail.path`, cancelable: by default a relative path is opened with `location.assign`;
call `preventDefault()` and route it yourself in a single-page application), `evokai-voice-end`.

`<evokai-voice>` takes the same configuration, or `for="<id of an evokai-chat>"` to continue that panel's
conversation. `start()` (from a click: the microphone needs a user gesture) opens the stage; `stop()` closes it.

## Interface components

An agent with [interface components](https://giordyfish.github.io/evokai/components/) on answers with forms, tables,
calendars, orders and the rest of the fifty; the panel draws them with your theme. The code of a group is downloaded when
one of its components first appears. To have them all in the first download, or in a single file:

```js
import '@evokai/evokai-ui'
import '@evokai/evokai-ui/components'
```

`toolRenderers` replaces one (`component_map`), or draws one of your own. Parts: `component` and `component-<name>`,
`component-row` (several cards side by side), `component-text` (what could not be drawn, in words). Their texts are
`strings.components` (see `ComponentWords`).

## Citations

When an agent searches its knowledge bases, the service sends a `citation` event for each passage it found and the
answer cites them as `[1]`, `[2]`. The panel draws each marker of a known citation as a superscript number (a link to
the document when the citation has an address: the application's own link, or a signed, short-lived link to the file)
and shows the passage over it on hover and keyboard focus. Under the answer one line with the sources' numbers opens
them: the document's title, its page and section, and the start of the passage. Markers without a citation stay as text. Texts: `sources`, `sourcePage` and `searching` (the label of the
search while it runs); parts: `citation`, `sources`, `source`. Both schemes use the theme's tokens (`muted`, `brand`,
`border`, `subtle`).

## Connections

When the application configured and granted a provider people can connect (Microsoft 365, Google Workspace: see the
service's `docs/connectors/connections.md`), the header menu also offers **Connections** («Collegamenti» in Italian),
next to the memory entry. The view, built like the memory view, lists each provider with its state (connected,
expired, not connected), the account, what the agent may use with it and when it last did, with **Connect** (the
provider opens in a new window; the list is read again when it closes) and **Disconnect** (after a confirmation: the
person's tokens are deleted). When a tool needs a provider the person has not connected, the answer carries a card
(«Connect Microsoft 365») whose button starts the connection the same way. Texts: `connectionsMenu`,
`connectionsTitle`, `connectionsIntro`, `connect`, `disconnect`, `connectCardTitle`, `connectCardText` and the others
starting with `connection`.

## Attachments

When the session takes files (the agent's `attachments` and the application's grant, see
[attachments](../../docs/attachments.md)), the composer shows a paper clip, and files can also be dropped on it or
pasted. Each file waits as a preview, removable, until the message is sent. The panel checks the kinds, size and count
the session announces and says why it refuses a file; the service checks again, reading the kind from the bytes. A
question shows its files: images as thumbnails (fetched with the session token), documents by name.

## Memory

When the application has long-term memory (`memory_mode` `ask` or `on`), the header gets a menu (the `⋯` button) with
**«What {title} remembers»** («Cosa ricordo di te» in Italian). The entry is hidden when the mode is `off` (or the
service does not report memory). The view replaces the conversation in the panel until the person goes back (the
arrow, or Escape):

- What is remembered, grouped by kind: how the person likes answers (`preference`), their work (`semantic`) and past
  conversations (`episodic`, short summaries of finished conversations). Each memory shows its text and a light line
  with its date and «edited by you» when the person rewrote it.
- **Edit** in place (Enter saves, Shift+Enter is a new line, Escape cancels). When the service refuses the text
  (instructions, secrets or personal data: `memory_refused`) the reason is said in plain words under the box.
- **Delete** one memory, or **Forget everything** after a confirmation.
- **Turn off memory**, after a confirmation that says it deletes everything; a person who said no (or turned it off)
  sees that memory is off for them and can **Turn on memory** again.

With `memory_mode: ask` and no answer yet, the panel asks once, after the first answer, in a small card above the
message box: «May I remember things about your work to help you better? You can see, change or delete them at any
time.» with «Yes» and «No thanks». The card never blocks the conversation; the answer goes to the service
(`memoryConsent`), and it is also kept in this browser (under `<storage-key>.memoryAnswered`) so the card does not come
back. A no deletes what was remembered. An application that asks in its own interface passes the answer when it
mints the token instead (`memoryConsent` on `POST /v1/session-tokens`, see the [client](../typescript/README.md)).

Texts: the `memory*` keys of `Strings` (and `menu`, `retry`). Icons: `more`, `back`, `memory`, `edit`, `trash`. Parts:
see the list under [Skins](#skins). Everything is drawn with the theme's tokens (`muted`, `border`, `subtle`, `brand`,
`danger`), so it follows skins and both schemes.

## Theming

Two presets are built in: `evokai` (violet, the default) and `neutral` (greys for surfaces and text, a single sober
accent, light and dark palettes, and a grey orb):

```html
<evokai-chat base-url="/agent" token-url="/api/agent/token" theme="neutral"></evokai-chat>
```

The same as a property: `chat.theme = 'neutral'` (or `theme="neutral"` on `<EvokaiChat>`).

Everything is a CSS custom property, so your stylesheet can theme the components:

```css
evokai-chat, evokai-voice {
  --evokai-brand-light: #0b3d91;  --evokai-brand-dark: #8fb3ff;   /* or --evokai-brand for both schemes */
  --evokai-accent: #ff6b35;
  --evokai-font: "Inter", system-ui, sans-serif;
  --evokai-radius: 14px;
  --evokai-orb-ink: #06173a;  --evokai-orb-main: #0b3d91;  --evokai-orb-light: #8fb3ff;  --evokai-orb-glow: #fff4ec;
}
```

Colours: `surface`, `muted`, `text`, `subtle`, `border`, `brand`, `on-brand`, `accent`, `danger`, `veil` (the voice
stage's backdrop) and `series-1` to `series-5` (charts), `ok` and `warn` (states in the interface components), each as `--evokai-<name>`, `-light` or `-dark`; `aurora-1` to
`aurora-3` colour the glow behind the header. `--evokai-launcher-bottom` and `--evokai-launcher-side` (`24px`) move the
launcher off what your page keeps in that corner. Custom properties are inherited, so they can point at your own design
tokens (`--evokai-surface: var(--background)`) and follow your light and dark themes. The same as an object:

```ts
chat.theme = {
  scheme: 'auto',
  light: { brand: '#0b3d91', onBrand: '#fff', accent: '#ff6b35' },
  dark: { brand: '#8fb3ff', onBrand: '#06173a' },
  font: 'Inter, sans-serif',
  radius: '14px',
  logo: '/logo.svg',            // shown in the header instead of the small orb
  orb: { ink: '#06173a', main: '#0b3d91', light: '#8fb3ff', glow: '#fff4ec' },
}
```

A page with a strict `Content-Security-Policy` needs no `style-src 'unsafe-inline'`: where a `<style>` is not allowed the
look goes in a constructed stylesheet.

A brand theme belongs to the application (its stylesheet or its code), not to this package.

## Skins

Tokens change colours and fonts. For a different look altogether, keep every behaviour (streaming, tools, charts,
questions, confirmations, usage, history, dictation, voice) and redraw the components:

- **Parts.** Every element worth styling has a stable `part` name. From your page: `evokai-chat::part(user-bubble)`.
  Inside a skin: `[part~="user-bubble"]`. Class names are internal and may change; parts do not.
- **Skin.** `chat.skin = css` (a string or a list; React `skin`) puts your CSS inside the component's shadow root. The
  default look sits in the cascade layer `evokai`, so a skin always wins over it whatever its selectors, and can reach
  what `::part()` cannot (the Markdown inside an answer, the cards, the voice stage).
- **Unstyled.** With the `unstyled` attribute (React `unstyled`) the default look is dropped: only the tokens, a reset
  and the behaviour remain, and the skin draws everything.
- **State on the host.** `data-phase` (`idle`, `listening`, `thinking`, `speaking`, `interrupted`), `data-busy`,
  `data-voice`, `data-dictating`, `data-layout` (`float`, `side`, `wide`), `data-view` (`closed`, `chat`, `small`,
  `voice`, `minimized`) and `data-orb` (`launcher`,
  `head`, `center`, `flying`) are kept on the element: `evokai-chat[data-phase=speaking]::part(title)`, or
  `:host([data-busy]) ...` in a skin.
- **The conversation's state, for slotted content.** `data-state` on the host says in one word what the conversation is
  doing: `idle`, `listening` (voice mode listens, or the person dictates), `thinking`, `tool` (a tool runs), `confirm`
  (a change waits for the person's answer), `speaking` or `done` (the turn ended). Each change also fires a
  `statechange` event (`detail: { state, previous }`), so a figure of your own in a slot can follow the conversation;
  `chatState` and `fromEvent` (exported) compute it from a controller and its events.
- **Slots.** A child with `slot="orb"` replaces the travelling orb everywhere (see [Your own orb](#your-own-orb)).
  Children with `slot="launcher"` (the launcher's content), `slot="avatar"` (the header's
  orb or logo), `slot="empty"` (above the starter questions) or `slot="stage-orb"` (the sphere of voice mode) replace
  or add to those places (where a slot is filled, the travelling orb hides while it rests there); in React pass them as children. The element's `controller` gives your own pieces the state
  and the voice signals.
- **Icons.** `chat.icons = { up: '<svg ...>...</svg>', mic: '<path d="..."/>' }`: a whole SVG, or its content drawn in
  a 24 by 24 box with `currentColor`. Names: `history`, `plus`, `x`, `mic`, `wave`, `up`, `stop`, `thumbUp`,
  `thumbDown`, `more`, `back`, `memory`, `edit`, `trash`, `keyboard`, `side`, `float`, `wide`,
  `chat`, `copy`, `check`, `down`, `minimize` and `restore` (one family: an arrow
  into the orb's corner and out of it), `chart` (the bubble's chart chip), `clip` (attach files), `download` and the
  kinds of a file the agent made: `fileSheet`, `fileDoc`, `fileSlides`, `filePdf`, `fileCsv`, `fileImage`, `fileOther`.

Parts: `root`, `dock` (the launcher with the bubble and its buttons), `launcher`, `orb` (the travelling orb, with
`data-kind` = `orb`, `element` or `images`), `orb-image` (the image of an orb made of images, with `data-state`),
`orb-slot` (its three resting places, with `data-rest` and, where it rests, `data-here`), `panel` (with `data-box`
and `data-layer`), `aurora`, `header`, `avatar` (a logo), `title`, `tagline`, `usage`, `usage-tip`,
`header-buttons`, `header-button` (with `menu-button`, `history-button`, `new-button`, `close-button` and,
in voice mode, `minimize-button`), `menu`,
`menu-item` (with `memory-menu-item`, `connections-menu-item`, `layout-menu-item` or `small-menu-item`), `history`, `history-item`,
`messages`, `starters`, `starter`, `message` (with `user-message` or `assistant-message`), `user-bubble` (with
`data-answer` when it is a chosen option), `markdown`, `citation` (a `[n]` marker, in superscript), `citation-card` (its passage, on hover and focus), `sources` (the list under an answer) and
`source` (one entry, with `data-index`), `steps` (the block of `steps="compact"`, with `steps-toggle` and
`steps-list`), `tool` (with `data-status`) and `tool-args` (the arguments an agent with
`show_tool_args` shows), `reasoning` (the collapsed reasoning of an agent with `show_reasoning`), `navigation`,
`error`, `chart`, `file` (a file the agent made, with `data-kind` = `sheet`, `doc`, `slides`, `pdf`, `csv`, `image`
or `other`), `file-name`, `file-info`, `file-download` (its button), `file-error` (when it can no longer be saved),
`card` (with `ask-card`, whose options are `ask-option` and whose free answer is `ask-free`;
`confirm-card`, `approval-card` or `connect-card`, whose button is `connect-button`), `confirm-reason` (why an item waits, when an
ask rule asked), `edit-message` (the button that edits the last question while it can be rewritten), `editing` (the
notice while it is being edited),
`feedback`, `thinking`, `notice`, `composer`, `field`, `input`, `composer-button` (with `attach-button`,
`dictate-button`, `voice-button`, `send-button`, `stop-button`); attachments: `attachments` (the files waiting to
be sent), `attachment-preview`, `attachment-remove`, `attachment-error`, `user-attachments` (the files of a question,
inside its bubble), `user-attachment`; voice mode (the layer inside the panel, and the full-screen stage of
`<evokai-voice>`): `stage`, `stage-orb`, `stage-status`, `stage-notice`, `subtitles`, `said`, `to-say`,
`stage-controls`, `stage-button` (with `keyboard-button`, `mute-button`, `end-button`), `talk-over`, `stage-cards`,
`stage-card`; minimized voice: `voice-bubble` (with `data-phase`), `voice-bubble-status`, `voice-bubble-text`,
`voice-bubble-chart`, `voice-bubble-open`, `voice-bubble-file` (the latest answer's file, a `file` card), `voice-actions`, `voice-action` (with `mute-action`, `restore-action`,
`end-action`); the closed launcher: `launcher-actions` (with `voice-mini-action`, `small-action`), `unread` (the dot of an
answer that arrived); small mode: `small-bubble`, `small-answer`, `small-composer`, `small-input`, `small-send`,
`small-stop`, `close-small-action`; the shapes: `layout-menu-item`, `edge` (what is dragged to widen the panel); quotes:
`ask-selection` (the button on the page), `quote` (in the message box), `user-quote` (in the conversation); `greeting`,
`copy` (copies an answer); memory: `memory-view`, `memory-back`, `memory-title`, `memory-group` (with `data-kind`),
`memory-item` (with `data-kind` and `data-id`), `memory-text`, `memory-meta`, `memory-edit`, `memory-editor`,
`memory-input`, `memory-save`, `memory-cancel`, `memory-delete`, `memory-error`, `memory-empty`, `memory-off`,
`memory-forget-all`, `memory-consent` (turn memory on or off, with `data-action`), `memory-confirm` (an inline
confirmation) and `memory-confirm-yes` (its action), `memory-ask` (the consent card) with `memory-ask-yes` and
`memory-ask-no`, `memory-note` (the short note after the answer, also a `notice`); connections: `connections-view`,
`connections-back`, `connections-title`, `connections-list`, `connection-item` (with `data-provider` and
`data-status`), `connection-name`, `connection-state`, `connection-meta`, `connection-families`, `connection-waiting`,
`connection-connect`, `connection-disconnect`, `connection-confirm` and `connection-confirm-yes`, `connection-error`,
`connections-empty`, `connections-error`.

```css
/* A page stylesheet: square bubbles in the brand's ink, a serif title, a glow while the agent speaks. */
evokai-chat::part(user-bubble) { border-radius: 4px; background: #101820; color: #f2efe6; }
evokai-chat::part(title) { font-family: "Fraunces", serif; }
evokai-chat[data-phase=speaking]::part(launcher) { box-shadow: 0 0 0 6px rgb(255 200 0 / .3); }
```

## Texts

English and Italian are built in (`strings.en`, `strings.it`); `strings` overrides any of them:

```ts
chat.strings = { tagline: 'Here to help', placeholder: 'Ask {title} about your orders…' }
```

## Accessibility

The launcher and every control have names; the panel is a non-modal dialog and the message list a live log; Escape
closes the panel and Ctrl/⌘+J toggles it; question cards answer to keys 1 to 5. The header menu opens with Enter,
Space or the down arrow, moves with the arrows, Home and End, and Escape closes it (not the panel) and gives the focus
back to its button. In the memory view the focus moves to its title; Escape cancels an edit or a confirmation first,
then goes back to the conversation. Voice mode inside the panel is not modal (the page stays usable): the focus moves
to its controls, Escape ends voice mode and gives the focus back to the voice button (the keyboard button gives it to
the message box); the status and the subtitles are announced, in the panel and in the minimized bubble. Minimizing and
ending voice from the orb give the focus to the launcher (small mode gives it to its message box), whose buttons come up with keyboard focus too. The
full-screen stage of `<evokai-voice>` is a modal dialog: the focus stays inside (Tab cycles), Escape ends voice mode.
With `prefers-reduced-motion` the orb draws one still frame, nothing hops and nothing animates.

## Develop

```bash
npm run demo        # a sample page against a local Evokai (see below)
npm test            # vitest (jsdom): markdown, theme, texts, the elements against a fake Evokai, the React wrapper
npm run build       # ESM + types; fails when the bundle size budget is exceeded
npm run smoke       # Playwright against the running demo (light, dark, a custom theme), screenshots in test-results/
node e2e/shapes.mjs [folder]   # the shapes of the panel, small mode, the mark on the page, offline (demo/fake.html)
node e2e/drawings.mjs [folder] [chromium,webkit]      # every drawing and component at 39 widths and 3 text sizes: no text over another, cut or outside
node e2e/components.mjs [folder] [chromium,webkit]    # after a build: the components in the chat, with a strict CSP, by pieces and as one file
node e2e/voice-panel.mjs [folder] [--skin look.mjs]   # every view and the orb between places, offline (demo/fake.html)
```

The demo plays your backend: it mints tokens with a server key for a demo user.

```bash
EVOKAI_URL=http://localhost:8787/agent EVOKAI_SERVER_KEY=evk_srv_... EVOKAI_AGENT=assistant \
VITE_EVOKAI_URL=http://localhost:8787/agent npm run demo      # http://localhost:5174 (add it to the allowed origins)
```

**Size budget** (gzip, checked by `npm run build`): everything a page downloads for the chat, the components with Preact
and the headless client, stays under 150 KB (today about 113 KB, of which the client is about 50 KB). The build also says
when a release adds more than 5 KB to the last one, so the pull request can explain why. The in-browser neural voice, its
runtime and the interface components (about 36 KB for all fifty) load on demand and are never part of these.
