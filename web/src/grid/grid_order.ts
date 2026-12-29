import type { TaskKey, InputFact } from '../desk_client'
export type GridCell = {
  key: TaskKey
  task_id?: string
  created_by?: { key: TaskKey; version: number; execution_number?: number; execution_id?: number }
  phase?: 'history' | 'future'
  state: string
  group: string
  version: number
  attempts?: number | null
  latest_id?: number | null
  total_attempts?: number | null
  state_changed_at?: string | null
  retry_at?: string | null
  masked?: boolean
  limited?: boolean
  expandable?: ('upstream' | 'downstream')[]
  not_before: string | null
  offset: number | null
  holiday: boolean
  parents: TaskKey[]
  candidate_parents: TaskKey[]
  evidence_parents: TaskKey[]
  restricted: boolean
  switching: boolean
  inputs: {
    run: number
    execution_number?: number
    input: InputFact & { task_instance_version?: number; matched?: boolean }
  }[]
  more: boolean
}
export const getId = (k: TaskKey) => k.as_of_date + '|' + k.task_instance_id

export function showStart(cell: GridCell) {
  if (cell.masked) return ''
  if (!cell.not_before) return '不限'
  const d = new Date(cell.not_before)
  const clock = d.toTimeString().slice(0, 5)
  const n = cell.offset
  return (
    (cell.holiday || n == null
      ? d.toLocaleDateString('zh-CN', { month: 'numeric', day: 'numeric' }) + (cell.holiday ? ' 休市' : ' 未映射')
      : 'T' + (n === 0 ? '' : n! > 0 ? '+' + n : String(n))) +
    ' ' +
    clock
  )
}
function startOrder(cell: GridCell) {
  if (cell.masked) return Infinity
  if (!cell.not_before) return -Infinity
  const time = new Date(cell.not_before)
  const calendarDay =
    time.getFullYear() * 10000 +
    (time.getMonth() + 1) * 100 +
    time.getDate() -
    Number(cell.key.as_of_date.replaceAll('-', ''))
  const period = cell.holiday ? Math.sign(calendarDay) : 0
  return (
    ((cell.offset ?? 10000) * 2 + period) * 86400 + time.getHours() * 3600 + time.getMinutes() * 60 + time.getSeconds()
  )
}
export function orderRows(cells: GridCell[], reference: string) {
  const chosen = new Map<string, GridCell>()
  for (const cell of cells) {
    const id = cell.key.task_instance_id
    const old = chosen.get(id)
    if (
      !old ||
      cell.key.as_of_date === reference ||
      (old.key.as_of_date !== reference && cell.key.as_of_date > old.key.as_of_date)
    )
      chosen.set(id, cell)
  }
  const waiting = new Map<string, Set<string>>()
  const children = new Map<string, string[]>()
  for (const [id, t] of chosen) {
    const parents = new Set(
      t.candidate_parents
        .filter((k) => k.as_of_date === t.key.as_of_date && chosen.has(k.task_instance_id))
        .map((k) => k.task_instance_id),
    )
    waiting.set(id, parents)
    for (const p of parents) children.set(p, [...(children.get(p) ?? []), id])
  }
  const rank = new Map([...chosen].map(([id, cell]) => [id, startOrder(cell)]))
  const compare = (a: string, b: string) => rank.get(a)! - rank.get(b)! || a.localeCompare(b)
  const ready = [...chosen.keys()].filter((id) => !waiting.get(id)!.size).sort(compare)
  const rows: GridCell[] = []
  while (ready.length) {
    const id = ready.shift()!
    rows.push(chosen.get(id)!)
    waiting.delete(id)
    for (const child of children.get(id) ?? []) {
      const parents = waiting.get(child)!
      parents.delete(id)
      if (!parents.size) {
        ready.push(child)
        ready.sort(compare)
      }
    }
  }
  return [...rows, ...[...waiting.keys()].sort(compare).map((id) => chosen.get(id)!)]
}
export function getQuery(route: Record<string, string>) {
  const query = new URLSearchParams({
    [route.grid]: route.target,
    limit: route.limit || '600',
  })
  if (route.grid === 'anchor' && route.expand) query.set('expand', route.expand)
  if (route.grid === 'group' && route.before && route.beforeId) {
    query.set('before', route.before)
    query.set('before_id', route.beforeId)
  }
  if (route.start) query.set('start', route.start)
  if (route.end) query.set('end', route.end)
  if (!route.start && !route.end && route.center && route.centerId) {
    query.set('center', route.center)
    query.set('center_id', route.centerId)
  }
  return query
}
