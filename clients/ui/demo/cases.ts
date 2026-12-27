/** Everything an agent can draw, with data that is hard to fit: long names, long figures, flat and jagged series. */
import type { Chart, Diagram } from '@evokai/evokai-client/browser'

type Point = { label: string; value: number }

const MONTHS = ['Nov 2025', 'Dec 2025', 'Jan 2026', 'Feb 2026', 'Mar 2026', 'Apr 2026', 'May 2026', 'Jun 2026', 'Jul 2026', 'Aug 2026', 'Sep 2026', 'Oct 2026', 'Nov 2026']
const LONG = ['Replacement for a damaged parcel', 'Question about an order', 'Return', 'Change of the delivery address', 'Donaudampfschifffahrtsgesellschaft']
const series = (labels: string[], values: number[]): Point[] => values.map((value, i) => ({ label: labels[i % labels.length] as string, value }))
const xy = (type: 'bar' | 'column' | 'line' | 'area', title: string, points: Point[], more: object = {}) =>
  ({ type, title, subtitle: '', unit: 'count', points, highlight: null, name: '', compare: null, ...more }) as unknown as Chart

export const CHARTS: Record<string, Chart> = {
  months: xy('line', 'Active readers', series(MONTHS, [899, 941, 990, 1042, 1095, 1138, 1184, 1229, 1281, 1329, 1387, 1440, 1440]), { subtitle: 'November 2025 to November 2026, accounts' }),
  jagged: xy('line', 'Amounts', series(MONTHS, [1284993.12, -220114.5, 903112, 12, 1502000.4, -399100, 740000, 1, 1284993, 20, 1100000, -5, 1499999.99]), { unit: 'eur' }),
  flat: xy('line', 'Always the same', series(MONTHS, Array(13).fill(0))),
  one: xy('line', 'One month', series(MONTHS, [1440])),
  long: xy('area', 'Long names', series(LONG, [12, 4031, 990, 77, 2500])),
  dense: xy('area', 'Twenty-four hours', Array.from({ length: 24 }, (_, i) => ({ label: `${String(i).padStart(2, '0')}:00`, value: Math.round(500 + 480 * Math.sin(i / 2.3)) })), {
    subtitle: 'Contacts per hour',
  }),
  versus: xy('line', 'This year and last year', series(MONTHS, [820, 840, 900, 870, 930, 990, 1010, 1060, 1010, 1090, 1130, 1180, 1200]), {
    name: '2026',
    compare: { name: '2025', points: series(MONTHS, [700, 860, 880, 890, 910, 960, 1020, 1000, 1040, 1060, 1090, 1150, 1210]) },
  }),
  columns: xy('column', 'Sales', series(MONTHS, [12450, 9800, 11320, 8020, 14990, 15200, 13870, 12020, 9100, 4300, 11980, 16040, 15120]), { unit: 'eur', highlight: 'Oct 2026' }),
  minus: xy('column', 'Differences', series(['Mon', 'Tue', 'Wed', 'Thu', 'Fri'], [120, -340, 55, -12, 410])),
  pairs: xy('column', 'Ordered and delivered', series(MONTHS.slice(0, 6), [1240, 980, 1130, 802, 1499, 1520]), {
    unit: 'eur',
    name: 'Ordered',
    compare: { name: 'Delivered', points: series(MONTHS.slice(0, 6), [1200, 1010, 1130, 790, 1510, 1490]) },
  }),
  names: xy('column', 'Requests by kind', series(LONG, [31, 58, 12, 7, 3])),
  rows: xy('bar', 'Requests by kind', series(LONG, [31, 58, 1284993, 7, 3]), { highlight: 'Return', unit: 'eur' }),
  donut: { type: 'donut', title: 'Share by shop', subtitle: 'This week', unit: 'eur', points: series(LONG, [1284993.5, 580000, 120000, 70000, 3000]) } as unknown as Chart,
  stacked: { type: 'stacked', title: 'State of the requests', subtitle: '', unit: 'count', points: series(['To confirm', 'Confirmed', 'Corrected', 'Discarded'], [4, 128, 9, 2]) } as unknown as Chart,
  kpi: {
    type: 'kpi',
    title: 'Last closed month',
    subtitle: 'October 2026',
    items: [
      { label: 'Margin', value: 28300, unit: 'eur', delta: 4.2, note: 'on September' },
      { label: 'Vouchers accepted in all the partner shops', value: 123456789.12, unit: 'eur', delta: -1.8, note: 'compared with the same month of last year' },
      { label: 'Active readers', value: 1440, unit: 'count', delta: null, note: '' },
    ],
  } as unknown as Chart,
}

export const DIAGRAMS: Record<string, Diagram> = {
  steps: {
    kind: 'steps',
    title: 'November stocktaking',
    steps: [
      { label: 'Loading the delivery notes received from the publishers', state: 'done', note: '1.284 rows' },
      { label: 'Comparison with the shelves', state: 'current', note: '3 differences to look at' },
      { label: 'Closing', state: 'todo', note: '' },
    ],
  } as unknown as Diagram,
  tree: {
    kind: 'tree',
    title: 'Requests',
    root: { label: 'Written requests received in November', note: '1.284.993' },
    children: LONG.map((label, i) => ({ label, note: `${(i + 1) * 1234}` })),
  } as unknown as Diagram,
  compare: {
    kind: 'compare',
    title: 'Two months',
    columns: ['November 2025', 'November 2026'],
    rows: LONG.map((label, i) => ({ label, left: `${i * 1234} €`, right: `${i * 98765432} €`, differs: i > 1 })),
  } as unknown as Diagram,
}

export const TABLE = `| Shop | Month | Ordered | Delivered | Difference |
|---|---|---|---|---|
| Harbour Street Books and Stationery | October 2026 | 1.284.993 € | 1.284.112 € | 881 € |
| Donaudampfschifffahrtsgesellschaft | October 2026 | 12 € | 12 € | 0 € |`
