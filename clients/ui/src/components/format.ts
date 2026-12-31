/** Numbers, amounts and dates of the components, in the conversation's language (never the browser's). */

const ISO_CURRENCY = /^[A-Z]{3}$/
const DAY = /^(\d{4})-(\d\d)-(\d\d)(?:[T ](\d\d):(\d\d))?/

const pad = (n: number) => String(n).padStart(2, '0')
/** A local day as the service writes it. */
export const isoDay = (d: Date): string => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`

/** `2027-01-04` or `2027-01-04T09:30`, as the same day in every time zone. */
export function day(iso: string): Date | null {
  const m = DAY.exec(iso)
  if (!m) return null
  const d = new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3]), Number(m[4] ?? 12), Number(m[5] ?? 0))
  return Number.isNaN(d.getTime()) || d.getDate() !== Number(m[3]) ? null : d
}

export interface Format {
  lang: string
  /** A figure with its unit: an ISO currency, `%` or a word. `exact` keeps the cents of a whole amount. */
  num: (v: number, unit?: string | null, exact?: boolean) => string
  /** With its sign: «+9.1%», «-3 points». */
  signed: (v: number, unit?: string | null) => string
  /** «Monday 4 January 2027». */
  long: (iso: string) => string
  /** «4 Jan 2027»; the time after it when there is one. */
  short: (iso: string) => string
  /** «4 Jan». */
  brief: (iso: string) => string
  /** «9:30» or «9:30 AM». */
  time: (hhmm: string) => string
  /** A day in figures, in the order of the language: «04/01/2027». */
  digits: (iso: string) => string
  /** Its month, day and year in the order they are written: `dmy`, `mdy`, `ymd`. */
  order: string
  month: (d: Date) => string
  monthShort: (d: Date) => string
  /** The first day of the week: 1 Monday to 7 Sunday. */
  first: number
  weekdays: string[]
  /** A number as a person of this language types it. */
  read: (text: string) => number | null
  /** A number to edit: no thousands. */
  plain: (v: number) => string
}

function firstDay(lang: string): number {
  try {
    const l = new Intl.Locale(lang) as Intl.Locale & { getWeekInfo?: () => { firstDay: number }; weekInfo?: { firstDay: number } }
    const info = l.getWeekInfo?.() ?? l.weekInfo
    if (info) return info.firstDay
  } catch {
    // An unknown language: Monday.
  }
  return /^(en-(US|CA|AU)|pt-BR|ja|he)/.test(lang) ? 7 : 1
}

const upper = (s: string) => s.replace(/^./u, (c) => c.toUpperCase())

function make(lang: string): Format {
  const GROUP = { useGrouping: 'always' as unknown as boolean }
  const nf = (o: Intl.NumberFormatOptions) => new Intl.NumberFormat(lang, { ...GROUP, ...o })
  const df = (o: Intl.DateTimeFormatOptions) => new Intl.DateTimeFormat(lang, o)
  const num = (v: number, unit?: string | null, exact = false) => {
    if (unit && ISO_CURRENCY.test(unit)) {
      const whole = !exact && Number.isInteger(v)
      return nf({ style: 'currency', currency: unit, ...(whole ? { minimumFractionDigits: 0, maximumFractionDigits: 0 } : {}) }).format(v)
    }
    const n = nf({ maximumFractionDigits: unit === '%' ? 1 : 2 }).format(v)
    return !unit ? n : unit === '%' ? `${n}%` : `${n} ${unit}`
  }
  const as = (iso: string, o: Intl.DateTimeFormatOptions) => {
    const d = day(iso)
    return d ? df(o).format(d) : iso
  }
  const clock = (d: Date) => df({ hour: 'numeric', minute: '2-digit' }).format(d)
  const order = df({ year: 'numeric', month: '2-digit', day: '2-digit' })
    .formatToParts(new Date(2027, 0, 4))
    .map((p) => ({ day: 'd', month: 'm', year: 'y' })[p.type as string] ?? '')
    .join('')
  const decimal = nf({ minimumFractionDigits: 1 }).formatToParts(1.5).find((p) => p.type === 'decimal')?.value ?? '.'
  const first = firstDay(lang)
  return {
    lang,
    num,
    signed: (v, unit) => `${v > 0 ? '+' : v < 0 ? '\u2212' : ''}${num(Math.abs(v), unit)}`,
    long: (iso) => upper(as(iso, { weekday: 'long', day: 'numeric', month: 'long', year: 'numeric' })),
    short: (iso) => {
      const d = day(iso)
      return d ? `${df({ day: 'numeric', month: 'short', year: 'numeric' }).format(d)}${iso.length > 10 ? `, ${clock(d)}` : ''}` : iso
    },
    brief: (iso) => as(iso, { day: 'numeric', month: 'short' }),
    time: (t) => {
      const m = /^(\d\d?):(\d\d)/.exec(t)
      return m ? clock(new Date(2027, 0, 4, Number(m[1]), Number(m[2]))) : t
    },
    digits: (iso) => as(iso, { year: 'numeric', month: '2-digit', day: '2-digit' }),
    order: /^[dmy]{3}$/.test(order) ? order : 'dmy',
    month: (d) => upper(df({ month: 'long', year: 'numeric' }).format(d)),
    monthShort: (d) => df({ month: 'short' }).format(d),
    first,
    weekdays: Array.from({ length: 7 }, (_, i) => df({ weekday: 'short' }).format(new Date(2027, 0, 3 + ((first + i) % 7)))),
    read: (text) => {
      const s = text.replace(/[\s\u00a0\u202f'’]/g, '').replace('\u2212', '-')
      const group = decimal === ',' ? '.' : ','
      // Thousands only where they can be: «1.234» in Italian, but «1.5» is one and a half in every language.
      const clean = new RegExp(`^-?\\d{1,3}(\\${group}\\d{3})+(\\${decimal}\\d+)?$`).test(s) ? s.split(group).join('') : s
      const v = clean.replace(',', '.')
      return /^-?(\d+(\.\d*)?|\.\d+)$/.test(v) ? Number(v) : null
    },
    plain: (v) => nf({ useGrouping: false, maximumFractionDigits: 10 }).format(v),
  }
}

const made = new Map<string, Format>()
export function format(lang: string): Format {
  let f = made.get(lang)
  if (!f) {
    try {
      f = make(lang)
    } catch {
      f = make('en')
    }
    made.set(lang, f)
  }
  return f
}

/** A day typed in figures (`4/1/2027`, `04.01.27`, or `2027-01-04`), or null. */
export function readDay(text: string, f: Format): string | null {
  const n = text.trim().match(/\d+/g)
  if (!n || n.length !== 3 || /[a-z]/i.test(text)) return null
  const at = n[0]?.length === 4 ? 'ymd' : f.order
  const [y, m, d] = ['y', 'm', 'd'].map((k) => Number(n[at.indexOf(k)])) as [number, number, number]
  const iso = `${y < 100 ? 2000 + y : y}-${pad(m)}-${pad(d)}`
  return day(iso) ? iso : null
}

/** A time typed as `9`, `9:30`, `9.30`, `930`, `3 pm`, or null. */
export function readTime(text: string): string | null {
  const m = /^\s*(\d{1,2})(?:[:.h ]?(\d{2}))?\s*(am|pm|a\.m\.|p\.m\.)?\s*$/i.exec(text)
  if (!m) return null
  let h = Number(m[1])
  const min = Number(m[2] ?? 0)
  const half = m[3]?.[0]?.toLowerCase()
  if (half && (h < 1 || h > 12)) return null
  if (half) h = (h % 12) + (half === 'p' ? 12 : 0)
  return h < 24 && min < 60 ? `${pad(h)}:${pad(min)}` : null
}
