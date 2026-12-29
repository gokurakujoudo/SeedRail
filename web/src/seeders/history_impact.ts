import type { ProposedTask } from './history_definition'
import type { DayPreview } from './seed_scope'

type Publication = { official: number; sequence: number }
type Changes = Publication & {
  days: { day: string; parameters: 'same' | 'changed' | 'unknown' }[]
  stops_added: string[]
  stops_removed: string[]
}
export type HistoryPlan = {
  source: string
  confirmation: string
  reference: string
  observed_at: string
  context: Publication & { origin_day: string | null; origin_official: number | null }
  changes: Changes | null
  items: ProposedTask[]
  days: DayPreview[]
}
export const captions = {
  add: '新增',
  replace: '自动换版',
  manual: '手选换版',
  keep: '保留',
  pending: '待决定',
  stop: '待停',
  expired: '预计过期',
  conflict: '时间冲突',
}
export type Metric = keyof typeof captions
export type Filter = { day: string; metric?: Metric }

function counters() {
  return {
    add: 0,
    replace: 0,
    manual: 0,
    keep: 0,
    pending: 0,
    stop: 0,
    expired: 0,
    conflict: 0,
    closing: 0,
    eligible: 0,
  }
}
type Counts = ReturnType<typeof counters>

export function comparable(plan: HistoryPlan) {
  const keys = new Set<string>()
  if (
    !plan.confirmation ||
    !plan.source ||
    !plan.context ||
    !Number.isFinite(Date.parse(plan.observed_at)) ||
    !Array.isArray(plan.items) ||
    !Array.isArray(plan.days)
  )
    return false
  if (
    plan.days.some(
      (day) =>
        !day?.day ||
        !Array.isArray(day.warnings) ||
        !Array.isArray(day.omitted) ||
        !Array.isArray(day.calendar_sources),
    )
  )
    return false
  const dates = new Set(plan.days.map((d) => d.day))
  return (
    dates.size === plan.days.length &&
    plan.items.every((row) => {
      if (!row || !row.key || keys.has(row.key) || !dates.has(row.day)) return false
      if (!['add', 'replace', 'choose', 'keep'].includes(row.decision)) return false
      if (!Array.isArray(row.downstream) || typeof row.requires_worker_stop !== 'boolean') return false
      if (row.requires_worker_stop && (row.execution == null || row.decision === 'add')) return false
      keys.add(row.key)
      return row.decision === 'keep' || !!row.after
    })
  )
}

export function describeCounts(count: Counts) {
  return (
    '新增 ' +
    count.add +
    ' · 自动换版 ' +
    count.replace +
    ' · 手选换版 ' +
    count.manual +
    ' · 保留 ' +
    count.keep +
    ' · 待决定 ' +
    count.pending
  )
}
export function changes(count: Counts) {
  return count.add + count.replace + count.manual
}
export function rowLabel(row: ProposedTask) {
  return row.day + ' ' + row.task
}
export function classify(row: ProposedTask, choices: ReadonlyMap<string, boolean>, now: number) {
  const action =
    row.decision !== 'choose'
      ? row.decision
      : !choices.has(row.key)
        ? 'pending'
        : choices.get(row.key)
          ? 'manual'
          : 'keep'
  const changing = action !== 'keep' && action !== 'pending'
  const conflict = changing && !!row.invalid_window
  const def = row.after
  const timed = changing && !conflict && !!def && !def.skip_when && def.initial_state !== 'Paused'
  const expired = timed && !!def.deadline && Date.parse(def.deadline) < now
  const eligible = timed && !expired && (!def.not_before || Date.parse(def.not_before) <= now)
  const stop = changing && row.requires_worker_stop
  const closing = changing && row.execution != null
  return { row, action, changing, closing, eligible, expired, stop, conflict } as const
}
export type Entry = ReturnType<typeof classify>

function countRows(rows: Entry[]) {
  const count = counters()
  for (const row of rows) {
    count[row.action]++
    if (row.stop) count.stop++
    if (row.closing) count.closing++
    if (row.eligible) count.eligible++
    if (row.expired) count.expired++
    if (row.conflict) count.conflict++
  }
  return count
}

// The service owns business dates and identities. Filtering happens only after
// both sets of totals have been calculated, even for an empty filtered list.
export function impactAt(plan: HistoryPlan, choices: ReadonlyMap<string, boolean>, now: number) {
  const groups = new Map<string, Entry[]>()
  const rows = plan.items.map((row) => classify(row, choices, now))
  const affected = new Set<string>()
  for (const item of rows) {
    const { row } = item
    if (!groups.has(row.day)) groups.set(row.day, [])
    groups.get(row.day)!.push(item)
    if (item.changing) for (const name of row.downstream) affected.add(name)
  }
  const days = [...plan.days]
    .sort((a, b) => a.day.localeCompare(b.day))
    .map((info) => ({ info, count: countRows(groups.get(info.day) ?? []) }))
  return { days, rows, now, affected, total: countRows(rows) }
}
export type Review = ReturnType<typeof impactAt>

export function matches(item: Entry, filter?: Filter) {
  if (!filter) return true
  if (filter.day !== item.row.day) return false
  const metric = filter.metric
  if (!metric) return true
  if (metric === 'expired' || metric === 'stop' || metric === 'conflict') return item[metric]
  return item.action === metric
}
