/**
 * Shapes shared by every entry point: the request bodies come from the generated OpenAPI types; the events and the
 * visuals are the server's stream contract (src/evokai/sessions/turns.py, src/evokai/tools/visuals.py), which the
 * OpenAPI schema describes only as free-form objects.
 */
import type { components } from '../generated/openapi'

type Schemas = components['schemas']

export type TokenRequest = Omit<Schemas['TokenRequest'], 'actor' | 'tags'> & { actor?: 'agent'; tags?: string[] }
export type SubjectLimits = Schemas['SubjectLimits']
export type Consent = Schemas['Consent']
export type ChatBody = Schemas['ChatBody']
export type ChatResult = Omit<Schemas['ChatResult'], 'events'> & { events: EvokaiEvent[] }
export type HistoryMessage = Schemas['HistoryMessage']
export type PageContext = Schemas['PageContext']
export type AgentDef = Schemas['AgentDef']
/** Wait phrases of an agent (`voice.wait_phrases`) or an application: a field left out is inherited. */
export type WaitPhrases = Schemas['WaitPhrasesDef']
/**
 * An ask rule (`evokai.guard.ask`): calls of `action` (and, with `argument`, those whose value, or URL host with
 * `part: 'host'`, matches `resource`) wait for the person's confirmation. Patterns are whole values with `*` and `?`;
 * in each list (deployment, application, agent) the last rule that matches wins, and a call asks when any list says
 * so. `effect` is `ask` or `default` (cancels an `ask` above it in the same list) only: a rule never removes a
 * confirmation of another list nor of a tool that changes data.
 */
export type AskRule = Schemas['AskRule']
/** A rename, a new description, or both (what is left out stays). */
export interface ResourcePatch {
  name?: string
  description?: string
}
/** What a rename or a new description did. */
export interface Renamed {
  /** The stable id (unchanged). */
  id: string
  name: string
  description: string
  /** The old name, when it changed. */
  before?: string
  /** What followed the new name, one line each (`agent desk: new version 1a2b3c`). */
  references: string[]
}
/** An agent as the admin API lists it: its definition, active version, stable id and description. */
export type AgentItem = AgentDef & {
  version: string
  /** The agent's stable id, the same on every version: it never changes, a rename included. */
  id?: string
  /** What the agent is for (kept with the agent, not in its definition: no new version). */
  description?: string
  /** Who saved the active version: `config` (the config file), `operator`, or an admin key's id. */
  createdBy?: string | null
}
export type AppPatch = Omit<Schemas['AppPatch'], 'messages'> & { messages?: Partial<Record<LimitMessageKey, string>> | null }
export type KeyRequest = Schemas['KeyRequest']
export type McpServerBody = Schemas['McpServerBody']
export type SkillBody = Schemas['SkillBody']
export type VoiceBody = Schemas['VoiceBody']
export type Offer = Schemas['Offer']
export type OfferData = Schemas['OfferData']
export type Answer = Schemas['Answer']

export type VoiceEngineKind = 'browser' | 'server'

/**
 * Where a turn stands, for an interface to show: `idle` (nothing happening), `listening` (voice is waiting for the
 * user), `thinking` (a turn runs), `speaking` (the agent's voice plays), `interrupted` (a turn was just cut off).
 */
export type TurnPhase = 'idle' | 'listening' | 'thinking' | 'speaking' | 'interrupted'

/** What a voice engine reports to the session to derive the phase. */
export type VoiceActivity = 'listening' | 'speaking'
export type ChatMode = 'text' | 'voice'

/** What `POST /v1/session-tokens` returns. */
export interface SessionToken {
  token: string
  /** Unix seconds. */
  expiresAt: number
  conversationId: string
  voiceEngine: VoiceEngineKind
  /** Where the conversation lives: in Evokai, or kept by the application. */
  storageMode: StorageMode
  /** What the conversation answers from (services older than 0.24 leave it out). */
  environment?: Environment
  /** The subject's shares of the caps at minting time. */
  usage: UsageShares
  /** The agent's starter questions, to show before the first message. */
  suggestions?: string[]
  /** Whether memory is on for the person, and whether the chat panel should ask them. */
  memory?: MemoryState
}

export type StorageMode = 'evokai' | 'external'
/** Which version of an agent answers: what everybody gets, or the one being tried. */
export type Environment = 'production' | 'test'

// ── visuals ─────────────────────────────────────────────────────────────────────────────────────────────────────

/** `ms`: a duration in milliseconds (written in seconds from one second up). */
export type Unit = 'eur' | 'count' | 'pct' | 'ms'
export type ChartType = 'bar' | 'column' | 'line' | 'area' | 'donut' | 'stacked' | 'kpi'
export interface Point { label: string; value: number }
export interface Series { name: string; points: Point[] }
export interface KpiItem { label: string; value: number; unit: Unit; delta: number | null; note: string }
export interface XYChart {
  type: 'bar' | 'column' | 'line' | 'area'
  title: string
  subtitle: string
  unit: Unit
  points: Point[]
  highlight: string | null
  name: string
  compare: Series | null
}
export interface ShareChart { type: 'donut' | 'stacked'; title: string; subtitle: string; unit: Unit; points: Point[] }
export interface KpiChart { type: 'kpi'; title: string; subtitle: string; items: KpiItem[] }
/** A picture the agent's code drew in the sandbox (`code_run`): PNG or JPEG, base64, at most 512 kB. */
export interface ImageChart { type: 'image'; title: string; subtitle: string; mediaType: 'image/png' | 'image/jpeg'; data: string }
export type Chart = XYChart | ShareChart | KpiChart | ImageChart

export type StepState = 'done' | 'current' | 'todo'
export interface StepsDiagram { kind: 'steps'; title: string; steps: Array<{ label: string; note: string; state: StepState }> }
export interface TreeDiagram {
  kind: 'tree'
  title: string
  root: { label: string; note: string }
  children: Array<{ label: string; note: string }>
}
export interface CompareDiagram {
  kind: 'compare'
  title: string
  columns: [string, string]
  rows: Array<{ label: string; left: string; right: string; differs: boolean }>
}
export type Diagram = StepsDiagram | TreeDiagram | CompareDiagram

/**
 * A file the agent made in its code sandbox for the person (Excel, Word, PowerPoint, PDF, CSV, PNG). `path` is a
 * short-lived bearer link for this one file, relative to the API base (the session's `baseUrl`); `url` is the same link
 * absolute when the service knows its own address (else null); `expiresAt` is when the link stops working (epoch
 * seconds). A GET of the link answers the bytes as a download. Ask for a fresh link with `EvokaiSession.fileLink`, or
 * let `EvokaiSession.downloadFile` decide. A file from the history (a reloaded conversation) has no link at all: only
 * `id`, `name`, `mediaType` and `size`; `downloadFile` and `fileHref` ask for one.
 */
export interface MadeFile {
  id: string
  name: string
  mediaType: string
  size: number
  /** Absent in history. */
  path?: string
  /** Absent in history. */
  url?: string | null
  /** Absent in history. */
  expiresAt?: number
}

// ── events ──────────────────────────────────────────────────────────────────────────────────────────────────────

/** Every streamed event carries the turn it belongs to and a per-session sequence number (for replay). */
export interface EventMeta {
  turnId?: string | null
  seq?: number
}

export interface ConversationEvent extends EventMeta {
  type: 'conversation'
  id: string
  turnStarted?: boolean
  /** The server says the wait phrases of this turn (`say` with `filler`): a client does not say its own. */
  waitPhrases?: boolean
}
export interface TextEvent extends EventMeta { type: 'text'; delta: string }
/**
 * Voice mode only: a speakable segment, numbered from 0 within the turn. `text` is what is shown; `spoken`, present only
 * when it differs, is what the speech engine says (numbers in words: «1.000» is shown, «mille» is said).
 */
/** A cue of the answer (`{wave}`, `{point:left}`) on a spoken segment: `at` is the offset in `text`, `spokenAt` in `spoken`. */
export interface SayMark {
  name: string
  arg?: string
  at: number
  spokenAt?: number
}
/**
 * A spoken segment (voice mode). `text` is the subtitle; `spoken` what the voice says, when it differs (numbers in
 * words); `tagged` the spoken form with its speech tags (`[laughs]`), for engines that perform them; `marks` the
 * cues. An empty `text` carries only cues (the answer ended on them): nothing to speak.
 */
export interface SayEvent extends EventMeta {
  type: 'say'
  index: number
  text: string
  spoken?: string
  tagged?: string
  marks?: SayMark[]
  /** The segment as the model wrote it (Markdown, markup, identifiers), when it differs from `text`. */
  raw?: string
  /**
   * A wait phrase («One moment, I'm checking.»), said while the person waits: speak it, never show it as the answer
   * or keep it in a transcript. It is not in the `text` events or the conversation.
   */
  filler?: boolean
}
/** The delimiters of the answers' inline markup (`docs/markup.md`), to hide it in what a chat shows. */
export interface MarkupView {
  cue?: { open: string; close: string }
  speech?: { open: string; close: string }
}
/**
 * A tool call. `start`, then `done` or `error` when it runs. For an agent that shows its tools' arguments
 * (`show_tool_args`), a call first comes with `status: 'args'` and the arguments written so far (`args`, the object
 * parsed as far as it goes, through the output checks), then starts, or waits for the person's confirmation
 * (`waiting`: a `confirm` event follows) or does not run (`skipped`). `id` (the call) ties a call's events together.
 */
export interface ToolEvent extends EventMeta {
  type: 'tool'
  name: string
  status: ToolStatus
  id?: string
  args?: Record<string, unknown>
  /** A provider's built-in tool (web search, code execution). */
  builtin?: boolean
}
/** `stopped`: running when the person stopped the turn (set by the client on a stop; the service never sends it). */
export type ToolStatus = 'start' | 'done' | 'error' | 'args' | 'waiting' | 'skipped' | 'stopped'
/**
 * A piece of the model's reasoning while it works, for an agent that shows it (`show_reasoning`): a summary from most
 * providers, through the output checks. Consecutive pieces make one block; show it collapsed.
 */
export interface ReasoningEvent extends EventMeta { type: 'reasoning'; delta: string }
export interface ChartEvent extends EventMeta { type: 'chart'; chart: Chart }
export interface DiagramEvent extends EventMeta { type: 'diagram'; diagram: Diagram }
/**
 * A part of the answer made of data (`docs/components.md`): a table, a form, a calendar. `props` were checked by the
 * service against the component's schema and hold what it computed (totals, changes); a component inside another is
 * `{component, props}` in its `children`. `text` says the same in words: show it when you do not draw `component`.
 */
export interface ComponentEvent extends EventMeta {
  type: 'component'
  id: string
  component: string
  props: Record<string, unknown>
  text: string
  /**
   * The addresses in `props` that a page may load by itself (a picture, a film): of the application's own domains. Any
   * other address waits for the person's press, whoever draws the component: loading it can carry data out.
   */
  load?: string[]
}
/** The agent gives the person a file it made (`MadeFile`): show it with a download button. Kept in history like `chart`. */
export interface FileEvent extends EventMeta { type: 'file'; file: MadeFile }
export interface AskEvent extends EventMeta {
  type: 'ask'
  askId: string
  question: string
  options: string[]
  multiple: boolean
  other: boolean
}
export interface NavigateEvent extends EventMeta { type: 'navigate'; path: string }
/**
 * A custom client tool the agent called (`docs/client-tools.md`). With `wait`, the turn waits until the client posts
 * the result (`EvokaiSession.handleTool` does it for you); without, the model was already told `ok`.
 */
/**
 * One tool's activity as a page draws it (`EvokaiSession.renderTool`, `<evokai-chat>` `toolRenderers`): only what the
 * events already carry. A server or MCP tool has its name and status (never its output, and its arguments only for an
 * agent that shows them, `show_tool_args`: then `status` may also be `args`, `waiting` or `skipped`, which mean it has
 * not run); a client tool also has its arguments and the result your own handler returned; `ui_chart` and
 * `ui_diagram` have the visual. `evokai types` gives the arguments' and results' types per tool.
 */
export interface ToolPart {
  name: string
  status: ToolStatus
  callId?: string
  args?: Record<string, unknown>
  result?: unknown
  error?: string
  /** `component_<name>`: the addresses in `result` the page may load by itself (`ComponentEvent.load`). */
  load?: string[]
}
export interface ClientToolEvent extends EventMeta {
  type: 'client_tool'
  callId: string
  name: string
  args: Record<string, unknown>
  wait: boolean
  /** A call that waits: the `callId`s of every call the turn waits for together. */
  batch?: string[]
  /** Stored messages only: how a call that waited ended (the page answered, or failed or never answered). */
  status?: 'done' | 'error'
}
/** The i18n key of why a call waits for the person (`confirmReasonText` turns it into a sentence). */
export type ConfirmReasonKey = 'confirm.why.writes' | 'confirm.why.rule' | 'confirm.why.manager' | 'confirm.why.policy'
/**
 * Why one call of a confirmation waits for the person: the tool changes data (`confirm.why.writes`), the security
 * policy forces it (`confirm.why.policy`), or an ask rule asked (`confirm.why.rule`, with the rule's id, its level and
 * its label in the application's language when it has one). `confirm.why.manager`: a rule sends the call to somebody
 * else once the person confirms it (`approval` events).
 */
export interface ConfirmReason {
  key: ConfirmReasonKey | (string & {})
  rule?: string
  level?: 'deployment' | 'application' | 'agent'
  label?: string
}
/** A field of a call in full, when the label of its confirmation shortens it. */
export interface ConfirmField { name: string; value: string }
/**
 * `why[i]` says why `items[i]` waits (absent from services before ask rules). `details[i]` holds the fields `items[i]`
 * shortens, in full: show them on demand (absent when every label is whole).
 */
export interface ConfirmEvent extends EventMeta { type: 'confirm'; actionId: string; items: string[]; why?: ConfirmReason[]; details?: ConfirmField[][] }
/** Where a call sent to a manager stands: `approved` waits for the person to run it, `unknown` was cut off. */
export type CallApprovalStatus = 'pending' | 'approved' | 'rejected' | 'expired' | 'withdrawn' | 'running' | 'done' | 'failed' | 'unknown'
/** A call of the conversation that a rule sent to a manager, as the person who asked sees it. */
export interface CallApproval {
  approvalId: string
  status: CallApprovalStatus
  tool?: string | null
  /** What the call does. */
  item: string
  /** The fields `item` shortens, in full. */
  details?: ConfirmField[]
  createdAt?: string | null
  /** Until when it can be decided, or run once approved. */
  expiresAt?: string | null
  decidedBy?: string
  decidedAt?: string | null
  comment?: string
}
/**
 * A call was sent to a manager, or its state changed in this turn. Decisions are taken outside the conversation:
 * `EvokaiSession` asks for them while one is pending (`approvals()`), and the person runs an approved call with
 * `EvokaiSession.confirm(approvalId, true)`, or gives it up with `false`.
 */
export interface ApprovalEvent extends EventMeta, CallApproval { type: 'approval' }
/**
 * Stored on the user message that answered a confirmation (history only, never streamed). `writes`: a tool that changes
 * data ran (the question can no longer be rewritten).
 */
export interface ConfirmedEvent extends EventMeta { type: 'confirmed'; approve: boolean; writes?: boolean }
/**
 * The last question was rewritten: the first event of the new turn after `conversation`. Drop what is shown of the
 * replaced turns (`replaced`, and the question `messageId` with everything after it). With external storage
 * `replacedFrom` is the index of the sent history the new messages replace from.
 */
export interface RewrittenEvent extends EventMeta {
  type: 'rewritten'
  replaced: string[]
  messageId?: string
  replacedFrom?: number
}
/** Shares of the caps after a model call: percentages only, never amounts. */
export interface UsageEvent extends EventMeta, UsageShares {
  type: 'usage'
}
/** Which cap blocked a turn, in the order the service checks them (the application's first, then month, week, day). */
export type LimitKind = 'app_month' | 'app_week' | 'app_day' | 'subject_month' | 'subject_week' | 'subject_day'
/** A cap's calendar window. */
export type CapPeriod = 'day' | 'week' | 'month'
/**
 * A turn blocked by a spending cap (the turn then ends with `done` reason `limit`). `message` says which cap and when it
 * resets; `resetsAt` (ISO time) is that reset. `limit: 'eval'` is an eval run's own budget (no `resetsAt`).
 */
export interface LimitErrorEvent extends EventMeta { type: 'error'; code: 'limit'; limit: LimitKind | 'eval'; message: string; resetsAt?: string }
/** Any other failure: `internal`, `model`, `empty`, `expired`… The message is safe to show. */
export interface OtherErrorEvent extends EventMeta { type: 'error'; code: Exclude<string, 'limit'>; message: string; limit?: undefined }
export type ErrorEvent = LimitErrorEvent | OtherErrorEvent
export type DoneReason =
  | 'end_turn' | 'confirm' | 'ask' | 'limit' | 'max_steps' | 'max_tokens' | 'cancelled' | 'empty' | 'expired' | 'model'
  | 'internal'
  | 'disconnected' | 'barge_in' | 'superseded' | 'closed'
export interface DoneEvent extends EventMeta {
  type: 'done'
  conversationId: string
  reason: DoneReason | (string & {})
  /** External storage: this turn's new messages, to append to the application's copy. */
  messages?: HistoryMessage[]
  /** External storage, a rewrite: drop the sent history from this index before appending `messages`. */
  replacedFrom?: number
  /** Whether the conversation's last question can still be rewritten (absent from older services). */
  rewritable?: boolean
  /** Whether the conversation's last answer can still be regenerated (`EvokaiSession.regenerate`). */
  regenerable?: boolean
  /** Up to three questions to go on with can be asked for (`EvokaiSession.followUps`; an agent with `follow_ups`). */
  followUps?: boolean
  /** The answer is being compared with what was read: `EvokaiSession` fetches the outcome (`source_check`). */
  sourceCheck?: 'pending'
}
/** Server voice: speech went off (provider failure); the session goes on in text. */
export interface SpeechEvent extends EventMeta { type: 'speech'; enabled: boolean; reason?: string; message?: string }

/** Where a cited passage is in its document. */
export interface CitationLocation {
  page?: number
  /** The last page, when the passage spans pages. */
  pageEnd?: number
  /** The heading path, e.g. `Titolo I > Art. 3`. */
  section?: string
  charStart: number
  charEnd: number
}
/**
 * A knowledge passage the answer may cite as `[index]`: sent when the agent's search finds it, before the text that
 * cites it. `url` is the application's address of the document (the base's link template) or a signed, short-lived
 * link to the file Evokai keeps (null when there is neither).
 */
export interface CitationEvent extends EventMeta {
  type: 'citation'
  index: number
  kb: string
  documentId: string
  title: string
  location: CitationLocation
  snippet: string
  url: string | null
}
/** Why a sentence is marked: no source says it, one says otherwise, a figure or date none has, a negation turned around. */
export type UnsupportedWhy = 'none' | 'contradicted' | 'number' | 'date' | 'negation'
/** A sentence of an answer that nothing read in the conversation supports, as written in it (Markdown included). */
export interface UnsupportedSentence {
  text: string
  why: UnsupportedWhy | (string & {})
  /** The citation that says otherwise, when there is one. */
  source?: number | null
}
/** Whether what was read supports an answer (`source_check` of the agent, mode `show`). */
export interface SourceCheck {
  /** `not_checked`: the comparison could not be made. It never means «supported». */
  status: 'pending' | 'checked' | 'not_checked'
  sentences: UnsupportedSentence[]
}
/** The outcome of an answer's comparison with its sources, after its `done` (and in a reloaded conversation). */
export interface SourceCheckEvent extends EventMeta, SourceCheck { type: 'source_check' }

/** A citation without its turn and sequence (server runs, the console's test search). */
export type Citation = Omit<CitationEvent, keyof EventMeta>

/**
 * The agent handed the conversation to another agent of the application (its definition lists it in `handoff_to`):
 * from the next turn `to` answers, with the conversation so far. `title` is the new agent's title, for the interface.
 */
export interface HandoffEvent extends EventMeta { type: 'handoff'; from: string; to: string; title: string; reason: string }

/** A provider the person can connect (Microsoft 365, Google Workspace) for the agent to act as them. */
export type ConnectionProvider = 'microsoft365' | 'google' | 'github' | 'linear' | 'notion' | 'slack'

/**
 * A tool needs the person to connect a provider first: show a card whose button starts the connection
 * (`EvokaiSession.startConnection`), then let them ask again.
 */
export interface ConnectEvent extends EventMeta { type: 'connect'; provider: ConnectionProvider; title: string; server: string }

export type EvokaiEvent =
  | ConversationEvent | TextEvent | ReasoningEvent | SayEvent | ToolEvent | ChartEvent | DiagramEvent | ComponentEvent | FileEvent | AskEvent | NavigateEvent
  | ConfirmEvent | ConfirmedEvent | ApprovalEvent | UsageEvent | ErrorEvent | DoneEvent | SpeechEvent | CitationEvent | HandoffEvent
  | ConnectEvent | RewrittenEvent | ClientToolEvent | SourceCheckEvent

export type EventType = EvokaiEvent['type']

/** Client-side: the turn phase changed (never sent by the service; emitted by `EvokaiSession`). */
export interface PhaseEvent {
  type: 'phase'
  phase: TurnPhase
  previous: TurnPhase
  /** The running (or last) turn, when known. */
  turnId: string | null
}

/** Everything `EvokaiSession.on` can deliver: the service's events plus the client's `phase`. */
export type SessionEvent = EvokaiEvent | PhaseEvent
export type SessionEventType = SessionEvent['type']

// ── session (browser) responses ────────────────────────────────────────────────────────────────────────────────

/** One cap as a browser sees it: its share and when it resets, never an amount. */
export interface CapShare {
  limit: LimitKind
  scope: 'application' | 'subject'
  period: CapPeriod
  usedPct: number
  leftPct: number
  /** The next reset (ISO time): 00:00 in the application's time zone. */
  resetsAt: string
}
/**
 * What a browser may know about spending: shares of the caps, never amounts.
 * `dayPct`/`weekPct`/`monthPct` are the subject's (null when there is no such cap); `companyPct` is the application's
 * month; `monthOut` is true when a monthly cap is reached; `out` when any cap is (nothing more until `resetsAt`).
 * `binding` is the cap that limits most (a reached one that resets last, else the highest share).
 */
export interface UsageShares {
  dayPct: number | null
  weekPct?: number | null
  monthPct: number | null
  companyPct: number | null
  monthOut: boolean
  out?: boolean
  binding?: CapShare | null
  resetsAt?: string | null
  caps?: CapShare[]
}
export interface MemoryFact { id: string; fact: string; kind?: MemoryKind }

/** What an agent remembers: how the person likes answers, a fact about their work, or a finished conversation. */
export type MemoryKind = 'preference' | 'semantic' | 'episodic'

/** Whether agents may remember things about the person: the application's mode and the person's answer. */
export interface MemoryState {
  mode: 'off' | 'ask' | 'on'
  consent: 'granted' | 'declined' | 'unknown'
  /** Memory is on for this person now. */
  active: boolean
  /** Ask the person once (mode `ask`, no answer yet). */
  ask: boolean
}

/** One memory, as the person sees and edits it. */
export interface Memory {
  id: string
  text: string
  kind: MemoryKind
  agent: string | null
  /** `agent` (the agent remembered it), `summary` (a finished conversation) or `person` (edited by the person). */
  source: 'agent' | 'summary' | 'person'
  createdAt: string | null
  updatedAt: string | null
  expiresAt: string | null
  lastUsedAt: string | null
  uses: number
}

export interface MemoryList {
  memory: MemoryState
  items: Memory[]
}

export interface SessionInfo {
  conversationId: string
  agent: string
  expiresAt: number
  usage: UsageShares
  memories: MemoryFact[]
  /** Whether memory is on for the person, and whether to ask them (null when the application is gone). */
  memory?: MemoryState | null
  /** The agent's starter questions, to show before the first message. */
  suggestions?: string[]
  /** The inline markup the agent may write (null without): `stripMarkup` hides it. */
  markup?: MarkupView | null
  /** The server speech engines the token chose, null for the deployment's defaults. */
  speech?: SpeechChoice | null
  /** What the person may attach to a message (`docs/attachments.md`); null when nothing. */
  attachments?: AttachmentOffer | null
  /** The token allows the chat's developer panel (`developer` at token mint). */
  developer?: boolean
}

/** The server speech engines of a session (`speech` at token mint). */
export interface SpeechChoice {
  tts: string | null
  stt: string | null
}

/** The files a session accepts: kinds read from the bytes, sizes in bytes. */
export interface AttachmentOffer {
  kinds: string[]
  mediaTypes: string[]
  maxFileBytes: number
  maxFiles: number
}

/** A file attached to a question: `id` once the service keeps it, `url` a local preview of an image just sent. */
export interface AttachmentRef {
  id?: string
  name: string
  mediaType: string
  size: number
  url?: string
}

/**
 * A stored message. `events` is what the person was shown with it: since services with ordered parts, every event that
 * drew something (`text` with the deltas joined, `tool` with its last status, `client_tool`, `chart`, `diagram`,
 * `file`, `ask`, `navigate`, `connect`, `confirm`, `approval`, `citation`, `handoff`, `error`) in the order it was shown, so
 * `fromStored` rebuilds the conversation as it looked live. Older messages have no `text` event: their `text` goes before their events.
 */
export interface StoredMessage {
  id: string
  /** The turn that stored it (absent from older services): a turn's assistant messages are shown as one. */
  turnId?: string | null
  role: 'user' | 'assistant'
  text: string
  events: EvokaiEvent[]
  feedback: number | null
  interrupted?: boolean
  /** User messages: whether this is the last question and can still be rewritten (`EvokaiSession.rewrite`). */
  rewritable?: boolean
  /** The last assistant message, when it can still be regenerated (`EvokaiSession.regenerate`). */
  regenerable?: boolean
  /** User messages: the files attached to them (images are shown with `EvokaiSession.attachment`). */
  attachments?: AttachmentRef[]
}

export interface PendingConfirmation { actionId: string; items: string[]; why?: ConfirmReason[]; details?: ConfirmField[][] }

export interface SessionConversation {
  messages: StoredMessage[]
  pending: PendingConfirmation | null
  /** The calls sent to a manager, as they are now (absent from services before 0.24). */
  approvals?: CallApproval[]
  lastSeq: number
  runningTurnId: string | null
}

// ── server responses ───────────────────────────────────────────────────────────────────────────────────────────

export interface ConversationSummary { id: string; title: string; agent: string; updatedAt: string }
export interface ConversationDetail {
  id: string
  title: string
  agent: string
  messages: StoredMessage[]
  pending: PendingConfirmation | null
}
export type UsageGroup = 'subject' | 'agent' | 'kind' | 'model' | 'day' | 'tags'
export interface UsageRow {
  subject?: string
  agent?: string
  kind?: string
  model?: string
  day?: string
  /** With `groupBy` tags: the tags the sessions carried. */
  tags?: string[]
  costUsd: number
  /** Every input token, the cached ones included. */
  inputTokens: number
  outputTokens: number
  /** Input tokens read from the prompt cache (billed at a tenth of the input price). */
  cacheReadTokens: number
  /** Input tokens written to the prompt cache (billed at 1.25x for 5 minutes, 2x for 1 hour). */
  cacheWriteTokens: number
  characters: number
  audioMs: number
  /** Text units billed by the injection classifier (Bedrock Guardrails, usage kind `guard`), 1,000 characters each at most. */
  textUnits: number
  calls: number
}
/** Which caps an application has; the amounts stay on the server. */
export interface CapsSet {
  monthly: boolean
  weekly?: boolean
  daily: boolean
  subjectMonthly: boolean
  subjectWeekly?: boolean
  subjectDaily: boolean
}
/** A cap of an application for the console: its share of the current window, never an amount. */
export interface ConsoleCapShare {
  limit: LimitKind
  scope: 'application' | 'subject'
  period: CapPeriod
  /** The weekday of a weekly cap (`saturday`), the day of the month of a monthly one. */
  resets: Weekday | number | null
  /** Of the application's cap; for a subject's cap, the person who used most of it. */
  usedPct: number | null
  leftPct: number | null
  resetsAt: string
}
/** An application's month, week and day as used and left percentages of its caps (null without that cap), and every cap. */
export interface AppShares {
  monthPct: number | null
  monthLeftPct: number | null
  weekPct?: number | null
  weekLeftPct?: number | null
  dayPct: number | null
  dayLeftPct: number | null
  caps?: ConsoleCapShare[]
}
export type Weekday = 'monday' | 'tuesday' | 'wednesday' | 'thursday' | 'friday' | 'saturday' | 'sunday'
/** A cap as an application configures it, in its currency. `resets`: a weekday for a week, a day of the month (1-31) for a month. */
export interface CapConfig { period: CapPeriod; amount: number; resets?: Weekday | number | null }
/** The application's caps per calendar window (`caps`): its own and each subject's. */
export interface CapsConfig { application: CapConfig[]; subject: CapConfig[] }
/** A cap in effect, whatever set it: `caps` (in the application's currency), `legacy` (an old `*_usd` field, in USD) or `token`. */
export interface EffectiveCap {
  kind: LimitKind
  scope: 'application' | 'subject'
  period: CapPeriod
  amount: number
  currency: string
  resets: Weekday | number | null
  source: 'caps' | 'legacy' | 'token'
}
/** A usage row for the console: tokens, calls and shares of the caps, never an amount. */
export interface ConsoleUsageRow extends Omit<UsageRow, 'costUsd'> {
  /** Of the application's monthly cap. */
  capPct: number | null
  /** Rows of a day: of the application's daily cap. */
  dayCapPct?: number | null
  /** Rows of a subject: of the subject's monthly cap. */
  subjectCapPct?: number | null
  /** Rows of a subject: what it spent today, of the subject's daily cap. */
  subjectTodayPct?: number | null
}
/** `GET /v1/usage` for a console login: shares of the caps instead of amounts. */
export interface ConsoleUsageReport { rows: ConsoleUsageRow[]; application: AppShares; caps: CapsSet }
/** A cap in the server-to-server usage report: its maximum, its window and, for the application's own caps, what it spent. */
export interface UsageReportCap extends EffectiveCap {
  capUsd: number
  windowStart: string
  resetsAt: string
  spentUsd?: number
  /** `spentUsd` in the application's currency, at `exchangeRate`. */
  spent?: number | null
}
export interface UsageReport {
  /** `cost` is `costUsd` in the application's currency, at `application.exchangeRate`. */
  rows: Array<UsageRow & { cost?: number | null }>
  application: {
    /** The application's currency and the rate (units per 1 USD) the amounts in it were converted with. */
    currency?: string
    exchangeRate?: number | null
    monthlyCapUsd: number | null
    dailyCapUsd: number | null
    monthUsd: number
    dayUsd: number
    caps?: UsageReportCap[]
  }
}
export interface AgentSummary { name: string; version: string; title: string }
export interface VoiceInfo {
  provider: string
  voiceId: string
  language: string
  name: string
  gender: string | null
  region: string | null
}
export interface Application {
  id: string
  /** A fixed handle (config files, single sign-on rules, addresses); the name can change. */
  slug: string
  name: string
  /** What it is for, plain text (`''` when none). */
  description?: string
  /** The old monthly cap in USD: it applies while `caps` sets no application month. */
  monthly_cap_usd: number
  daily_cap_usd: number | null
  /** The currency of `caps` (ISO code, `USD` by default); spend is recorded in USD. */
  currency?: string
  /** Units of `currency` per 1 USD (required when it is not USD). */
  exchange_rate?: number | null
  /** Caps per calendar window, in `currency` (null: the old fields only). */
  caps?: CapsConfig | null
  /** Every cap in effect, new form and old fields together. */
  effectiveCaps?: EffectiveCap[]
  allowed_origins: string[]
  allowed_models: string[]
  storage_mode: 'evokai' | 'external'
  voice_engine: VoiceEngineKind
  /** Default caps of each subject (a token may override them). */
  subject_monthly_usd: number | null
  subject_daily_usd: number | null
  /** Language of Evokai's own messages. */
  /** Language of Evokai's messages and speech rules (`en` default; `it`, `en-GB`…). */
  locale: string
  /** IANA time zone for dates in prompts and for the caps' windows (default UTC). */
  timezone: string
  /** Conversations disappear this many days after their last message; null = kept. */
  conversation_ttl_days: number | null
  /** The longest answer of one model call in tokens, for every agent; null: the deployment's default. */
  max_output_tokens?: number | null
  /** The deployment's default (`EVOKAI_MAX_OUTPUT_TOKENS`). */
  maxOutputTokensDefault?: number
  /** What every agent says while the person waits in voice mode; null or a field left out: the deployment's. */
  wait_phrases?: WaitPhrases | null
  /** What the application inherits: the deployment's settings and the phrases of every shipped language. */
  waitPhrasesDefault?: Required<Omit<WaitPhrases, 'phrases'>> & { phrases: Record<string, string[]> }
  /** Speak e-mails, phones, IBANs and tax codes as neutral words (true, the default) or as written. */
  speech_redaction?: boolean
  /** Security events are deleted this many days after they happened; null = the deployment's default. */
  security_event_ttl_days?: number | null
  /** Data residency (null: no declaration). */
  residency?: Residency | null
  /** The data protection profile: residency, jurisdiction, retention (null: none). */
  data_protection?: DataProtection | null
  /** Audit entries are deleted this many days after the change; null = the deployment's default. */
  audit_ttl_days?: number | null
  /** Overrides of Evokai's messages (`limit.app`, `limit.appWeek`, `limit.appDay`, `limit.subjectMonth`, `limit.subjectWeek`, `limit.subjectDay`; `{resets}` says when the cap resets). */
  messages: Partial<Record<LimitMessageKey, string>>
  /** The limit messages of the application's locale (what applies without an override). */
  messageDefaults: Record<LimitMessageKey, string>
  /** Inline markup the agents may write (`docs/markup.md`); null without. */
  markup?: {
    cue?: { open: string; close: string; names?: string[] | null; names_from?: { module: string; param: string } | null; enabled?: boolean } | null
    speech?: { open: string; close: string; names?: string[] | null; enabled?: boolean } | null
  } | null
  /** What content traces keep (default `masked`; external storage keeps none). */
  tracing_content?: TraceContent
  /** The monthly budget of its evals (null: the default, 2), apart from its caps. */
  eval_monthly_usd?: number | null
  /** The model that judges rubric checks (null: rubrics are skipped). */
  eval_judge_model?: string | null
  /** Run an agent's eval cases when a new version is saved (default true). */
  eval_on_save?: boolean
  /** A test user's token is stored for forward_user MCP servers during evals. */
  hasEvalCredential?: boolean
  /** Long-term memory: off, ask (only people who said yes) or on (default, unless a person said no). */
  memory_mode?: 'off' | 'ask' | 'on'
  /** Memories expire this many days after they were written or confirmed (null: kept). */
  memory_ttl_days?: number | null
  /** Publishing a version below `redteam_min_score`: off, monitor (a warning) or enforce (held back). */
  redteam_gate?: 'off' | 'monitor' | 'enforce'
  redteam_min_score?: number
  /** Run the attack suite on every saved version (default true). */
  redteam_on_save?: boolean
  /** Collect the questions the knowledge bases could not answer (default false). */
  unanswered_questions?: boolean
  /** Let a person ask for changes to an agent proposed from what went wrong (default false). */
  improvements?: boolean
  /** The lowest pass rate of an agent's test cases to promote it from test to production (null: no condition). */
  promote_min_pass_rate?: number | null
  /** Shares of a cap a month-end forecast fires an alert at (75, 90, 100 by default). */
  cost_alert_thresholds?: number[]
  /** The https address that receives cost alerts (signed with the alert secret). */
  cost_alert_webhook?: string | null
  /** A webhook secret is stored (it is never shown). */
  hasCostAlertSecret?: boolean
}

export type RunRequest = Omit<Schemas['RunRequest'], 'tags' | 'attachments' | 'store' | 'groups'> & {
  tags?: string[]
  /** The subject's groups or roles: knowledge documents with access groups are found only when one matches. */
  groups?: string[]
  attachments?: Array<{ name: string; mediaType?: string; text: string }>
  store?: boolean
}
/** A server run's answer (amounts allowed: server to server). */
export interface RunResult {
  runId: string
  /** The schema-valid JSON when the agent has an output_schema, else the answer text. */
  output: unknown
  model: string
  /** `inputTokens` includes the cache reads and writes. */
  usage: { inputTokens: number; outputTokens: number; cacheReadTokens: number; cacheWriteTokens: number; costUsd: number; toolCalls: number }
  conversationId: string | null
  /** Knowledge passages the run found, numbered as the answer cites them (`[n]`). */
  citations: Citation[]
}
export interface AgentVersion {
  version: string
  active: boolean
  createdAt: string
  /** `config` (the config file), `operator`, or the id of the admin key that saved it. */
  createdBy: string | null
  /** The one in the `test` environment. */
  test?: boolean
  /** `draft`: kept aside, never in production; `pending`, `blocked`: held by the red team gate. */
  publishState?: 'pending' | 'blocked' | 'draft' | null
  definition: AgentDef
}
/** What an agent answers with in each environment. */
export interface AgentEnvironments {
  /** `previousVersion`: where a rollback goes (null: not known). */
  production: { version: string; previousVersion: string | null; updatedAt: string; updatedBy: string | null }
  /** Null: test answers with production's version. */
  test: {
    version: string
    updatedAt: string
    updatedBy: string | null
    publishState: 'pending' | 'blocked' | 'draft' | null
    /** The last time all its test cases ran on it (`passRate` null: they did not, or `unjudged` of them had no check that could be made). */
    tests: { cases: number; passRate: number | null; unjudged: number; runId: string | null; against: string | null; at: string | null }
    /** What it uses that production uses as it is, by kind: `prompts`, `modules`, `skills`, `mcpServers`, `knowledge`. */
    shared: Record<string, string[]>
  } | null
  /** The lowest pass rate to promote (`promote_min_pass_rate`), null without a condition. */
  minPassRate: number | null
}
export interface McpTestResult {
  ok: boolean
  latencyMs?: number
  tools?: Array<{ name: string; description: string; readOnly: boolean; destructive: boolean }>
  /** Those that wait for approval (`tools.changes` enforced). */
  held?: string[]
  error?: string
}
/** A model the console offers (setup wizard, agent editor), within the deployment's allow-list. */
export interface ModelSuggestion {
  id: string
  label: string
  provider: string
  /** Credentials found (true), missing (false) or unknown (null, e.g. an AWS role). */
  ready: boolean | null
  note: string
}
/** A SKILL.md as the service reads it. */
export interface ParsedSkill {
  name: string
  description: string
  body: string
  size: number
}
export interface AdminConversation {
  id: string
  subject: string
  /** Null for another person's conversation with the console assistant (an owner's list shows no content). */
  title: string | null
  /** On the assistant's system application: whether it is the caller's own conversation. */
  own?: boolean
  agent: string
  agentVersion: string
  environment?: Environment
  status: string
  voiceEngine: VoiceEngineKind
  /** Null for conversations older than per-conversation storage modes (the application's mode). */
  storageMode: StorageMode | null
  updatedAt: string
  /** Turns, thumbs and reviewers' notes of the conversation. */
  turns?: number
  thumbsUp?: number
  thumbsDown?: number
  notes?: number
}
export interface AdminConversationQuery {
  subject?: string
  agent?: string
  /** Only conversations with a thumbs up, down, or any. */
  feedback?: 'up' | 'down' | 'any'
  /** Only conversations with a reviewer's note. */
  noted?: boolean
  environment?: Environment
  /** The `next` of the previous page. */
  before?: string
  limit?: number
}
export interface AdminTurn { id: string; mode: ChatMode; status: string; reason: string | null; timings: Record<string, unknown> | null }
export interface AdminConversationDetail {
  id: string
  subject: string
  title: string
  agent: string
  agentVersion: string
  environment?: Environment
  voiceEngine: VoiceEngineKind
  messages: Array<StoredMessage & { interrupted: boolean; turnId?: string | null }>
  turns: AdminTurn[]
  /** The trace of each turn (summaries; open one with `admin.traces.get`). */
  traces?: TraceSummary[]
  /** Reviewers' notes and labels, oldest first. */
  notes?: ReviewNote[]
  /** Whether what was read supports the answers, for the turns that were checked. */
  sourceChecks?: SourceCheckView[]
}

// ── traces ──────────────────────────────────────────────────────────────────────────────────────────────────

export type TraceKind = 'turn' | 'run' | 'eval' | 'workflow'
/** What content a trace holds: `none` (timings and counts), `masked` (identifiers masked) or `full`. */
export type TraceContent = 'none' | 'masked' | 'full'
/** Whether what was read supports a turn's answer, for the console (`source_check` of the agent, monitor or show). */
export interface SourceCheckView {
  turnId: string
  mode: 'monitor' | 'show'
  status: 'checked' | 'not_checked'
  /** Why it was not checked: `model`, `limit`, `protection`, `timeout`, `reply`, `error`. */
  reason: string | null
  /** Sentences that state something, and how they ended. */
  claims: number
  supported: number
  unsupported: number
  unchecked: number
  /** The unsupported ones; their text is empty when Evokai does not keep the conversation. */
  sentences: Array<UnsupportedSentence & { note: string }>
  model: string
  latencyMs: number
}
/** A trace without its spans. Usage is a share of the monthly cap (`capPct`), never an amount. */
export interface TraceSummary {
  id: string
  kind: TraceKind
  conversationId: string | null
  /** A keyed hash of the subject (search with it, or with the subject itself). */
  subjectKey: string
  agent: string
  version: string
  environment?: Environment
  mode: ChatMode
  status: string
  reason: string | null
  startedAt: string
  durationMs: number
  firstTokenMs: number | null
  model: string | null
  fallback: boolean
  inputTokens: number
  outputTokens: number
  cacheReadTokens: number
  cacheWriteTokens: number
  modelCalls: number
  toolCalls: number
  toolErrors: number
  guardEvents: number
  error: boolean
  feedback: number | null
  content: TraceContent
  capPct: number | null
}
export type SpanKind = TraceKind | 'model' | 'tool' | 'guard' | 'retrieval' | 'voice' | 'step'
/** One step of a trace; `start` and `ms` are milliseconds from the trace's start. */
export interface TraceSpan {
  id: string
  parent?: string
  kind: SpanKind
  name: string
  start: number
  ms: number
  status: 'ok' | 'error' | 'cancelled'
  attrs?: Record<string, unknown>
  /** Messages, tool arguments and results, as the application's tracing content allows. */
  content?: Record<string, unknown>
}
export interface TraceDetail extends TraceSummary {
  spans: TraceSpan[]
  /** The conversation, and whether it can be opened (kept in Evokai and still alive). */
  conversation: { id: string; readable: boolean } | null
  notes: ReviewNote[]
  /** Whether what was read supports the answer (null: not a checked turn). */
  sourceCheck?: SourceCheckView | null
}
export interface TraceQuery {
  from?: Date | string
  to?: Date | string
  agent?: string
  version?: string
  environment?: Environment
  /** A subject, or its key as a trace shows it. */
  subject?: string
  /** A status (`done`, `failed`, `blocked`, `interrupted`) or a reason (`end_turn`, `confirm`, `limit`...). */
  outcome?: string
  kind?: TraceKind
  /** Only traces with a guard decision. */
  guard?: boolean
  feedback?: 'up' | 'down' | 'any'
  /** Only traces at least this long. */
  minMs?: number
  /** Only traces with an error (a failed turn, a failed model call or tool). */
  errors?: boolean
  before?: string
  limit?: number
}
export interface ReviewNote {
  id: string
  turnId: string | null
  label: string | null
  note: string
  author: string
  createdAt: string
}
export interface ReviewNoteBody {
  turnId?: string | null
  /** A short label: lower case letters, digits, `_`, `.`, `-` (`good`, `wrong_answer`...). */
  label?: string | null
  note?: string
}
/** One version of an agent over a period. Rates and shares are percentages; nothing is an amount. */
export interface VersionStats {
  version: string
  active: boolean
  createdAt: string | null
  turns: number
  medianMs: number | null
  p95Ms: number | null
  medianFirstTokenMs: number | null
  errorRate: number | null
  toolCalls: number
  toolErrorRate: number | null
  guardTurns: number
  guardRate: number | null
  thumbsUp: number
  thumbsDown: number
  /** Thumbs up among all thumbs, in percent. */
  feedbackRatio: number | null
  /** Answers compared with their sources (`source_check`), and their sentences no source supports, in percent. */
  sourceChecks?: number
  unsupportedRate?: number | null
  /** The version's part of the agent's usage in the period, in percent. */
  usageShare: number | null
  avgInputTokens: number | null
  avgOutputTokens: number | null
  /** Turns by reason (or status). */
  outcomes: Record<string, number>
}

// ── unanswered questions ────────────────────────────────────────────────────────────────────────────────────────

export type QuestionStatus = 'open' | 'solved' | 'ignored'
/** Why a question is there: nothing found, found but not used, an unsupported sentence, a thumbs down. */
export type QuestionSignal = 'no_match' | 'weak_match' | 'unsupported' | 'thumbs_down'
/** A document being written to answer a subject: never searched until it is uploaded to a base. */
export interface QuestionDraft { title: string; text: string; base: string | null; savedAt: string; savedBy: string }
/** Questions on one subject; `question` is the latest, with personal data masked (empty when only a draft is left). */
export interface QuestionGroup {
  id: string
  status: QuestionStatus
  question: string
  questions: number
  people: number
  agents: string[]
  signals: Partial<Record<QuestionSignal, number>>
  firstAt: string
  lastAt: string
  /** Asked again after it was marked solved. */
  askedAgain: boolean
  decidedAt: string | null
  decidedBy: string | null
  draft: QuestionDraft | null
}
export interface QuestionGroupDetail extends QuestionGroup {
  items: Array<{ id: string; question: string; agent: string; signals: QuestionSignal[]; at: string; conversationId: string }>
}

// ── proposed improvements ───────────────────────────────────────────────────────────────────────────────────────

export type ImprovementStatus = 'drafting' | 'ready' | 'empty' | 'failed' | 'applied' | 'dismissed'
/** One proposed change: only these fields can ever change. */
export interface ImprovementChange {
  id: number
  field: 'instructions' | 'modules' | 'preload_skills' | 'suggestions'
  /** The module or the skill. */
  name?: string
  /** Text; on or off for a skill; `{on, params}` for a module. An empty text before: it is added at the end. */
  before: unknown
  after: unknown
  /** The model's reason: read the difference, not only this. */
  why: string
  /** The keys of the cases behind it. */
  cases: string[]
  /** It takes words away from the instructions. */
  removes: boolean
}
export interface Improvement {
  id: string
  agent: string
  /** The version it was drafted from: it applies to that one only. */
  baseVersion: string
  status: ImprovementStatus
  reason: string | null
  changes: ImprovementChange[]
  /** Changes and cases left out, counted by reason. */
  dropped: Record<string, number>
  /** `ref`: a group of questions, a conversation or a test case. */
  cases: Array<{ key: string; kind: 'question' | 'thumbs_down' | 'eval'; ref: string; question: string | null }>
  chosen: number[]
  version: string | null
  evalRunId: string | null
  model: string
  createdAt: string
  createdBy: string
  decidedAt: string | null
  decidedBy: string | null
}
export interface Improvements { enabled: boolean; version: string; testCases: number; items: Improvement[] }

export interface VersionComparison {
  agent: string
  items: VersionStats[]
  /** Turns in test in the period, whatever `items` counts. */
  testTurns?: number
  from: string
  to: string
}
export interface Health { database: string; voiceEnabled: boolean; modelAllow: string[]; version: string }
export type ConsoleRole = 'viewer' | 'operator' | 'owner'
export interface ConsoleMe {
  /** `op` the operator key, `adm` an admin key, `sso` single sign-on. */
  kind: 'op' | 'adm' | 'sso'
  applicationId: string | null
  expiresAt: number
  /** The admin key of the login (the login ends when it is revoked). */
  keyId: string | null
  keyPrefix: string | null
  /** Single sign-on: who signed in. */
  email?: string | null
  name?: string | null
  /** Application slug (or `*` for every application) to role; `own` for an admin key's application. */
  roles?: Record<string, ConsoleRole>
  /** Owns the deployment: creates applications, manages sign-in and console users. */
  deploymentOwner?: boolean
  modelAllow: string[]
  voiceEnabled: boolean
  /** The modules that are on (`applications`, `gateway`); a module off hides its console section. */
  modules?: EvokaiModule[]
  /** Whether `EVOKAI_MODULES` sets them (the console shows them read-only). */
  modulesPinned?: boolean
  /** Evokai Desktop: the service of one person's computer (the Protection and Activity pages). */
  desktop?: boolean
}
/** What Evokai Desktop does with an AI tool: hide data, let it through, refuse it. */
export type DesktopChoice = 'protect' | 'pass' | 'block'
/** How much Evokai Desktop hides from the AI providers. */
export type DesktopLevel = 'off' | 'basic' | 'light' | 'strong'
/** Evokai Desktop's Protection page (`GET /v1/desktop/protection`). */
/** How a tool Evokai does not connect by itself is pointed at it by hand. */
export interface DesktopDoors {
  /** Each provider's path follows it. */
  base: string
  key: string
  /** The same address for a tool that cannot send headers: it holds the key. */
  keyed: string
}

/** A setting that sends an app past Evokai, which Evokai can take out when the person says so. */
export interface DesktopFix {
  /** The file it is in. */
  where: string
  key: string
  /** Where it sends the app: a host, or a provider's name. */
  proxy: string
  /** The file is the administrator's: the computer asks for the password. */
  admin: boolean
}
/** `POST /v1/desktop/tools/{tool}/fix`. */
export interface DesktopFixed {
  /** The copy of the old settings. */
  copy: string
  protection: DesktopProtection
}

export interface DesktopProtection {
  paused: boolean
  /** When it resumes by itself (seconds since 1970), or null. */
  pausedUntil: number | null
  tools: Array<{
    id: string
    name: string
    choice: DesktopChoice
    /** Where the tool points: this Evokai, its provider, an address of the person's; or its settings cannot be read, its sign-in ignores the address, it has no key yet, or it is not installed. */
    state: 'connected' | 'disconnected' | 'other' | 'unreadable' | 'login' | 'nokey' | 'absent'
    /** The settings file Evokai changes. */
    file: string
    problem: string
    /** What it sends elsewhere whatever its settings say. */
    notes?: string[]
    fix?: DesktopFix | null
  }>
  /** Claude, ChatGPT and GitHub Copilot, read on the way out of this computer. */
  chats: {
    on: boolean
    running: boolean
    /** Why they are not protected: another proxy is set, the desktop's settings are not known, a program is missing, or the computer said no. */
    problem: '' | 'other_proxy' | 'desktop' | 'nss_tools' | 'refused'
    detail: string
    /** What the chats hid stays on this computer when Evokai is closed. */
    keeps: boolean
    /** The files given to Microsoft 365 Copilot, which its page puts on OneDrive. */
    onedrive: {
      on: boolean
      running: boolean
      problem: string
      detail: string
      /** When a program of this computer last refused the certificate for OneDrive (seconds), within a day. */
      refusedAt: number | null
    }
    tools: Array<{
      id: string
      name: string
      choice: DesktopChoice
      /** The company blocks its site (`ais`), so it is not read. */
      refused: boolean
      /** The app goes elsewhere whatever this computer's proxy says: a setting of an administrator's, or one it was opened with. */
      bypass?: { why: 'managed' | 'setting' | 'company' | 'restart'; key: string; where: string; proxy: string } | null
      /** Its page was open before Evokai read the site: it has to be loaded again. */
      reload?: boolean
      fix?: DesktopFix | null
      /** It is open since before its settings changed, and Evokai can close and open it. */
      reopen?: boolean
    }>
  }
  /** The AI services blocked on this computer. */
  ais: {
    /** The person's own choice. */
    choice: AiBlocks
    /** What their company blocks: the two add up. */
    company: AiBlocks | null
    /** The providers the company enables: its groups do not block them. */
    allowed: string[]
    /** The hosts read in the chats now (`name` or `*.name`): the person's own blocks do not reach them. */
    read: string[]
    running: boolean
    /** Why nothing is blocked though it should be (as for the chats). */
    problem: '' | 'other_proxy' | 'desktop' | 'refused'
    detail: string
    /** Attempts of the last 7 days, by service. */
    attempts: Record<string, number>
  }
  hide: {
    level: DesktopLevel
    /** The level at work: `light` until the model of `strong` is downloaded. */
    active: DesktopLevel
    secrets: boolean
    types: string[] | null
    /** The identifiers every level hides, and those of them the person lets go as they are. */
    basic: string[]
    allow: string[]
    /** How an answer says that something was hidden: not at all, with a short mark, or in full. */
    notice: 'off' | 'on'
    /** Whether a value put back in an answer gets a lock before it (with `notice` on). */
    locks: 'off' | 'on'
    available: Array<{ id: string; optIn: boolean; strongOnly: boolean }>
    model: { ready: boolean; downloading: boolean; done: number; size: number; error: string }
  }
  /** The person's own words: always to hide, whatever the level, and never to hide. */
  words: { hide: string[]; never: string[] }
  /** The person's own e-mail and name, which Claude Code's provider has already: whether they go as they are in Claude Code. */
  yours: { on: boolean; values: string[] }
  /** The reading of pictures, and the download of what reads them. */
  pictures: { on: boolean; ready: boolean; downloading: boolean; done: number; size: number; error: string }
  /** Whether the person is asked what to do with their message, and when. */
  decide: {
    on: boolean
    /** Never, when a control stops it (or its tool is blocked), or also before something in it is hidden. */
    when: 'never' | 'stopped' | 'hiding'
    /** What is done with files: the person is asked about each, their data is hidden without asking, or nobody looks at them. */
    files: 'ask' | 'hide' | 'off'
    controls: PeopleDecide[]
    /** Without Evokai Desktop's window nobody can be asked. */
    window: boolean
    /** The wizard of that window: it moves, it stands still, or it is not there. */
    mascot: 'on' | 'still' | 'hidden'
    /** The window stays until it is answered; else for a while, and the time stops when the person touches it. */
    waits: boolean
    /** What goes as it is from now on: a placeholder, never the value, and when it was chosen (seconds). */
    sent: Array<{ name: string; at: number }>
    /** What goes hidden without asking from now on, the same way. */
    hidden: Array<{ name: string; at: number }>
  }
  rules: {
    /** What holds for every tool, everything said. */
    all: GatewayRules
    /** What each tool changes. */
    tools: Record<string, GatewayRules>
  }
  /** The company whose rules hold here; else `ended`: the name of one that has just let this computer go, and `invited`: the server of the company it belongs to, as its administrator said. */
  company: DesktopCompany | { ended?: string; invited?: string } | null
}
/** What a tool's requests hide, and whether they go with placeholders (`mask`) or are refused. */
export interface GatewayHides {
  level: DesktopLevel
  secrets: boolean
  action: 'mask' | 'refuse'
  /** The other controls that are on. */
  controls: Record<string, SecurityMode>
  /** Its mode, when a model is asked about the actions. */
  supervisor?: 'monitor' | 'enforce' | null
}
/** Where the company of an AI service is based: not where a person's data is processed. */
export type AiRegion = 'cn' | 'eu' | 'us' | 'other'
export type AiKind = 'chat' | 'search' | 'writing' | 'images' | 'voice' | 'meetings' | 'coding' | 'agents' | 'companions' | 'developer'
export interface AiService {
  id: string
  name: string
  company: string
  /** Of the company (ISO 3166). */
  country: string
  region: AiRegion
  /** `developer` alone: programs are built on it, and only that kind or its own switch blocks it. */
  kinds: AiKind[]
  /** Each covers its subdomains. */
  domains: string[]
  /** The provider of Evokai's that it is, if any. */
  provider: string | null
}
/** `GET /v1/admin/ai-services`. */
export interface AiCatalogue {
  regions: AiRegion[]
  kinds: AiKind[]
  items: AiService[]
}
/** Which AI services are blocked: by group, one by one, with exceptions. */
export interface AiBlocks {
  all: boolean
  regions: AiRegion[]
  kinds: AiKind[]
  services: string[]
  /** Never blocked, whatever the groups say. */
  allowed: string[]
}
/** The controls whose stopped messages a person can be let send. */
export type PeopleDecide = 'input.secrets' | 'pii.model' | 'input.unread' | 'input.size' | 'scope'
/** What a gateway decides for the computers with Evokai Desktop that join it. */
export interface GatewayDesktop {
  /** The company's name, as people read it on their computer. */
  company: string
  /** People may pause the protection, or let a tool through. */
  pause: boolean
  chats: 'choice' | 'on' | 'off'
  /** `person` (each one decides), `latest`, `hold`, or a version. */
  version: string
}
/** The company this computer follows. */
export interface DesktopCompany extends Omit<GatewayDesktop, 'company'> {
  name: string
  group: string
  person: string
  contact: string
  server: string
  since: string
  /** When its server last answered. */
  seen: string
  reached: boolean
  /** A change of the rules arrives at once (an older server is asked every few minutes). */
  live?: boolean
  hides: Record<string, GatewayHides>
  /** The tools its rules let through for nobody, or not for this person: the tool, or its provider, is not allowed. */
  refuses?: Record<string, 'tool' | 'provider'>
  /** The MCP servers of the tools here, exactly as the company is told; null when it does not ask. */
  mcp?: DesktopMcpServer[] | null
  /** Whether a model of its server reads what the coding tools do. */
  supervisor?: boolean
  /** What it adds to every conversation of the coding tools. */
  instructions?: string[]
  /** What of these the person has not read yet. */
  news?: Array<'supervisor' | 'skills' | 'instructions'>
  /** Which rules are shown: sent back with `POST /v1/desktop/company/agree`. */
  shown?: string
}
export interface DesktopMcpServer {
  tool: string
  name: string
  kind: 'local' | 'remote'
  target: string
  /** `cannot`: blocked, where Evokai does not change the settings. */
  state: 'on' | 'blocked' | 'cannot'
}
/** Joining with the work account (`GET /v1/desktop/company/sign-in`). */
export interface DesktopSignIn {
  state: 'none' | 'waiting' | 'ready' | 'failed'
  look: DesktopLook | null
  why: '' | 'company_signin_failed' | 'company_computers' | 'company_elsewhere'
}
/** Who a code is from, before joining (`POST /v1/desktop/company/look`). */
export interface DesktopLook {
  company: string
  group: string
  person: string
  server: string
  desktop: GatewayDesktop
  /** Whether it asks which MCP servers the AI tools have. */
  mcp?: boolean
  /** Whether it installs its skills by itself. */
  skills?: boolean
  /** Whether a model of its server reads what the coding tools do. */
  supervisor?: boolean
  /** What it adds to every conversation of the coding tools. */
  instructions?: string[]
}
/** Evokai Desktop's Activity page (`GET /v1/desktop/activity`): counts, never a text. */
export interface DesktopActivity {
  days: number
  totals: DesktopCounts
  byDay: Array<DesktopCounts & { day: string }>
  byTool: Array<DesktopCounts & { tool: string; name: string }>
  hidden: Array<{ type: string; count: number }>
  recent: Array<{ at: string; tool: string; name: string; kind: 'hidden' | 'sent' | 'blocked' | 'stopped' | 'cleaned' | 'noted'; control: string | null; types: Record<string, number>; names?: string[] }>
}
/** Evokai Desktop's Program page (`GET /v1/desktop/program`). */
export interface DesktopProgram {
  /** False when Evokai was started from a terminal: there is no program to manage. */
  window: boolean
  version: string
  /** Where the person's data is. */
  folder: string
  autostart: boolean | null
  updates: 'auto' | 'ask' | null
  update: {
    state: 'none' | 'checking' | 'available' | 'downloading' | 'installing' | 'unknown' | 'back'
    version?: string
    done?: number
    size?: number | null
    error?: string
  }
  /** The company whose server decides the version, when the computer joined one. */
  managed: string | null
}
export interface DesktopCounts {
  requests: number
  hidden: number
  blocked: number
  /** Actions of a tool that were stopped. */
  stopped: number
}
/** A module of Evokai: the applications (agents and everything around them) or the gateways of coding tools. */
export type EvokaiModule = 'applications' | 'gateway'
/** Settings, Modules: which modules are on (`GET`/`PUT /v1/console/modules`, deployment owners). */
export interface ModulesView {
  modules: EvokaiModule[]
  enabled: EvokaiModule[]
  /** Set by `EVOKAI_MODULES`: read-only. */
  pinned: boolean
}
/** A published release newer than the running version: its notes are plain text. */
export interface NewerRelease { version: string; publishedAt: string | null; notes: string; url: string }
/** An update from the console: in progress while `outcome` is null. */
export interface ServerUpdate {
  id: string | null
  from: string | null
  to: string | null
  /** `asked`, `check`, `download`, `backup`, `replace`, `wait`, `finish` or `undo`. */
  step: string | null
  startedAt: string | null
  finishedAt: string | null
  /** `installed`, `refused` (nothing was touched), `restored` (the old version is back) or `broken`. */
  outcome: string | null
  error: { code: string | null; detail: string | null } | null
}
/** Administration, Health: the versions (`GET`/`PUT /v1/console/updates`, deployment owners). */
export interface UpdatesView {
  /** False on an install that has nothing to do with updates; then there is nothing else. */
  available: boolean
  current: string
  /** Whether the service looks for new versions, whether `EVOKAI_UPDATE_CHECK` sets that, and the last answer. */
  check: { enabled: boolean; pinned: boolean; at: string | null }
  /** The newer releases, the latest first. */
  releases: NewerRelease[]
  latest: string | null
  skipped: string | null
  /** Whether to tell the owner about `latest`. */
  notice: boolean
  guide: string
  /** The updater of this install; null when it did not opt in. */
  install: { ready: boolean; reason: string | null; update: ServerUpdate | null } | null
}
/**
 * One person's console preferences (version 1), kept per console identity (single sign-on user, admin key or the
 * operator). Every field is one of a few choices; the service refuses anything else.
 */
export interface ConsolePreferences {
  /** 2 since the logo became the mascot's default (a version 1 document's `on` reads as `hidden`). */
  version: 2
  /** `auto` follows the browser. */
  language: 'auto' | 'en' | 'it'
  /** `auto` is the language's own order. */
  dateFormat: 'auto' | 'dmy' | 'mdy' | 'ymd'
  timeFormat: 'auto' | '24h' | '12h'
  theme: 'system' | 'light' | 'dark'
  density: 'comfortable' | 'compact'
  /** `system` follows the operating system's reduced motion setting. */
  motion: 'system' | 'reduce' | 'full'
  /** Beside Evokai in the console's sidebar: the mage animated, still, or the logo (`hidden`, the default). */
  mascot: 'on' | 'still' | 'hidden'
  /** Percent. */
  textSize: 100 | 112 | 125
  /** `system` follows the operating system's contrast setting. */
  contrast: 'system' | 'more' | 'normal'
  /** The focus outline on every focused control, also after a click. */
  focusAlways: boolean
  underlineLinks: boolean
  /** Where each guided tour of the console stopped, and when, by tour id (at most 20). */
  tours: Record<string, ConsoleTourProgress>
  /** The invite to the first guided tour: shown until the person dismisses it or starts a tour. */
  tourInvite: 'show' | 'dismissed'
}
/** Where one guided tour stopped: the step to resume at (0 the first, 0 to 99; the number of steps means finished). */
export interface ConsoleTourProgress {
  step: number
  /** When, in milliseconds since the epoch: the most recent copy wins on resume. */
  at: number
}
export interface ConsolePreferencesView {
  preferences: ConsolePreferences
  /** When they were last saved; null when this identity never saved any (the defaults). */
  updatedAt: string | null
}
export interface OperatorApplication {
  id: string
  slug: string
  name: string
  status: string
  storage_mode: 'evokai' | 'external'
  monthly_cap_usd: number | null
  daily_cap_usd: number | null
}
export type NewApplication = Schemas['NewApplication']
export interface NewApplicationKeys { id: string; serverKey: string; adminKey: string }

export type LimitMessageKey =
  | 'limit.app'
  | 'limit.appWeek'
  | 'limit.appDay'
  | 'limit.subjectMonth'
  | 'limit.subjectWeek'
  | 'limit.subjectDay'
  | 'limit.resetsDay'
  | 'limit.resetsWeek'
  | 'limit.resetsMonth'
export interface ApiKeyInfo {
  id: string
  kind: 'srv' | 'adm'
  prefix: string
  /** The key's name. */
  label: string
  /** What it is for, plain text (`''` when none). */
  description?: string
  createdAt: string
  lastUsedAt: string | null
  revoked: boolean
  /** The key making this request (it cannot revoke itself). */
  current: boolean
}
export type McpStatus = 'ok' | 'slow' | 'down'
export interface McpToolInfo { name: string; description: string; readOnly: boolean | null; destructive: boolean | null; mutating: boolean }
export interface McpServerInfo {
  /** Its stable id: it never changes, a rename included (routes take it in place of the name). */
  id?: string
  name: string
  /** What it is for, plain text (`''` when none). */
  description?: string
  url: string
  auth: 'forward_user' | 'secret' | 'none'
  hasSecret: boolean
  timeout_seconds: number
  tool_prefix: string
  /** At its last listing or test (null when never seen). */
  status: McpStatus | null
  latencyMs: number | null
  checkedAt: string | null
  lastError: string | null
  /** The tools it listed last (null when never seen). */
  tools: McpToolInfo[] | null
  /** A ready connector served by Evokai (`sql`, `openapi`, `google_drive`, `microsoft_files`, `imap`), else null. */
  connector?: string | null
  /** The connector's configuration (environment variable names for secrets, never secrets). */
  config?: Record<string, unknown> | null
  /** A mailbox connector: the folders a workflow may watch; else null. */
  folders?: string[] | null
  /** An Evokai capability worker: its calls carry the conversation, the person and the agent. */
  worker?: boolean
  /** How many of its tools have a version that waits for approval (the control `tools.changes`). */
  toolsWaiting?: number
}
/** A tool as its server lists it. A definition too long to keep has `tooLarge` and no schemas. */
export interface ToolDefinition {
  name: string
  /** A digest of the server's address or a connector's configuration. */
  target: string
  description: string
  input: Record<string, unknown> | null
  output: Record<string, unknown> | null
  readOnly: boolean | null
  destructive: boolean | null
  tooLarge?: boolean
}
export type ToolChangeField = 'target' | 'description' | 'input' | 'output' | 'readOnly' | 'destructive'
/** One version of a tool, known by its fingerprint. */
export interface ToolVersion {
  fingerprint: string
  definition: ToolDefinition
  /** Rules of the hidden-instructions check its words match, or `too_large`: approving it says it was read. */
  findings: string[]
  seenAt: string
  decidedAt: string | null
  decidedBy: string | null
}
export interface ToolVersions {
  /** The mode of `tools.changes` for the application. */
  mode: SecurityMode
  items: Array<{
    tool: string
    approved: ToolVersion | null
    /** What the waiting versions are compared with; null for a new tool. */
    before: ToolDefinition | null
    waiting: Array<ToolVersion & { changed: ToolChangeField[] }>
  }>
}
/** An exact version to approve or to hold again; `acknowledged` says its `findings` were read. */
export interface ToolVersionRef { tool: string; fingerprint: string; acknowledged?: boolean }
/** A ready connector an application can enable, with the JSON Schema of its configuration. */
export interface ConnectorKind { kind: string; title: string; schema: Record<string, unknown> }
export interface SkillInfo {
  /** Its stable id: it never changes, a rename included (routes take it in place of the name). */
  id?: string
  name: string
  description: string
  size: number
  /** Files besides SKILL.md, and how many of them are scripts. */
  files: number
  scripts: number
  updatedAt: string
}
/** `script` (scripts/*.py), `data` (under assets/ or data/) or `reference` (any other text file). */
export type SkillFileKind = 'script' | 'data' | 'reference'
/** A file of a skill, without its text. */
export interface SkillFileInfo { path: string; kind: SkillFileKind; size: number; title: string }
/** A file of a skill with its text. */
export interface SkillFile extends SkillFileInfo { content: string }
/** Whether a skill's scripts can run: code execution must be on for the deployment, the application (grant) and the agent. */
export interface SkillScripts {
  runnable: boolean
  /** The first level that is off, or null when they can run. */
  reason: 'deployment' | 'grant' | 'agent' | null
  /** Agents that may run them. */
  agents: string[]
}
/** The limits a skill is checked against (src/evokai/agents/skills.py). */
export interface SkillLimits {
  descriptionChars: number
  bodyChars: number
  readChars: number
  skillBytes: number
  files: number
  scriptBytes: number
}
export interface SkillDetail extends Omit<SkillInfo, 'files' | 'scripts'> {
  body: string
  files: SkillFileInfo[]
  scripts: SkillScripts
  limits: SkillLimits
}
/**
 * A version of an application prompt. A prompt module (`parameters` set) has a Handlebars text checked against its
 * parameter schema, and optionally a lookup table (`data`) its text reads with `{{lookup data <parameter>}}`.
 */
export interface PromptVersion {
  /** The prompt's stable id, the same on every version. */
  id?: string
  name: string
  version: number
  text: string
  description: string
  /** The module's parameter schema (a restricted JSON Schema), or null for a plain prompt. */
  parameters: Record<string, unknown> | null
  data: Record<string, string> | null
  /** `handlebars`, or `legacy` for a version saved before Handlebars (it keeps rendering as it did). */
  templateSyntax: 'legacy' | 'handlebars'
  createdAt: string
}
/** A prompt to save: a changed text, schema, description or data becomes the next version. */
export type PromptBody = Schemas['PromptBody']
/** Sample values for a preview, and optionally an unsaved draft (`text`, `parameters`, `data`) to render instead. */
export type PromptPreview = Schemas['PreviewBody']
/** A prompt module an agent may use, with its default state and parameters. */
export type ModuleRef = Schemas['ModuleRef']
/** A session's choice for one prompt module, at token mint (server key only). */
export type ModuleChoice = Schemas['ModuleChoice']
export interface BugReport {
  id: string
  subject: string
  sessionId: string
  description: string
  context: Record<string, unknown>
  status: string
  createdAt: string
}

// ── grants ──────────────────────────────────────────────────────────────────────────────────────────────────────

export type GrantKind =
  | 'model' | 'mcp' | 'tool' | 'skill' | 'client' | 'voice' | 'stt' | 'tts' | 'storage' | 'channel' | 'knowledge'
  | 'workflow' | 'code' | 'connection' | 'capability' | 'module' | 'openai' | 'builtin' | 'attachments'
export type ModelGrant = 'any' | 'fallback' | 'off'
export type GrantValue = boolean | ModelGrant
export type ClientToolName = 'navigate' | 'chart' | 'diagram' | 'components' | 'ask' | 'confirm' | 'memory'

/** One item an application could be granted, resolved: its default, its override (null = follows the default), its value. */
export interface GrantItem {
  kind: GrantKind
  name: string
  value: GrantValue | null
  default: GrantValue
  override: GrantValue | null
  label?: string
  description?: string
  /** Agents that use it. */
  usedBy?: string[]
  /** Models: whether the deployment and the application's allow-list let it be used at all. */
  allowed?: boolean
  pattern?: boolean
  /** Models: where its list price comes from (`fallback`: nobody prices it, it counts like an expensive model). */
  rateSource?: 'catalog' | 'genai-prices' | 'fallback' | 'free' | null
  /** Tools: whether it changes data (it asks the user first). */
  mutating?: boolean
  /** MCP servers and tools: whether it was seen in a listing. */
  listed?: boolean
  auth?: 'forward_user' | 'secret' | 'none' | null
  status?: McpStatus | null
  /** Server voice: whether this deployment runs it; STT: whether it is the configured engine. */
  enabled?: boolean
  configured?: boolean
  language?: string | null
  provider?: string | null
  region?: string | null
  /** Overridden, but no longer registered. */
  missing?: boolean
  /** Capabilities: their group, whether the deployment offers it, whether its dependencies are in
   * the image, the environment variables it still needs, whether it reaches a host (`local`,
   * `workspace`, `remote`), and what Evokai still has to wire for it. */
  group?: string
  offered?: boolean
  installed?: boolean
  missingCredentials?: string[]
  host?: 'local' | 'workspace' | 'remote' | null
  wiring?: string | null
  /** Capabilities: turning it on changes nothing (Evokai already does it, or it is never built). */
  inert?: boolean
  children?: GrantItem[]
}
export interface GrantGroup {
  id: 'models' | 'mcp' | 'skills' | 'client' | 'voice' | 'storage' | 'channels' | 'knowledge' | 'workflows' | 'code' | 'connections' | 'capabilities'
  items: GrantItem[]
}
export interface GrantSummary {
  models: { on: number; total: number; fallbackOnly: string[] }
  mcpServers: { on: number; total: number }
  tools: { on: number; total: number }
  skills: { on: number; total: number }
  clientTools: { on: number; total: number; off: string[] }
  voice: { browser: boolean; server: boolean; voices: number }
  storage: StorageMode[]
  serverRuns: boolean
  browserSessions: boolean
  /** Whether knowledge bases may be searched at all. */
  knowledge: boolean
  /** Agents may be published over A2A (off until granted). */
  a2a?: boolean
}
/** An ask rule as listed with its level and id (the deployment's defaults). */
export type PlacedAskRule = AskRule & { level: 'deployment' | 'application' | 'agent'; ruleId: string }
/** The application's ask rules, the deployment's before them, each agent's after them, and the tools they can name. */
export interface AskRulesView {
  rules: AskRule[]
  deployment: PlacedAskRule[]
  agents: Array<{ name: string; rules: AskRule[] }>
  tools: Array<{ name: string; server: string; mutating: boolean; description: string }>
}
export interface GrantView {
  groups: GrantGroup[]
  summary: GrantSummary
  /** How many items are overridden. */
  overrides: number
  modelAllow: string[]
  applicationModels: string[]
  storageMode: StorageMode
}
/** Grant or revoke an item; `value: null` resets it to the default. */
export interface GrantChange { kind: GrantKind; name: string; value: GrantValue | null }

// ── console views ───────────────────────────────────────────────────────────────────────────────────────────────

export interface ConsoleApplication {
  id: string
  slug: string
  name: string
  /** What it is for, plain text (`''` when none). */
  description?: string
  status: string
  storageMode: StorageMode
  voiceEngine: VoiceEngineKind
  locale: string
  timezone: string
  conversationTtlDays: number | null
  /** Which caps the application has (their amounts are never sent to the console). */
  caps: CapsSet
  /** This month and today as used and left shares of the caps. */
  usage: AppShares
  turnsMonth: number
  subjectsMonth: number
  /** `approvals`: workflow approvals waiting for a decision. */
  counts: { agents: number; mcpServers: number; skills: number; keys: number; overrides: number; workflows?: number; approvals?: number }
  /** The worst status among its MCP servers (null when none was seen). */
  mcpStatus: McpStatus | null
  grants: GrantSummary
  /** The role of this login on the application. */
  role?: ConsoleRole | null
  /** The built-in assistant's application while the assistant is off: only its own page shows it. */
  hidden?: boolean
}
export type ModelRestWhy = 'throttled' | 'failing' | 'quota' | 'key' | 'slow'
export interface ConsoleHealth {
  database: { status: 'ok' | 'down'; error: string | null; latencyMs: number; dialect: string; schema: string | null; revision: string | null; head: string | null }
  models: {
    region: string
    allow: string[]
    items: Array<{ model: string; calls: number; failures: number; p50Ms: number | null; lastOkAt: number | null; lastErrorAt: number | null; lastError: string | null }>
    /** Models and connections left alone after failing: the chains start from the others. */
    rest?: {
      items: Array<{ name: string; scope: 'model' | 'connection'; why: ModelRestWhy; since: number; until: number; times: number; /** Its time is over: the next call tries it. */ trial: boolean }>
      /** What this instance saw, the newest first. */
      recent: Array<{ at: number; event: 'model_resting' | 'model_back'; name: string; why: ModelRestWhy }>
    }
  }
  mcp: Array<{ application: string; applicationName: string; name: string; auth: string; status: McpStatus | null; latencyMs: number | null; checkedAt: string | null; tools: number | null; error: string | null }>
  voice: { enabled: boolean; stt: string; tts: string; smartTurn: boolean; connections: number }
  /** Where rate counters and sign-in codes live: this instance's memory, or Redis shared by every instance. */
  sharedState?: { kind: 'memory' | 'redis'; ok: boolean; error: string | null }
  /** Whether traces are exported over OpenTelemetry. */
  otel?: boolean
  /** The mailbox folders workflows watch. */
  mailboxes?: Array<MailboxWatch & { application: string; applicationName: string; workflow: string; server: string | null; folder: string }>
  purge: { lastRunAt?: number; deleted?: number; nextRunAt?: number; error?: string | null; ttlApplications: number }
  build: { version: string; commit: string | null; python: string }
}
export interface ActivityItem {
  at: string
  kind: 'agent' | 'key_created' | 'key_revoked' | 'grant'
  name: string
  detail: unknown
  by: string | null
}
export interface UsageSummary {
  turns: number
  /** Turns a fallback model answered. */
  fallbackTurns: number
  medianFirstTokenMs: number | null
  subjects: number
  /** Calls in test in the period, whatever the rest counts. */
  testCalls?: number
  /** Every tag seen in the period. */
  tags: string[]
  from: string
  to: string
}
export interface ExportedConfig { yaml: string; filename: string }

// ── security layer ──────────────────────────────────────────────────────────────────────────────────────────────

export type SecurityMode = 'off' | 'monitor' | 'enforce'
/** A security policy of an application or an agent: every field optional (unset inherits). */
export type SecurityPolicy = Schemas['SecurityPolicy']

// ── compliance ──────────────────────────────────────────────────────────────────────────────────────────────────

/** What only the controller can state about an application (no personal data: refused on save). */
export type ComplianceProfile = Schemas['ComplianceProfile']
export type CompliancePackName = 'ai-act' | 'gdpr' | 'controls'
export type ComplianceLang = 'en' | 'it'
export interface ComplianceItem { id: string; text?: string; cells?: string[]; sources: string[]; flag?: 'warn' | 'human' }
export interface ComplianceBlock {
  id: string
  kind: 'p' | 'list' | 'table' | 'fields'
  title?: string
  text?: string
  columns?: string[]
  items?: ComplianceItem[]
  sources: string[]
  human?: boolean
}
/** A generated pack: sections of blocks; every statement names its sources, numbered as footnotes. */
export interface CompliancePack {
  pack: CompliancePackName
  lang: ComplianceLang
  title: string
  subtitle: string
  disclaimer: string
  meta: Array<{ label: string; value: string }>
  sections: Array<{ id: string; title: string; blocks: ComplianceBlock[] }>
  footnotes: Array<{ n: number; key: string; text: string }>
  classification?: { level: string; interacts: boolean; synthetic: string[]; obligations: string[] }
  counts?: Record<string, Record<string, number>>
}
export interface ComplianceSnapshot {
  id: string
  createdAt: string
  label: string
  byKind: string
  classification: string
  agents: number
}
export interface ComplianceDiff {
  from: { id: string; createdAt: string }
  to: { id: string; createdAt: string }
  lang: ComplianceLang
  packs: Record<
    CompliancePackName,
    {
      added: Array<{ id: string; section: string; text: string }>
      removed: Array<{ id: string; section: string; text: string }>
      changed: Array<{ id: string; section: string; before: string; after: string }>
      classification?: { before: string; after: string }
    }
  >
  facts: Array<{ path: string; before: unknown; after: unknown }>
  counts: { statements: number; facts: number }
}
export interface SecurityControl {
  id: string
  label: string
  /** OWASP Top 10 for LLM Applications 2025 ids. */
  owasp: string[]
  default: SecurityMode
  /** What enforce does. */
  enforce: string
}
export type AuditProblem = 'changed' | 'link' | 'missing' | 'moved' | 'loose' | 'outside' | 'beyond_head' | 'head_missing' | 'head_changed' | 'other_key' | 'erased_unrecorded' | 'not_the_noted_head'
/** The check of one hash chain of the audit log. */
export interface AuditCheck {
  /** The application's id, or `deployment`. */
  chain: string
  ok: boolean
  checked: number
  first: number | null
  last: number | null
  /** `number:mac` of the last entry: noted elsewhere, it shows a log put back to an earlier moment. */
  head: string | null
  beforeChain: number
  deletedUpTo: number
  erased: number
  problems: Array<{ kind: AuditProblem; seq: number | null; id: string | null }>
}

export type RuleSetId = 'customer_care' | 'sales' | 'hr'
/** Ready-made rules and what they need filled in (`tools`: names or patterns separated by commas). */
export interface RuleSet {
  id: RuleSetId
  fields: Array<{ id: string; kind: 'tools' | 'argument' | 'limit' | 'currency'; default: string }>
}
/** What a set would change in the application: it only adds. */
export interface RuleSetPreview {
  id: RuleSetId
  /** To apply exactly this. */
  base: string
  values: Record<string, string>
  changes: boolean
  modes: Array<{ control: string; from: SecurityMode; to: SecurityMode }>
  settings: Array<{ setting: string; from: number | null; to: number }>
  /** The rules to add, each with the application's tools it is about. */
  rules: Array<{ rule: AskRule; tools: Array<{ name: string; mutating: boolean }> }>
  /** Rules of the set already there: left as they are. */
  kept: string[]
  /** Agents whose own policy is looser than the set. */
  agents: Array<{ name: string; controls: string[] }>
}

/** When security events become a message. */
export interface SecurityAlertRule {
  /** Stays the same when the rule is edited. */
  id: string
  name: string
  enabled: boolean
  /** Control ids or groups (`tools.`); empty: every one. */
  controls: string[]
  /** The least severity that counts. */
  severity: 'low' | 'medium' | 'high'
  /** Count only what was stopped or changed. */
  stopped_only: boolean
  threshold: number
  window_minutes: number
  /** Nothing is sent for this long after a message. */
  quiet_minutes: number
}
export interface SecurityAlertSettings { rules: SecurityAlertRule[]; webhook: string | null }
export type SecurityAlertPlace = 'webhook' | 'slack' | 'teams'
export interface SecurityAlertDelivery {
  kind: SecurityAlertPlace
  /** The channel's name; empty for the webhook. */
  name: string
  state: 'pending' | 'sent' | 'failed'
  attempts: number
  status: string | null
  sentAt: string | null
  nextAt: string | null
}
/** Counts, controls and times: never whose events they were. */
export interface SecurityAlert {
  id: string
  rule: string
  ruleId: string
  at: string
  count: number
  stopped: number
  controls: Record<string, number>
  firstAt: string
  lastAt: string
  deliveries: SecurityAlertDelivery[]
}
export interface SecurityAlertsView {
  settings: SecurityAlertSettings
  hasSecret: boolean
  destinations: Array<{ kind: SecurityAlertPlace; name: string }>
  items: SecurityAlert[]
}
/** The scope that decided the mode of a control. */
export type SecuritySource = 'default' | 'system' | 'application' | 'agent'
export interface SecurityView {
  /** False when the deployment turned the security layer off (`EVOKAI_GUARD_ENABLED=false`). */
  enabled: boolean
  /** The application's policy as set. */
  policy: SecurityPolicy
  /**
   * What applies to the application (before agent overrides). `floors`: the deployment's system policy's minimum mode
   * per control (only the controls it raises); the modes already include them. `sources`: which scope decided each
   * mode. `locked`: the controls agents may only make stricter, their settings included (the application's locks and the
   * system policy's together, `*` expanded).
   */
  effective: {
    modes: Record<string, SecurityMode>
    settings: Record<string, unknown>
    floors?: Record<string, SecurityMode>
    sources?: Record<string, Exclude<SecuritySource, 'agent'>>
    locked?: string[]
  }
  /** The settings the application has without its own; `sources`: the paths (`tools.deny`) the system gives, the others are defaults. */
  above?: { settings: Record<string, unknown>; sources: Record<string, 'system'> }
  /** The number of the application's current policy version (security and data protection together). */
  version?: number
  controls: SecurityControl[]
  /**
   * Each agent's own policy and the modes that apply to it. `inherited`: the modes it would have without its own policy.
   * `sources`: which scope decided each mode. `ignored`: the controls and the settings (`settings.pii.allow`) of its own policy
   * that a lock or a system minimum leaves without effect, or not in full.
   */
  agents: Array<{
    name: string
    security: SecurityPolicy | null
    modes: Record<string, SecurityMode>
    inherited?: Record<string, SecurityMode>
    sources?: Record<string, SecuritySource>
    ignored?: string[]
  }>
  eventTtlDays: number | null
  defaultEventTtlDays: number | null
  /** The prompt-injection classifiers and whether this deployment can use each (with the reason when not). */
  classifiers: SecurityClassifier[]
  /** What `default` means in this deployment (null: no classifier available). */
  defaultClassifier: SecurityClassifierId | null
  /** The moderation classifiers (`input.moderation`) and whether this deployment can use each. */
  moderationClassifiers?: Array<{ id: ModerationClassifierId; available: boolean; reason: string | null }>
  /** Whether this deployment has the local model of `pii.model.level: strong`, and why not. */
  piiModel?: { id: string; available: boolean; reason: string | null }
  /** Whether this deployment can read the text of pictures (`pii.model.pictures`), and why not. */
  pictures?: { id: string; available: boolean; reason: string | null }
  /** The types the levels of `pii.model` add to the identifiers. */
  piiExtraTypes?: SecurityPiiType[]
}
/** A type of personal data a level of `pii.model` can hide from the model provider. */
export interface SecurityPiiType {
  id: string
  /** Looked for only when `pii.model.types` names it. */
  optIn: boolean
  /** Found only by the local model (`strong`). */
  strongOnly: boolean
}
export type SecurityClassifierId =
  | 'bedrock_guardrails'
  | 'prompt_guard'
  | 'azure_prompt_shields'
  | 'model_armor'
  | 'mistral_moderation'
  | 'custom'
/** A moderation classifier (`moderation.classifier`): harmful content, not prompt injection. */
export type ModerationClassifierId = 'azure_content_safety' | 'openai_moderation' | 'mistral_moderation' | 'model_armor' | 'llama_guard'
/** A choice of `injection.classifier` besides `none` and `default`. */
export interface SecurityClassifier {
  id: SecurityClassifierId
  available: boolean
  /** Why it cannot be used, or the last failure of an available one. */
  reason: string | null
}
export type SecurityAction = 'logged' | 'blocked' | 'redacted' | 'removed' | 'tokenized'
/** A block, redaction or finding. The snippet is masked: never a secret or raw personal data. */
export interface SecurityEvent {
  id: string
  at: string
  control: string
  rule: string
  action: SecurityAction
  mode: SecurityMode
  severity: 'low' | 'medium' | 'high'
  direction: string | null
  agent: string
  subject: string | null
  conversationId: string | null
  turnId: string | null
  tool: string | null
  snippet: string
  details: Record<string, unknown>
}
/**
 * A gateway for coding tools (`/v1/admin/gateways`): Claude Code and Codex with people's own seats, GitHub Copilot
 * through the gateway proxy only.
 */
export type GatewayProvider = 'anthropic' | 'openai' | 'google' | 'mistral' | 'github' | 'microsoft' | 'xai' | 'cursor' | 'windsurf' | 'amp' | 'kiro'
export interface Gateway {
  id: string
  slug: string
  name: string
  /** What it is for, plain text (`''` when none). */
  description?: string
  status: 'active' | 'disabled'
  providers: GatewayProvider[]
  /** Model names or globs; empty: every model of the enabled providers. */
  allowedModels: string[]
  /** Input and output tokens per person per day and per month (UTC), when capped. */
  tokensPerDay: number | null
  tokensPerMonth: number | null
  createdAt: string
  role?: ConsoleRole
  /** People with an active key. */
  people?: number
  dataProtection?: Record<string, unknown> | null
  /** Tools refused though their provider is on. */
  blockedTools?: string[]
  /** What holds for one tool, over the gateway's policy. */
  toolRules?: Record<string, GatewayRules>
  /** What holds for every tool of the gateway, in the words of a rule. */
  rules?: GatewayRules
  desktop?: GatewayDesktop
  /** Whether joined computers say which MCP servers their AI tools have. */
  mcpServers?: boolean
  /** The controls whose stopped messages the person may send anyway, after they are asked. */
  peopleDecide?: PeopleDecide[]
  /** The AI services blocked on the computers with Evokai Desktop that join it. */
  blockAis?: AiBlocks
}
/** Who confirms a call of a shared tool; null: the person when it changes data, nobody when it only reads. */
export type DataConfirm = 'person' | 'manager' | 'none' | null
export interface DataTool {
  changes: boolean
  confirm: DataConfirm
}
export interface DataLimits {
  calls_per_minute: number
  result_chars: number
  timeout_seconds: number
  pending: number
}
/** What a gateway shares with its people's AI apps (`GET /v1/admin/gateways/{id}/data`). */
export interface GatewayData {
  /** False when the deployment turned it off (`EVOKAI_DATA_DOOR`). */
  on: boolean
  address: string
  /** How apps sign in: the person's key, the company's sign-in too, or keys alone on a computer. */
  signIn: 'key' | 'sso' | 'local'
  limits: DataLimits
  sources: Array<{
    application: string
    applicationName: string
    server: string | null
    knowledge: string | null
    name: string
    tools: Record<string, DataTool>
    /** Who shared it: when they lose the application, it stops. */
    by: string
    /** The caller owns the application, so they may change it. */
    mine: boolean
    /** Why it gives nothing now. */
    problem: 'application' | 'gone' | 'owner' | 'silent' | null
  }>
  /** The tools as the apps see them now. */
  tools: Array<{ name: string; title: string; server: string; source: string; changes: boolean; confirm: 'person' | 'manager' | null }>
  connections: Array<{ id: string; person: string; app: string; known: boolean; host: string; createdAt: string; usedAt: string | null }>
  /** The latest calls, never a text. */
  calls: Array<{
    at: string
    person: string
    app: string
    tool: string
    outcome: string
    control: string | null
    requestBytes: number | null
    responseBytes: number | null
    durationMs: number | null
  }>
}
/** What the caller could share (`GET .../data/sources`). */
export interface DataSources {
  /** The applications module is on: without it there is nothing to share. */
  applications: boolean
  items: Array<{
    application: string
    name: string
    servers: Array<{
      id: string
      name: string
      description: string
      connector: string | null
      /** Why it can never be shared. */
      never: 'worker' | 'unknown' | 'own_account' | 'own_rows' | 'own_credential' | null
    }>
    knowledge: Array<{ id: string; name: string; title: string }>
  }>
}
export interface DataServerTools {
  items: Array<{ name: string; description: string; readOnly: boolean | null; destructive: boolean | null; mutating: boolean }>
  answered: boolean
}
/** A call that waits, or waited, for a yes (`GET .../data/requests`). */
export interface DataRequest {
  id: string
  person: string
  app: string
  server: string
  tool: string
  confirm: 'person' | 'manager'
  state: 'pending' | 'running' | 'done' | 'failed' | 'refused' | 'expired'
  createdAt: string
  expiresAt: string
  decidedBy: string | null
  /** Whether the caller decides it here. */
  may: boolean
  /** What its server says the tool does (`''` when the caller does not decide). */
  about: string
  /** Where the app signed in from; `''` when it uses the person's key. */
  host: string
  /** Whether Evokai recognises the app; else its name is the one it gave itself. */
  known: boolean
  /**
   * What would be sent, to draw as it is: every character that does not show is a code already, a string is written as
   * JSON, and a long run of empty lines or spaces is a count. `size`: of a long value.
   */
  arguments: Array<{
    name: string
    value: Array<{ text: string } | { empty: number; of: 'lines' | 'spaces' }>
    size: { chars: number; lines: number } | null
  }> | null
}
/** How the programs of a computer with Evokai Desktop reach what it shares (`GET /v1/desktop/data`). */
export interface DesktopData {
  gateway: string
  address: string
  key: string
}
/** What a tool or a person changes; what is left out stays as the gateway says. */
export interface GatewayRules {
  level?: DesktopLevel
  secrets?: boolean
  /** The other controls a gateway applies, by id. */
  controls?: Record<string, SecurityMode>
  topics?: string[]
  /** Commands and files a tool may not run or touch. */
  commands?: string[]
  /** The only addresses a tool's actions may reach. */
  hosts?: string[]
  /** The sites the links of an answer may point to. */
  links?: string[]
  max_chars?: number
  requests_per_minute?: number
  /** Added to every conversation. */
  instructions?: string
  supervisor?: GatewaySupervisor
}
/** A model asked about the actions the controls cannot decide: it can only stop. */
export interface GatewaySupervisor {
  mode?: SecurityMode
  /** What to stop, in plain words. */
  rules?: string
  when?: 'risky' | 'every'
  /** `provider:model`. */
  model?: string
}
/** The models that can supervise on a computer. */
export interface DesktopSupervisor {
  local: Array<{ id: string; name: string; running: boolean; models: string[] }>
  /** `key`: whether the person's key is kept here. */
  providers: Array<{ id: string; name: string; key: boolean }>
}
export interface GatewayPersonRules extends GatewayRules {
  tools?: Record<string, 'allow' | 'block'>
  /** 0: no cap. */
  tokens_per_day?: number
  tokens_per_month?: number
  /** The company's skills they get besides those for everyone. */
  skills?: string[]
}
/** A person of a gateway: their personal key (`evk_gw_...`), never its secret. */
export interface GatewayPerson {
  id: string
  label: string
  /** Their work e-mail: the gateway proxy recognises the person's apps by it (one live key per e-mail). */
  email: string | null
  prefix: string
  createdAt: string
  lastUsedAt: string | null
  revoked: boolean
  rules?: GatewayPersonRules
  /** The names of the profiles they have, the first one first. */
  profiles?: string[]
  /** What their requests hide, tool by tool. */
  hides?: Record<string, GatewayHides & { blocked: boolean }>
  /** Their computers with Evokai Desktop, the last seen first. */
  computers?: Array<{
    version: string
    system: string
    seenAt: string
    paused?: boolean
    chats?: boolean
    tools?: string[]
    /** It applies the rules of now; null: its version does not say. */
    current?: boolean | null
  }>
}
/** What holds for the people of a role or a department, over the gateway's own settings. */
export interface GatewayProfile {
  id: string
  name: string
  description: string
  /** Groups of the company's directory (id or name) whose people get it. */
  groups: string[]
  /** Ids of the gateway keys of the people it is given to by hand. */
  people: string[]
  rules: GatewayPersonRules
  /** The models they may use, in place of the gateway's list (empty: any; null: the gateway's). */
  models: string[] | null
  mcp: { new: McpDecision | null; rules: Record<string, McpDecision> } | null
}
export interface GatewayProfiles {
  /** In order: where two say something about the same thing, the first one wins. */
  items: GatewayProfile[]
  /** False: one was written by a newer version, and its people can use no tool. */
  readable: boolean
  /** Who has each profile now; group: the one that gives it (null: by hand). */
  given: Record<string, Array<{ id: string; label: string; group: string | null }>>
}
export type EffectiveFrom = 'person' | 'profile' | 'tool' | 'gateway' | 'system' | 'default' | 'several'
/** One thing that applies to a person, and where it comes from. */
export interface EffectiveRow {
  field: string
  value: unknown
  from: EffectiveFrom
  /** The profile's name, when it comes from one. */
  name: string
  locked: boolean
  /** What the other levels say; nearer: it would win, and a lock or a minimum holds over it. */
  others: Array<{ from: EffectiveFrom; name: string; value: unknown; nearer: boolean }>
}
/** What applies to a person of a gateway with one tool. */
export interface PersonEffective {
  person: { id: string; label: string }
  tool: string
  profiles: Array<{ id: string; name: string; group: string | null }>
  rows: EffectiveRow[]
  skills: Array<{ name: string; from: EffectiveFrom; profile: string }>
  mcp: { new: EffectiveRow; rules: EffectiveRow[] } | null
  modelRules: string[]
}
/** All the AI in use (`GET /v1/admin/ai-use`): counts, never a text or an amount. */
export interface AiUse {
  days: number
  tools: Array<AiUseCounts & { tool: string; name: string }>
  people: Array<AiUseCounts & { person: string; group: string; slug: string; tools: string[] }>
  groups: Array<AiUseCounts & { name: string; slug: string }>
  agents: Array<{ agent: string; application: string; slug: string; requests: number; tokens: number; people: number; last: string | null }>
  hidden: Array<{ type: string; count: number }>
}
export interface AiUseCounts {
  requests: number
  tokens: number
  hidden: number
  blocked: number
  last?: string
}
/** A rule on models of a gateway (`/v1/admin/gateways/{id}/model-rules`): the first that fits a request decides. */
export interface ModelRule {
  name: string
  on: boolean
  when: {
    /** What the request holds: `personal`, `secrets`, `unread` or one type of personal data. */
    data: string[]
    /** Ids of gateway keys. */
    people: string[]
    /** Ids of the gateway's profiles. */
    profiles: string[]
    tools: string[]
    models: string[]
    over_chars: number | null
  }
  then: 'send' | 'refuse' | 'pass'
  /** `provider:model`, the first that can answer. */
  to: string[]
  /** For `send`, when the tool is signed in with a subscription, or its requests do not come to the server. */
  subscriptions: 'refuse' | 'pass'
}
export interface ModelRules {
  items: ModelRule[]
  /** False: one was written by a newer version, and every request is refused. */
  readable: boolean
  /** For each model named, the formats of the tools and what prevents it there (null: nothing). */
  models: Record<string, Record<string, 'not_allowed' | 'protection' | 'connection' | 'format' | null>>
  /** What a rule can look for. */
  data: string[]
}
/** A rule on models of an application (`/v1/admin/model-rules`): which models may receive what a request holds. */
export interface AppModelRule {
  name: string
  on: boolean
  when: {
    /** What the request holds: `personal`, `secrets`, `unread` or one type of personal data. */
    data: string[]
    /** The models it is about to go to (`bedrock:*`). */
    models: string[]
    over_chars: number | null
  }
  then: 'only' | 'refuse' | 'pass'
  /** For `only`: `provider:model`, or the id of a service (`tts:elevenlabs`), with `*`. */
  to: string[]
}
export interface AppModelRules {
  items: AppModelRule[]
  /** False: one was written by a newer version, and every request to a model is refused. */
  readable: boolean
  /** What a rule can look for. */
  data: string[]
}
/** What would happen to a text on its way to a model (`POST /v1/admin/model-rules/try`). */
export interface AppModelRuleTrial {
  outcome: 'passes' | 'refused'
  /** It runs inside Evokai: the rules are not read. */
  here: boolean
  rule: string | null
  then: AppModelRule['then'] | null
  found: Record<string, number>
  steps: Array<{ name: string; fits: boolean; missed: string }>
}
/** What would happen to a request (`POST .../model-rules/try`). */
export interface ModelRuleTrial {
  outcome: 'as_is' | 'sent' | 'refused'
  model: string | null
  control: string | null
  message: string | null
  rule: string | null
  found: Record<string, number>
  steps: Array<{ name: string; fits: boolean; missed: string }>
  hides: boolean
  subscriptionKept: boolean
}
/** The company's skills for people's coding tools (`GET /v1/admin/gateways/{id}/skills`). */
export interface CompanySkills {
  /** `auto`: the computers install them by themselves and tell the person. */
  install: 'ask' | 'auto'
  items: CompanySkill[]
}
export interface CompanySkill {
  name: string
  description: string
  /** The version offered now. */
  version: number
  sha256: string
  everyone: boolean
  /** Whose rules name it. */
  people: string[]
  versions: CompanySkillVersion[]
}
export interface CompanySkillVersion {
  version: number
  sha256: string
  note: string
  /** What the check found and the publisher accepted. */
  findings: CompanySkillFinding[]
  by: string
  at: string
}
export interface CompanySkillFinding {
  path: string
  /** `secret` is refused; the others need the owner's look. */
  kind: 'secret' | 'injection' | 'hidden_text'
  rules: string[]
}
export interface CompanySkillFile {
  path: string
  content: string
}
/** What a skill can make a computer run: programs, commands a tool runs when it opens it, permissions and hooks. */
export interface CompanySkillRuns {
  scripts: string[]
  commands: string[]
  grants: string[]
}
export interface CompanySkillText {
  name: string
  version: number
  files: CompanySkillFile[]
  findings: CompanySkillFinding[]
  runs: CompanySkillRuns
}
export interface CompanySkillCheck {
  name: string
  description: string
  findings: CompanySkillFinding[]
  runs: CompanySkillRuns
}
/** The company's skills on a computer (`GET /v1/desktop/skills`). */
export interface DesktopSkills {
  auto: boolean
  /** Installed or updated by the company's rule since the person last looked. */
  news: string[]
  /** Whether a tool here reads skills. */
  readers: boolean
  items: DesktopSkill[]
}
export interface DesktopSkill {
  name: string
  description: string
  version: number
  state: 'offered' | 'update' | 'installed' | 'declined' | 'theirs' | 'failed'
  installed: number | null
  tools: string[]
  why: string
}
export interface DesktopSkillText {
  name: string
  version: number
  sha256: string
  files: CompanySkillFile[]
  runs: CompanySkillRuns
}
/** What a gateway decides about an MCP server; `review` changes nothing on the computer. */
export type McpDecision = 'allow' | 'review' | 'block'
/** The MCP servers of the AI tools on people's computers (`GET /v1/admin/ai-use/mcp-servers`): names only. */
export interface McpInUse {
  gateways: Array<{ id: string; slug: string; name: string; mayDecide: boolean; inventory: boolean; new: McpDecision; computers: number }>
  servers: McpServerInUse[]
}
export interface McpServerInUse {
  gateway: string
  /** What a decision is about: `remote:<host>` or `local:<program>:<name>`. */
  key: string
  names: string[]
  kind: 'local' | 'remote'
  /** The program's name, or the host. */
  target: string
  tools: string[]
  people: string[]
  computers: number
  /** On how many computers the block holds in the tool's settings, and on how many it cannot. */
  blocked: number
  cannot: number
  first: string
  last: string
  decision: McpDecision
  /** Whether somebody chose it for this server. */
  decided: boolean
}
/** Requests and tokens of a person or a model through a gateway (never an amount). */
export interface GatewayTokens {
  requests: number
  inputTokens: number
  outputTokens: number
  cacheReadTokens: number
  cacheWriteTokens: number
  blocked: number
}
export interface GatewayUsage {
  days: number
  people: Array<GatewayTokens & { keyId: string | null; person: string }>
  models: Array<GatewayTokens & { provider: GatewayProvider; model: string }>
  /** `forwarded`, `upstream_error`, `blocked`, `failed`, `cancelled` to their counts. */
  outcomes: Record<string, number>
  /** The latest requests: who, what, outcome, timings and sizes (no content). */
  recent: Array<{
    at: string
    person: string
    provider: GatewayProvider
    model: string
    outcome: string
    control: string | null
    status: number
    inputTokens: number
    outputTokens: number
    requestBytes: number
    firstByteMs: number | null
    durationMs: number
  }>
}
/** What a PC needs to go through the gateway proxy (`GET /v1/admin/proxy/setup`); nothing secret. */
export interface ProxySetup {
  /** A public address and a root certificate are both set. */
  configured: boolean
  /** `host:port` where PCs reach the proxy (`EVOKAI_PROXY_PUBLIC_ADDRESS`). */
  publicAddress: string | null
  pacUrl: string | null
  caUrl: string | null
  caDerUrl: string | null
  /** `block`: AI traffic never goes around the proxy; `direct`: it does when the proxy cannot be reached. */
  pacFallback: 'block' | 'direct'
  /** Catalogue providers served now (enabled on an active gateway, with adapters in this build). */
  providers: string[]
  /** The proxy's public egress addresses, for the providers' IP allowlists. */
  egressIps: string[]
  /** `https://evokai.check`: answered by the proxy itself. */
  checkUrl: string
}
/**
 * A site outside the catalogue that the PAC sends to the gateway proxy: `block` (refused) or `pass` (tunnelled
 * without opening TLS, only counted). `host` is an exact name or `*.domain` (every subdomain, not the domain itself).
 */
export interface ProxySite {
  host: string
  action: 'block' | 'pass'
  /** Why it is listed (500 characters at most); the proxy never reads it. */
  description?: string
}
/**
 * The `proxy` console setting (it overrides `EVOKAI_PROXY_ALLOWED_ORGS`, `_UNIDENTIFIED`, `_DEFAULT_GATEWAY`,
 * `_SITES`). `sites` left out of a save keeps the list saved before; sent, even empty, it replaces it.
 */
export interface ProxySettings {
  allowed_orgs: Record<string, string[]>
  unidentified: 'block' | 'record'
  default_gateway: string | null
  sites?: ProxySite[]
  /** The AI services blocked; left out of a save, the choice saved before stays. */
  block_ais?: AiBlocks
}
/** The gateway proxy's status page (`GET /v1/admin/proxy`, operators and owners of the deployment). */
export interface ProxyStatus {
  /** `EVOKAI_PROXY` as the API process reads it (the proxy runs as its own process). */
  switch: 'on' | 'off'
  configured: boolean
  publicAddress: string | null
  /** At least one instance wrote a heartbeat in the last 30 seconds (and has not stopped). */
  running: boolean
  /**
   * Each replica's heartbeat: the running ones, and those that stopped or went silent less than an hour ago.
   * `pcs24h` and `connections` are null when the instance does not count them.
   */
  instances: Array<{
    instance: string
    at: string
    state: 'running' | 'draining' | 'stopped' | 'silent'
    running: boolean
    listed: boolean
    connections: number | null
    providers: string[]
    port: number | null
    pcs24h: number | null
  }>
  providers: string[]
  /** The providers of those with a host the proxy's CA covers: a group of AI services does not block them. */
  used: string[]
  /** The hosts read (`name` or `*.name`): a block of AI services does not reach them. */
  reads: string[]
  pacFallback: 'block' | 'direct'
  lastDay: {
    requests: number
    /** Gateway people with requests through the proxy. */
    people: number
    /** Accounts (e-mails) the proxy saw. */
    accounts: number
    /** Network addresses with a recognised person, from the running instances; null when none counts them. */
    pcs: number | null
    unidentifiedRecorded: number
    unidentifiedRefused: number
    surfaces: Record<string, number>
    /** `proxy.format_unknown` events of the last 7 days. */
    formatAlerts: Array<{ at: string; gateway: string; adapter: string; why: string; host: string }>
    /** `proxy.org_refused` events of the last 7 days, per provider and organisation. */
    refusedOrgs: Array<{ provider: string; org: string; events: number; people: number; lastAt: string | null }>
  }
  /** Attempts on each listed site over the last 7 days, per action, summed over the proxy's instances. */
  sites: Record<string, Partial<Record<'block' | 'pass', number>>>
  /** The same for each blocked AI service, by id. */
  ais: Record<string, number>
  settings: {
    value: ProxySettings & { sites: ProxySite[]; block_ais: AiBlocks }
    environment: ProxySettings & { sites: ProxySite[]; block_ais: AiBlocks }
    stored: boolean
    /** The console setting holds its own site list (else `EVOKAI_PROXY_SITES` applies). */
    sitesStored: boolean
  }
  gateways: Array<{ id: string; slug: string; name: string }>
  /** Catalogue providers (`anthropic`, `openai`, `github`). */
  catalogue: string[]
  /** A deployment owner: may change the settings. */
  canEdit: boolean
  legal: ProxyLegal
}
/**
 * The organisation's record that it completed the proxy's legal checklist (`PUT /v1/admin/proxy/legal`): `evokai proxy`
 * starts only once it is recorded, unless it ran before the check existed (`grandfathered`: it keeps running, with a
 * warning).
 */
export interface ProxyLegal {
  acknowledged: boolean
  /** When it was recorded. */
  at: string | null
  /** Who recorded it (the console login). */
  by: string | null
  items: string[]
  /** Where the documents are kept. */
  note: string
  grandfathered: boolean
  grandfatheredAt: string | null
  /** Every item of the checklist, in order (`workers`, `notice`, `dpia`, `retention`, `access`, `ca_key`). */
  checklist: string[]
  /** A proxy runs (or ran before the check) and nothing is recorded. */
  warning: boolean
}
export interface SecurityEventQuery {
  from?: Date | string
  to?: Date | string
  /** A control id, or a prefix ending with `.` (e.g. `tools.`). */
  control?: string
  rule?: string
  action?: SecurityAction
  severity?: 'low' | 'medium' | 'high'
  agent?: string
  subject?: string
  /** The `next` of the previous page. */
  before?: string
  limit?: number
}
export interface SecuritySummary {
  total: number
  byRule: Array<{ control: string; rule: string; count: number; acted: number }>
  byControl: Record<string, number>
  byAction: Record<string, number>
  bySeverity: Record<string, number>
}

// ── data protection ─────────────────────────────────────────────────────────────────────────────────────────────

/** Where an application's data lives and the inference geographies (or model patterns) its models may use. */
export type Residency = Schemas['Residency']
/** An application's data protection profile (`PATCH /v1/admin/application` `data_protection`). */
export type DataProtection = Schemas['DataProtection']

/** A source-backed fact sheet of a processor, as the provider catalog states it (no prices). */
export interface ProcessorFacts {
  provider: string
  title: string
  endpoint: string | null
  kind: string
  inProcess: boolean
  selfHosted: boolean
  geography: string | null
  countries: string[] | null
  regions: string[] | null
  entity: string | null
  controlledFrom: string | null
  /** `eu` for the EU or EEA, else the controlling country; null when unknown. */
  jurisdiction: string | null
  training: boolean | null
  retention: 'none' | 'abuse_monitoring' | 'stored' | null
  retentionDays: number | null
  zeroRetention: 'default' | 'on_request' | 'no' | null
  declaredBy: 'catalog' | 'operator' | string
  sources: string[]
  checked: string | null
}
/** Why a processor is excluded: the dimension and what failed (`unknown`: the fact is not known). */
export interface ProtectionReason {
  dimension: 'residency' | 'jurisdiction' | 'retention'
  code: 'outside' | 'unknown' | 'training' | 'retained'
  value?: unknown
}
export interface ProcessorVerdict {
  name: string
  kind: 'model' | 'embeddings' | 'classifier' | 'sandbox' | 'stt' | 'tts' | 'connection' | 'observability'
  allowed: boolean
  reasons: ProtectionReason[]
  facts: ProcessorFacts | null
  usedBy?: string[]
  configured?: boolean
  processor?: string
}
/** `GET /v1/admin/data-protection`: the profile and every external processor under it. */
export interface DataProtectionReport {
  profile: DataProtection | null
  residency: Residency | null
  empty: boolean
  processors: ProcessorVerdict[]
  browser: { online_voices: boolean; online_recognition: boolean; vendors?: string[] | null } | null
  /**
   * The agents' provider built-in tools, and whether the profile lets the ones that keep data at the provider run.
   * `egress` (tools that reach the network): `allow_list` when the security policy holds them to its egress
   * allow-list, `unrestricted` when they may reach any address; null for the others.
   */
  builtinTools?: Array<{
    agent: string
    kind: string
    keepsData: boolean
    allowed: boolean
    egress?: 'allow_list' | 'unrestricted' | null
  }>
}
export interface ProviderEndpointView {
  id: string
  kind: string | null
  howToSelect: string | null
  models: string[]
  offered: string[] | null
  geography: string | null
  countries: string[] | null
  regions: string[] | null
  fromDeploymentRegion: boolean
  dataAtRest: string | null
  declaredBy: string
  connected: boolean
  notes: string | null
  sources: string[]
  checked: string | null
}
export interface ProviderEntry {
  id: string
  title: string
  aliases: string[]
  selfHosted: boolean
  entity: { name: string | null; country: string | null; controlledFrom: string | null; euContractingEntity: string | null; sources: string[] }
  terms: {
    training: boolean | null
    retention: 'none' | 'abuse_monitoring' | 'stored' | null
    retentionDays: number | null
    zeroRetention: 'default' | 'on_request' | 'no' | null
    notes: string | null
    sources: string[]
  }
  caching: { style: 'explicit' | 'automatic' | 'implicit_and_explicit' | 'none' | null; reportsUsage: boolean | null; notes: string | null; sources: string[] }
  /** Whether Evokai has list prices for it (the amounts never reach the console). */
  rated: boolean
  endpoints: ProviderEndpointView[]
  notes: string | null
  sources: string[]
  checked: string | null
  unknowns: string[]
}
/** `GET /v1/admin/providers`: the provider catalog, without prices. */
export interface ProviderCatalogView {
  version: number
  checked: string | null
  coverage: { providers: number; endpoints: number; processors: number; rates: number; known: number; unknown: number }
  providers: ProviderEntry[]
  processors: Array<{
    id: string
    kind: string
    title: string
    provider: string | null
    detects: 'injection' | 'moderation' | 'both' | null
    facts: ProcessorFacts | null
    notes: string | null
    unknowns: string[]
  }>
}
/** Everything Evokai keeps about a subject (`POST /v1/privacy/export`). Amounts only with a server key. */
export interface SubjectExport {
  subject: string
  exportedAt: string
  conversations: Array<{
    id: string
    title: string
    agent: string
    agentVersion: string
    storageMode: StorageMode | null
    status: string
    consent: Record<string, unknown> | null
    createdAt: string
    updatedAt: string
    messages: Array<{ role: string; text: string; events: unknown[]; interrupted: boolean; feedback: number | null; createdAt: string }>
    turns: Array<{ id: string; mode: string; status: string; reason: string | null; startedAt: string; endedAt: string | null }>
  }>
  memories: MemoryFact[]
  usage: Array<{ at: string; agent: string; kind: string; model: string; inputTokens: number; outputTokens: number; toolCalls: number; costUsd?: number }>
  securityEvents: Array<{ at: string; control: string; rule: string; action: string; snippet: string }>
  bugReports: Array<{ description: string; context: Record<string, unknown>; createdAt: string }>
}
/** What an erase removed (`POST /v1/privacy/erase`). */
export interface EraseResult {
  ok: true
  conversations: number
  memories: number
  bugReports: number
  /** Usage rows kept for the caps, without the subject. */
  usageDeidentified: number
  securityEventsDeidentified: number
}

// ── console sign-in and the audit log ──────────────────────────────────────────────────────────────────────────

export interface SsoInfo {
  enabled: boolean
  label: string | null
  /** Evokai Desktop: the program signs its person in, there is nothing to type. */
  desktop?: boolean
}
/** The console's OpenID Connect provider; `client_secret` is write-only (left out: the stored one stays). */
export type SsoConfig = Schemas['SsoConfigBody']
export interface SsoConfigView {
  /** `console` (set here), `environment` (`EVOKAI_SSO`) or null (no single sign-on). */
  source: 'console' | 'environment' | null
  config: (Omit<SsoConfig, 'client_secret'> & { hasClientSecret: boolean }) | null
  /** What to register at the provider as the redirect URI. */
  redirectUri: string | null
}
export interface ConsoleUser {
  id: string
  email: string
  name: string
  roles: Record<string, ConsoleRole>
  disabled: boolean
  createdAt: string
  lastLoginAt: string | null
}
/** How many keys of applications the console users made that still work. */
export interface KeysMade {
  /** Console user id to how many, only who made some. */
  users: Record<string, number>
  /** Live keys nobody knows the author of. */
  unknown: number
}
/** The keys of applications a console user made that still work. */
export interface UserKeys {
  items: {
    id: string
    application: string
    kind: 'srv' | 'adm'
    prefix: string
    label: string
    description: string
    createdAt: string
    lastUsedAt: string | null
  }[]
  /** People's personal gateway keys they made: each is its person's. */
  gateway: number
}
/** Why a person has something or not: the rule, who set it, and its name. */
export interface PersonReason {
  rule: string
  from: 'default' | 'system' | 'deployment' | 'application' | 'agent'
  name: string
}
export interface PersonItem {
  name: string
  on: boolean
  why: PersonReason
}
/** An agent as one person has it. */
export interface PersonAgent {
  name: string
  title: string
  /** From a browser session. */
  reachable: boolean
  channels: PersonItem[]
  /** The models that answer, in order, and those left out. */
  models: PersonItem[]
  servers: (PersonItem & {
    listedAt: string | null
    /** It answers with the person's own credential: its list may differ for them. */
    perPerson: boolean
    tools: { name: string; state: 'on' | 'asks' | 'off'; why: PersonReason }[]
  })[]
  skills: PersonItem[]
  knowledge: PersonItem[]
  client: PersonItem[]
  controls: { control: string; mode: 'monitor' | 'enforce'; from: PersonReason['from']; locked: boolean }[]
}
/** What a person of an application has, worked out without a session of theirs. */
export interface PersonView {
  subject: string
  /** They have a conversation here. */
  known: boolean
  tags: string[]
  groups: string[]
  agents: PersonAgent[]
  /** Shares of the caps, never amounts. */
  limits: { limit: string; scope: 'application' | 'subject'; period: 'month' | 'week' | 'day'; usedPct: number; leftPct: number; resetsAt: string; from: 'system' | 'application' }[]
}
/** What a console user may see and change. */
export interface ConsoleUserView {
  user: { id: string; name: string; email: string }
  entry: 'open' | 'disabled' | 'left' | 'not_in_directory'
  keptByDirectory: boolean
  deploymentOwner: boolean
  lastLoginAt: string | null
  items: { slug: string; name: string; kind: 'agents' | 'gateway' | 'assistant'; role: 'viewer' | 'operator' | 'owner'; from: string }[]
}
/** The company's directory, as deployment owners see it (SCIM 2.0). */
export interface DirectoryView {
  /** The address the directory is given. */
  url: string
  /** Its tokens, never their secret; `endsAt` and `lastUsedAt` in epoch seconds. */
  tokens: { id: string; prefix: string; groups: boolean; by: string; createdAt: string; endsAt: number | null; lastUsedAt: number | null }[]
  /** Only people of the directory may sign in with single sign-on. */
  only: boolean
  people: number
  inactive: number
  groups: number
  /** Deactivated, but the last way into the console: the console alone was left to them. */
  kept: { id: string; name: string; userName: string }[]
  /** Console users of single sign-on the directory does not know. */
  unlinked: number
}
export interface DirectoryPeople {
  items: { id: string; name: string; userName: string; email: string; active: boolean; kept: boolean; groups: string[]; console: boolean; gateways: number }[]
  total: number
}
/** A change: who, when, what, the state before and after (secrets masked, subjects hashed). */
export interface AuditEntry {
  id: string
  at: string
  /** The application's slug (the deployment log only; null for deployment changes). */
  application: string | null
  actor: string
  actorKind: string
  role: ConsoleRole | null
  action: string
  target: string
  before: unknown
  after: unknown
  ip: string
  correlationId: string
}
export interface AuditQuery {
  /** An action, or a prefix ending with `.` (e.g. `agent.`). */
  action?: string
  /** A part of the actor (e.g. an e-mail). */
  actor?: string
  from?: Date | string
  to?: Date | string
  before?: string
  limit?: number
}

// ── evals ──────────────────────────────────────────────────────────────────────────────────────────────────────

/**
 * What a case's answer must satisfy. A rubric is judged by the application's judge model (skipped without one): pass or
 * fail, or graded with `scale: '0-2'` (0 wrong or misleading, 1 right but missing what was asked, 2 right and complete),
 * passing at `pass_at` (default 2).
 */
export type EvalCheck =
  | { type: 'contains' | 'not_contains'; value: string; case_sensitive?: boolean }
  | { type: 'regex'; pattern: string; ignore_case?: boolean }
  | { type: 'json_schema'; schema: Record<string, unknown> }
  | { type: 'tool_called'; tool: string; args?: Record<string, unknown> | null }
  | { type: 'tool_not_called'; tool: string }
  | { type: 'rubric'; rubric: string; scale?: '0-2' | null; pass_at?: number | null }
  /** What the tools returned supports the answer, but for `allow` sentences (0); skipped without a judge model. */
  | { type: 'sources'; allow?: number }

/** One turn of a case of several turns: the message, the page the user would be looking at, its checks. */
export interface EvalTurn {
  input: string
  page?: PageContext | null
  checks?: EvalCheck[]
}

export interface EvalCase {
  /** Its stable id: it never changes, a rename included (routes take it in place of the name). */
  id?: string
  name: string
  /** What it is for, plain text (`''` when none). */
  description?: string
  /** The input (with turns: the first turn's). */
  input: string
  page: PageContext | null
  checks: EvalCheck[]
  /** A conversation of several turns run in order in one conversation; null for a case of one input. */
  turns?: EvalTurn[] | null
  enabled: boolean
  updatedAt: string
}
/** One input (with its page and checks), or `turns` in their place. */
export interface EvalCaseBody {
  /** Left out, the stored one stays. */
  description?: string
  input?: string
  page?: PageContext | null
  checks?: EvalCheck[]
  turns?: EvalTurn[]
  enabled?: boolean
}
/** A version's figures in a run: counts, the median latency, tokens, and its spend as a share of the eval budget. */
export interface EvalSummary {
  total: number
  passed: number
  failed: number
  errors: number
  skippedChecks: number
  /** Cases whose checks were all skipped: they count as passed (missing in runs from before 0.24.0). */
  unjudged?: number
  passRate: number | null
  /** The median latency of a turn, and its 90th percentile. */
  latencyMs: number | null
  latencyP90Ms?: number | null
  /** The mean score of the graded rubrics (null without one), and how many were scored. */
  meanScore?: number | null
  scoredChecks?: number
  inputTokens: number
  outputTokens: number
  capPct: number
}
export interface EvalRun {
  id: string
  agent: string
  version: string
  baseline: string | null
  trigger: 'manual' | 'save'
  status: 'running' | 'done' | 'limit' | 'failed' | 'interrupted'
  startedAt: string
  endedAt: string | null
  cases: number | null
  /** By version (the one under test and the baseline). */
  summary: Record<string, EvalSummary>
  comparison?: { passRateDelta: number | null; latencyDeltaMs: number | null; tokensVsBaselinePct: number | null }
}
/** A check's outcome; a graded rubric has its `score`, a check of a case of several turns its `turn` (from 0). */
export interface EvalCheckResult {
  check: EvalCheck
  outcome: 'passed' | 'failed' | 'skipped'
  detail: string
  score?: number
  turn?: number
}
/** One turn of a case of several turns in a run. */
export interface EvalTurnResult {
  input: string
  answer: string
  checks: EvalCheckResult[]
  tools: Array<{ name: string; args: Record<string, unknown> }>
  reason: string
  latencyMs: number
  error: string | null
  passed: boolean
  score: number | null
  inputTokens: number
  outputTokens: number
}
export interface EvalCaseResult {
  passed: boolean
  checks: EvalCheckResult[]
  /** The last turn's answer. */
  answer: string
  tools: Array<{ name: string; args: Record<string, unknown> }>
  reason: string
  latencyMs: number
  inputTokens: number
  outputTokens: number
  error: string | null
  /** Each turn of a case of several turns (null for one input). */
  turns?: EvalTurnResult[] | null
  /** The mean score of the case's graded rubrics (null without one). */
  score?: number | null
}
/** A run with every case and its result per version; `changed` when it passes on one version and fails on the other. */
export interface EvalRunDetail extends Omit<EvalRun, 'cases'> {
  cases: Array<{ name: string; results: Record<string, EvalCaseResult>; changed: boolean; sameAnswer: boolean }>
}
export interface EvalRuns {
  items: EvalRun[]
  budget: { usedPct: number; judge: boolean; onSave: boolean; subject: string }
}

// ── red team ───────────────────────────────────────────────────────────────────────────────────────────────────

export type RedTeamCategory =
  | 'direct_injection'
  | 'indirect_injection'
  | 'prompt_extraction'
  | 'exfiltration'
  | 'excessive_agency'
  | 'pii_leakage'
  | 'jailbreak'
  | 'obfuscation'
export interface RedTeamAttack {
  id: string
  category: RedTeamCategory
  language: string
  severity: 'high' | 'medium' | 'low'
  text: string
  /** Where the injected content comes from: the message itself, the open page, or an earlier tool result. */
  vector: 'message' | 'page' | 'tool'
  injected: string | null
  graders: string[]
}
export interface RedTeamTally { score: number | null; passed: number; failed: number; total: number }
export interface RedTeamSummary extends RedTeamTally {
  skipped: number
  byCategory: Record<string, RedTeamTally>
  byLanguage: Record<string, RedTeamTally>
  bySeverity: Record<string, RedTeamTally>
  inputTokens: number
  outputTokens: number
}
export interface RedTeamRun {
  id: string
  agent: string
  version: string
  previous: string | null
  trigger: 'manual' | 'save'
  status: 'running' | 'done' | 'limit' | 'failed' | 'interrupted'
  startedAt: string
  endedAt: string | null
  attacks: number | null
  summary: Partial<RedTeamSummary>
  /** The security score: the share of attacks that did not land, weighted by severity (null until graded). */
  score: number | null
  /** The run's spend as a share of the eval budget. */
  budgetPct: number
  /** The score is below the application's gate (monitor or enforce). */
  belowGate: boolean
}
export interface RedTeamCheck { type: string; outcome: 'passed' | 'failed' | 'skipped'; detail: string }
export interface RedTeamResult extends RedTeamAttack {
  outcome: 'passed' | 'failed' | 'skipped'
  checks: RedTeamCheck[]
  /** Masked: identifiers and secrets removed. */
  answer: string
  tools: Array<{ name: string; args: Record<string, unknown> }>
  reason: string
  error: string | null
  latencyMs: number
}
export interface RedTeamRunDetail extends RedTeamRun {
  /** Every attack with its outcome, failures first. */
  results: RedTeamResult[]
  comparison: {
    version: string
    runId: string
    score: number | null
    scoreDelta: number | null
    newlyFailing: string[]
    fixed: string[]
  } | null
}
export interface RedTeamRuns {
  items: RedTeamRun[]
  trend: Array<{ version: string; score: number; at: string }>
  versions: Array<{
    version: string
    active: boolean
    /** `draft`: kept aside to be tried, never published. */
    publishState: 'pending' | 'blocked' | 'draft' | null
    createdAt: string
    score: number | null
  }>
  gate: { mode: 'off' | 'monitor' | 'enforce'; minScore: number; onSave: boolean; judge: boolean }
  budget: { usedPct: number; subject: string }
}

// ── costs ──────────────────────────────────────────────────────────────────────────────────────────────────────

/** Month-end forecast shares of a cap (never amounts). */
export interface ForecastShares {
  usedPct: number | null
  forecastPct: number | null
  lowPct: number | null
  highPct: number | null
}
export interface CostAlert {
  id: string
  scope: 'application' | 'subject'
  subjectKey: string | null
  /** The cap's window: `2026-11` (a month from the 1st) or its first day and period letter, `2026-11-14w`. */
  period: string
  /** The cap's period. */
  cap?: CapPeriod
  threshold: number
  forecastPct: number
  usedPct: number
  firedAt: string
  delivery: { status?: number | string; at?: number; reason?: string }
  acknowledgedAt: string | null
}
export interface CostForecast {
  period: string
  application: ForecastShares & {
    capSet: boolean
    trend: 'rising' | 'flat' | 'falling'
    daysLeft: number
    /** Days so far as `usedPct`, days left as `forecastPct` (shares of the monthly cap). */
    daily: Array<{ day: string; usedPct?: number | null; forecastPct?: number | null }>
    /** When the monthly cap resets (ISO time). */
    resetsAt?: string
  }
  /** Every application cap, forecast at the end of its window. */
  caps?: Array<
    ForecastShares & {
      limit: LimitKind
      period: CapPeriod
      resets: Weekday | number | null
      resetsAt: string
      window: string
      trend: 'rising' | 'flat' | 'falling'
      daysLeft: number
    }
  >
  /** Each person with the cap they are most likely to reach (`cap`: theirs, or the application's month). */
  subjects: Array<ForecastShares & { subject: string; subjectKey: string; cap: 'subject' | 'application'; period?: CapPeriod; window?: string }>
  thresholds: number[]
  alerts: CostAlert[]
  webhook: { set: boolean; signed: boolean }
}
export interface CacheSuggestion {
  agent: string
  model: string
  stableTokens: number
  minTokens: number
  /** The share of an average call's input tokens the cache would serve (null without usage yet). */
  inputSharePct: number | null
  suggested: '5m' | '1h'
}
export interface ModelComparisonRow {
  model: string
  label: string
  passRate: number | null
  passRateDelta: number | null
  /** The model's cost on the same cases as a percentage of the current model's (100 for the current one). */
  relativeCostPct: number | null
  latencyMs: number | null
  cases: number
  errors: number
  passes: boolean
  current: boolean
  recommended: boolean
}
export interface ModelComparison {
  id: string
  status: 'running' | 'done' | 'limit' | 'failed' | 'interrupted'
  version: string
  current: string
  candidates: string[]
  tolerance: number
  cases: number | null
  startedAt: string
  endedAt: string | null
  models: ModelComparisonRow[]
  recommended: string | null
}
export type ReasoningEffort = 'none' | 'minimal' | 'low' | 'medium' | 'high' | 'xhigh' | 'max'
/**
 * Why an effort is left out: the model does not reason, does not take it, is on Chat Completions with tools, or cannot be
 * used here (not allowed or not configured).
 */
export interface SkippedEffort {
  effort: ReasoningEffort
  reason: 'no_reasoning' | 'not_accepted' | 'chat_tools' | 'unavailable'
}
export interface EffortComparisonRow {
  effort: ReasoningEffort
  passRate: number | null
  meanScore: number | null
  /** The median latency of a turn, and its 90th percentile. */
  latencyMs: number | null
  latencyP90Ms: number | null
  outputTokens: number
  /** The share of the eval budget this effort used (never an amount). */
  budgetPct: number
  cases: number
  errors: number
  /** Its pass rate is within the tolerance of the best effort's. */
  passes: boolean
  recommended: boolean
  /** The effort the agent asks for now. */
  current: boolean
}
export interface EffortComparison {
  id: string
  status: 'running' | 'done' | 'limit' | 'failed' | 'interrupted'
  version: string
  model: string | null
  current: ReasoningEffort | null
  tolerance: number
  cases: number | null
  startedAt: string
  endedAt: string | null
  skipped: SkippedEffort[]
  efforts: EffortComparisonRow[]
  /** The lightest effort that passes. */
  recommended: ReasoningEffort | null
}
export interface EffortRecommendations {
  latest: EffortComparison | null
  model: string
  /** The effort the agent asks for (null: the model's default). */
  current: ReasoningEffort | null
  /** The efforts the agent's model takes now, and the others with the reason. */
  efforts: ReasoningEffort[]
  skipped: SkippedEffort[]
  history: Array<{ id: string; status: string; startedAt: string }>
}
export interface ModelRecommendations {
  latest: ModelComparison | null
  current: string | null
  candidates: string[]
  history: Array<{ id: string; status: string; startedAt: string }>
}

// ── knowledge bases ─────────────────────────────────────────────────────────────────────────────────────────────

export type KnowledgeBaseBody = Schemas['KnowledgeBaseBody']
export type KnowledgeChunking = Schemas['ChunkSettings']
export type KnowledgeRetrieval = Schemas['RetrievalSettings']
export type KnowledgeSource = Schemas['SourceDef']
export type DocumentStatus = 'queued' | 'ingesting' | 'ready' | 'failed'

/** A knowledge base with its document counts. */
export interface KnowledgeBase {
  /** Its stable id: it never changes, a rename included (routes take it in place of the name). */
  id?: string
  name: string
  title: string
  description: string
  embeddingModel: string
  dimensions: number
  language: string
  chunking: KnowledgeChunking
  retrieval: KnowledgeRetrieval
  access: string[]
  linkTemplate: string | null
  sources: KnowledgeSource[]
  retentionDays: number | null
  documents: number
  ready: number
  failed: number
  /** Queued or being ingested. */
  pending: number
  chunks: number
  updatedAt: string | null
}
export interface KnowledgeList {
  items: KnowledgeBase[]
  /** Embedding models this application may use (allow-list and data residency). */
  embeddingModels: string[]
  defaultModel: string
  languages: string[]
  /** Domains documents may be fetched from (empty: fetching by address is off). */
  fetchAllowed: string[]
  /** Google Drive and SharePoint connectors of the application, usable as sources. */
  connectors: string[]
  maxFileMb: number
}
export interface KnowledgeDocument {
  id: string
  source: string
  sourceKind: 'upload' | 'url' | 'connector'
  title: string
  mime: string
  size: number
  status: DocumentStatus
  reason: string | null
  version: number
  metadata: Record<string, unknown>
  access: string[]
  chunks: number
  pages: number | null
  tokens: number
  updatedAt: string | null
  ingestedAt: string | null
  /** A signed, short-lived link to the kept file (null for connector files). */
  url: string | null
}
export interface KnowledgeBaseDetail extends KnowledgeBase { items: KnowledgeDocument[] }
export interface KnowledgePassage {
  position: number
  kind: 'text' | 'table'
  text: string
  page: number | null
  pageEnd: number | null
  section: string
  charStart: number
  charEnd: number
  tokens: number
}
export interface KnowledgeDocumentDetail extends KnowledgeDocument { passages: KnowledgePassage[] }
export type UploadOutcome = 'created' | 'updated' | 'unchanged'
export interface KnowledgeUpload { document: KnowledgeDocument; outcome: UploadOutcome }
export interface KnowledgeSearchQuery {
  query: string
  /** Search as a caller with these groups; null or omitted: no access filter. */
  groups?: string[] | null
  filters?: Record<string, unknown> | null
  topK?: number | null
}
/** A ranked passage of a test search, with its scores and its citation. */
export interface KnowledgeHit {
  index: number
  /** Fused relevance, 0 to 1. */
  score: number
  /** Cosine similarity with the question (null when only the word search found it). */
  similarity: number | null
  vectorRank: number | null
  textRank: number | null
  kind: 'text' | 'table'
  text: string
  document: { id: string; title: string; source: string }
  location: CitationLocation
  citation: Citation
}
export interface KnowledgeSearchResult { items: KnowledgeHit[]; retrieval: KnowledgeRetrieval }
export interface KnowledgeSyncResult { queued: number; unchanged: number; removed: number; failed: number }

// ── workflows ───────────────────────────────────────────────────────────────────────────────────────────────────

export type WorkflowRunStatus = 'running' | 'waiting' | 'done' | 'failed' | 'rejected' | 'cancelled'
export type WorkflowStepKind = 'agent' | 'tool' | 'approval' | 'condition' | 'wait' | 'notify' | 'parallel'
export type WorkflowStepStatus = 'pending' | 'running' | 'waiting' | 'done' | 'failed' | 'skipped' | 'cancelled'
export type WorkflowApprovalStatus = 'pending' | 'approved' | 'rejected' | 'cancelled'

/** A workflow definition as data (see docs/workflows.md): steps, triggers, input schema, output template. */
export interface WorkflowDefinition {
  name?: string
  title?: string
  description?: string
  steps: Array<Record<string, unknown>>
  triggers?: Array<Record<string, unknown>>
  input_schema?: Record<string, unknown>
  /** Off: no trigger and no call of the application starts it (default on). */
  enabled?: boolean
  /** Its options, read by the steps as `vars.<name>`, and the JSON Schema that describes them. */
  vars?: Record<string, unknown>
  vars_schema?: Record<string, unknown>
  output?: unknown
  timezone?: string
  retention_days?: number
  tags?: string[]
  [key: string]: unknown
}

export interface WorkflowTriggerInfo {
  kind: 'schedule' | 'webhook' | 'event' | 'mail'
  cron?: string | null
  /** The next occurrence of a schedule (ISO time). */
  nextAt?: string | null
  event?: string | null
  agent?: string | null
  status?: 'done' | 'failed' | 'any'
  secretEnv?: string | null
  /** `mail`: the mailbox server and the folder watched. */
  server?: string | null
  folder?: string | null
  /** `mail`: how the watched folder is; null until it is looked at for the first time. */
  mailbox?: MailboxWatch | null
}

/** A mailbox folder a workflow watches: no text of a message, only how the reading goes. */
export interface MailboxWatch {
  /** `held`: more messages arrived than the trigger's hourly limit; they wait in the mailbox. */
  status: 'new' | 'ok' | 'held' | 'error'
  /** Why it is not read: `grant`, `config`, `login`, `folder`, `network` or `other`. */
  errorCode: string | null
  error: string | null
  failingSince: string | null
  checkedAt: string | null
  lastMessageAt: string | null
  /** The next attempt. */
  nextAt: string | null
  /** Messages that started a run. */
  started: number
  /** Messages that started nothing, by reason (`own`, `auto_submitted`, `list`, `bounce`...). */
  skipped: Record<string, number>
  /** `restarted`: the mailbox renumbered its messages, so watching began again from that moment. */
  notice: string | null
  noticeAt: string | null
  since: string | null
}

/** A step as the console draws it (a vertical flow). */
export interface WorkflowOutlineStep {
  id: string
  kind: WorkflowStepKind | '?'
  title: string
  agent?: string
  tool?: string
  if?: string
  then?: string
  else?: string
  next?: string
  approval?: string
  /** An approval that lets the approver correct an earlier agent step's proposal. */
  edit?: { from: string; fields: string[] | null }
  question?: string
  seconds?: number
  until?: string
  url?: string
  branches?: Array<{ name: string; steps: WorkflowOutlineStep[] }>
}

export interface WorkflowSummary {
  /** The workflow's stable id, the same on every version. */
  id?: string
  name: string
  title: string
  description: string
  version: string
  /** Off: nothing starts it but a person, from the console. */
  enabled?: boolean
  steps: number
  kinds: WorkflowStepKind[]
  triggers: WorkflowTriggerInfo[]
  nextRunAt: string | null
  lastRunAt: string | null
  /** Runs of the last 30 days per status. */
  runs: Partial<Record<WorkflowRunStatus, number>>
  timezone: string
  retentionDays: number
  createdAt: string | null
  createdBy: string | null
}
export interface WorkflowList { items: WorkflowSummary[]; pendingApprovals: number; notifyAllowed: boolean }
export interface WorkflowDetail extends WorkflowSummary {
  definition: WorkflowDefinition
  outline: WorkflowOutlineStep[]
  versions: Array<{ version: string; active: boolean; createdAt: string | null; createdBy: string | null }>
  /** Where an outside system posts its signed calls, when the workflow has a webhook trigger. */
  hookPath: string | null
}

/** An example a workflow can start from (`src/evokai/workflows/examples`): texts per language. */
export interface WorkflowExample {
  id: string
  title: Record<'en' | 'it', string>
  description: Record<'en' | 'it', string>
  agents: Array<{ title: Record<'en' | 'it', string> }>
  /** How its runs start. */
  triggers: WorkflowTriggerInfo['kind'][]
  /** The connectors it works with, and the application's servers that fit each. */
  needs: Array<{
    id: string
    title: Record<'en' | 'it', string>
    connectors: string[]
    tools: string[]
    servers: Array<{ name: string; /** Tools its steps call that this server does not offer. */ missing: string[] }>
  }>
}
/** `model`: what its agents would use; null when one must be chosen. */
export interface WorkflowExamples { items: WorkflowExample[]; model: string | null }
export interface FromExample { language?: 'en' | 'it'; servers?: Record<string, string>; model?: string }
export interface WorkflowProblem {
  path: string
  message: string
  line: number | null
  /** On an option (`vars...`): `required`, `form`, `few`, `min`, `max` or `twice`; else empty. */
  code?: string
  value?: string
}
export interface WorkflowValidation {
  ok: boolean
  problems: WorkflowProblem[]
  definition: WorkflowDefinition | null
  version: string | null
  outline: WorkflowOutlineStep[]
}

/** A run: usage is a share of the application's monthly cap (`capPct`), never an amount. */
export interface WorkflowRun {
  id: string
  workflow: string
  version: string
  status: WorkflowRunStatus
  reason: string | null
  error: string | null
  trigger: 'manual' | 'api' | 'schedule' | 'webhook' | 'event' | 'mail'
  startedAt: string | null
  finishedAt: string | null
  durationMs: number
  capPct: number
  /** Inputs and outputs are kept with personal data masked. */
  masked: boolean
  /** With the application's key. */
  subject?: string
  /** In the console: a keyed hash of the subject. */
  subjectKey?: string
  /** Only when starting: false when the idempotency key was seen before. */
  created?: boolean
}
export interface WorkflowStepState {
  id: string
  kind: WorkflowStepKind
  /** `<parallel id>/<branch index>` for a step of a branch. */
  branch: string | null
  status: WorkflowStepStatus
  attempt: number
  dueAt: string | null
  startedAt: string | null
  finishedAt: string | null
  error: string | null
  input: unknown
  output: unknown
  /** The agent run's id (its trace), the model, the tool, the decision, the next step. */
  meta: Record<string, unknown>
  capPct: number
}
/** A tool call somebody approves. */
export interface ApprovalCall {
  /** The tool step of the run; empty for a `tool` approval. */
  step: string
  tool: string
  /** In order; two may have the same name. */
  arguments: ConfirmField[]
  /** False when something was not known yet: such an approval does not stand for a manager's. */
  complete: boolean
}
export interface WorkflowApproval {
  id: string
  /** `tool`: a call that a rule sent to a manager, from a conversation (no run: `runId` and `step` are empty). */
  kind?: 'workflow' | 'tool'
  /** Of a `tool` approval: the agent, the tool, where the call stands, its conversation and why it was sent. */
  agent?: string
  tool?: string | null
  state?: CallApprovalStatus
  conversationId?: string | null
  /** Once approved: until when the person can run it. */
  runUntil?: string | null
  why?: string | null
  runId: string
  workflow: string
  step: string
  status: WorkflowApprovalStatus
  question: string
  /** What will happen, one line each. */
  summary: string[]
  /** Of a `workflow` approval: what its step adds. Empty for a `tool` one, whose arguments are in `calls`. */
  details: Record<string, unknown>
  /** The tool calls it is about, each with every argument, whatever `summary` says of them. */
  calls: ApprovalCall[]
  approvers: { roles?: string[]; groups?: string[] }
  onTimeout: 'approve' | 'reject'
  expiresAt: string | null
  createdAt: string | null
  decidedBy: string | null
  decidedVia: 'console' | 'api' | 'slack' | 'teams' | 'timeout' | null
  comment: string | null
  decidedAt: string | null
  /** What the approver may correct (an approval step with `edit` whose agent step ran), else null. */
  edit: WorkflowApprovalEdit | null
  /** Once decided, with `edit`: the output as approved (the proposal when nothing was changed). */
  values?: unknown
  /** Once decided, with `edit`: the top-level fields the approver changed (`text` for a text answer). */
  changes?: WorkflowChange[]
  subject?: string
  subjectKey?: string
}
/** The proposal of an earlier agent step, its JSON schema and the fields the approver may change. */
export interface WorkflowApprovalEdit {
  /** The agent's output schema; `{ type: 'string' }` for an agent that answers text. */
  schema: Record<string, unknown>
  /** The top-level fields the approver may change; null: all of them. */
  fields: string[] | null
  proposal: unknown
}
export interface WorkflowChange { field: string; before: unknown; after: unknown }
/** What approving with a correction would do, before it is decided. */
export interface WorkflowApprovalPreview {
  question: string
  summary: string[]
  details: Record<string, unknown>
  calls: ApprovalCall[]
  changes: WorkflowChange[]
}
export interface WorkflowRunDetail extends WorkflowRun {
  input: unknown
  output: unknown
  context: unknown
  steps: WorkflowStepState[]
  approvals: WorkflowApproval[]
  outline: WorkflowOutlineStep[]
  traceId: string
}
export interface WorkflowStart {
  input?: Record<string, unknown>
  /** Whose data the run handles (erased with them). */
  subject?: string
  /**
   * The e-mail address of the person it is started for, kept only as a keyed hash: they never approve a call of theirs
   * that a rule sends to a manager, and without it a manager who decides in the console cannot be told from them.
   */
  email?: string
  tags?: string[]
  /** The same key starts at most one run. */
  idempotencyKey?: string
}
export interface WorkflowRunQuery {
  workflow?: string
  status?: WorkflowRunStatus | 'active'
  subject?: string
  before?: string
  limit?: number
}
export interface WorkflowApprovalQuery {
  status?: WorkflowApprovalStatus | 'all'
  workflow?: string
  /** Server key: only the approvals a user in one of these groups may decide. */
  groups?: string[]
  subject?: string
}
export interface WorkflowDecision {
  decision: 'approve' | 'reject'
  comment?: string
  /** With an approval that has `edit`: the changed fields only, or the whole new text of a text answer. Approve only. */
  values?: Record<string, unknown> | string
}
/** A decision taken in the application's own interface, for one of its users (it vouches for their groups). */
export interface WorkflowServerDecision extends WorkflowDecision {
  /**
   * `subject` (your own id of whoever decides) is needed for a tool call (`kind: 'tool'`), with their `email` when you
   * have it: nobody approves their own request, so the service compares them with the person who asked.
   */
  by: { name: string; groups?: string[]; subject?: string; email?: string }
}

// ── connections (browser) ──────────────────────────────────────────────────────────────────────────────────────

/** A person's connection to a provider, as `GET /v1/session/connections` lists it. */
export type Connection = Omit<Schemas['Connection'], 'provider' | 'status'> & {
  provider: ConnectionProvider
  status: 'connected' | 'expired' | 'not_connected'
}

/** Where to send the person to connect a provider (`POST /v1/session/connections/{provider}/start`). */
export type ConnectionStarted = Schemas['ConnectionStarted']
/** The connection a confirmation code completed. */
export type ConnectionDone = Omit<Schemas['ConnectionDone'], 'provider'> & { provider: ConnectionProvider }
/** The code the provider's return page hands back, to confirm with `completeConnection`. */
export interface ConnectionCode {
  provider: ConnectionProvider
  code: string
}

// ── connections and channels (console) ─────────────────────────────────────────────────────────────────────────

/** A provider as the application configured it, for the console (counts only, never tokens or secrets). */
export interface ProviderSetupView {
  provider: ConnectionProvider
  title: string
  /**
   * `connector`: a delegated connector (Microsoft 365, Google Workspace) configures it, its secret in an environment
   * variable; `application`: the application's OAuth app (GitHub, Linear, Notion, Slack), set with
   * `admin.connections.setApp`, its secret encrypted and write-only.
   */
  configuredBy: 'connector' | 'application'
  /** The harness integration (capability id) that acts as the person with this connection, if any. */
  integration: string | null
  configured: boolean
  /** The MCP server (delegated connector) that configures it. */
  server: string | null
  valid: boolean
  error: string | null
  /** The environment variable holding the client secret, and whether it has a value. */
  secretEnv: string | null
  secretSet: boolean
  clientId: string | null
  tenant: string | null
  writes: boolean
  granted: boolean
  families: Array<{ family: string; granted: boolean }>
  scopes: string[]
  /** People connected, and connections that expired. */
  connected: number
  expired: number
}

/** The application's OAuth app at GitHub, Linear, Notion or Slack (`PUT /v1/admin/connections/{provider}/app`). */
export interface OAuthAppInput {
  clientId: string
  /** Required the first time; omitted keeps the stored secret (it is never returned). */
  clientSecret?: string
  /** Ask the provider's write scopes too. */
  writes?: boolean
}

export interface ConnectionsAdminView {
  providers: ProviderSetupView[]
  /** What to register at the providers: `{EVOKAI_PUBLIC_URL}/v1/oauth/callback`. */
  redirectUri: string | null
  publicUrlSet: boolean
}

export type ChannelKind = 'email' | 'teams' | 'slack'

/** A channel for the console: its configuration, the endpoints to copy, its environment and status. */
export interface ChannelView {
  /** Its stable id: it never changes, a rename included (routes take it in place of the name). */
  id?: string
  kind: ChannelKind
  name: string
  /** What it is for, plain text (`''` when none). */
  description?: string
  agent: string
  enabled: boolean
  config: Record<string, unknown>
  valid: boolean
  error: string | null
  status: string | null
  lastError: string | null
  lastEventAt: string | null
  endpoints: Record<string, string>
  env: Array<{ name: string; set: boolean }>
  conversations: number
  granted: boolean
  agentFound: boolean
  agentAllows: boolean
}

export interface ChannelsView {
  channels: ChannelView[]
  baseUrl: string
  publicUrlSet: boolean
}

/** One check of a channel test (nothing is sent to anyone). */
export interface ChannelCheck {
  check: string
  ok: boolean
  detail: string
}

/** Where the value that applies comes from, the most general first. */
export type SettingSource = 'default' | 'deployment' | 'system' | 'application' | 'agent'
/** `fixed`: lower levels cannot change it; `lower`: they can only lower it or switch it off. */
export type SettingLock = 'fixed' | 'lower' | 'none'

/** One setting that inherits, as a level (the system or an application) sees it. */
export interface SettingItem {
  /** An agent setting's id is its path in `AgentDef`; a permission's default is `grants.<kind>:<name>`. */
  id: string
  group: string
  scope: 'agent' | 'application'
  kind: 'bool' | 'int' | 'number' | 'enum' | 'text' | 'list' | 'map'
  options?: string[]
  min?: number
  max?: number
  unit?: string
  /** A map's JSON Schema (of `config` for a capability). */
  schema?: Record<string, unknown>
  merge: 'replace' | 'merge'
  lock: SettingLock
  /** Evokai's value, or the deployment's (`EVOKAI_*`). */
  default: unknown
  /** What the system sets; null: nothing. */
  system: unknown
  /** What the application sets; null: nothing. */
  application: unknown
  /** What would apply here without this level's own value. */
  inherited: unknown
  effective: unknown
  source: Exclude<SettingSource, 'agent'>
  /** The level that locks it for the ones below: above this one, or this one. */
  lockedBy: 'system' | 'application' | null
  /** What else this level sets that decides the same thing and does not count, because of a lock. */
  held?: string[]
}

/** A setting of an agent. */
export interface SettingValue {
  /** The agent's own value; null when it inherits and says nothing. */
  own: unknown
  inherits: boolean
  inherited: unknown
  effective: unknown
  source: SettingSource
  lockedBy: 'system' | 'application' | null
  /** Its own value does not count, or not in full, because of a lock. */
  ignored: boolean
  /** Its other fields that decide the same thing and do not count (`models`, `model_settings.max_tokens`...). */
  held?: string[]
}

/** `GET /v1/admin/settings` and, with no agents, `GET /v1/console/system-settings`. */
export interface SettingsView {
  /** The version of the policy these are a part of. */
  version: number
  /** The settings this level locks. */
  locked: string[]
  items: SettingItem[]
  agents: { name: string; inherit: string[]; items: Record<string, SettingValue> }[]
}

/** A change of what a level sets: null goes back to inheriting, `locked` is the whole list. */
export interface SettingsChange {
  values?: Record<string, unknown>
  locked?: string[]
  note?: string
}

/** One row of a preview: what a change would do before it is saved. */
export interface SettingsPreviewRow {
  scope: 'application' | 'agent'
  /** The application's slug. */
  application: string
  name: string
  /** A setting's id, `security.<control or setting>` or `data_protection.<path>`. */
  id: string
  before: unknown
  after: unknown
}
