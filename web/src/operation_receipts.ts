import type { TaskKey } from './desk_client'

export function validSeedReceipt(reply: unknown) {
  const result = reply as { status?: string; series?: unknown; batch?: unknown } | null
  return (
    !!result &&
    ['unchanged', 'waiting', 'registered', 'rejected', 'pending'].includes(result.status ?? '') &&
    typeof result.batch === 'string' &&
    !!result.batch.trim() &&
    typeof result.series === 'string' &&
    !!result.series.trim()
  )
}

export function recoveryIds(original: number, applied: number | undefined, status: string) {
  const result = applied ? '生效执行 ID ' + applied : status === 'waiting' ? '等待原执行停止' : '尚未生成新执行'
  return '原执行 ID ' + original + ' · ' + result
}

type Outbound = {
  key?: TaskKey
  action?: string
  guarded_binding?: { execution_id: number }
  start?: string
  end?: string
  items?: { id: number }[]
}
export type Expectation = {
  key?: TaskKey
  action?: string
  guarded?: number
  ids?: number[]
}
type Pending = { id: string; kind: 'operation' | 'cascade' | 'seed'; source?: string }
type Reply = {
  request_id?: string
  source?: string
  kind?: string
  status?: string
  action?: string
  key?: TaskKey
  execution_id?: number
  items?: { id: number; key: TaskKey }[]
  reason?: string
}

export function expectReceipt(path: string, body: object): Expectation {
  const { key, start, end, items, action, guarded_binding } = body as Outbound
  if (path === 'operations') return { key, action, guarded: guarded_binding?.execution_id }
  const ids = items?.map((row) => row.id) ?? []
  const single = key && key.as_of_date === start && start === end && ids.length === 1
  return { key: single ? key : undefined, ids }
}

function sameKey(actual: TaskKey | undefined, expected: TaskKey) {
  return actual?.task_instance_id === expected.task_instance_id && actual.as_of_date === expected.as_of_date
}

function matchesBatch(target: Expectation, row: Reply) {
  if (!['waiting', 'applied', 'refresh'].includes(row.status ?? '')) return false
  const ids = new Set(target.ids)
  if (!ids.size || !Array.isArray(row.items) || row.items.length !== ids.size) return false
  return row.items.every(
    (item) => item && ids.delete(item.id) && !!item.key && (!target.key || sameKey(item.key, target.key)),
  )
}

function positive(value: number | undefined) {
  return typeof value === 'number' && Number.isSafeInteger(value) && value > 0
}

// Management can return a compact decision when the Scheduler was unreachable or
// an earlier delivery was rejected before the Scheduler created a receipt.
function compact(row: Reply) {
  if (row.source !== undefined || row.key !== undefined || row.action !== undefined || row.execution_id !== undefined)
    return false
  return (
    row.status === 'pending_lookup' ||
    row.status === 'confirmation_required' ||
    (row.status === 'rejected' && typeof row.reason === 'string' && !!row.reason)
  )
}

export function matchesReceipt(pending: Pending, target: Expectation | undefined, reply: unknown, lookup = false) {
  const row = reply as Reply | null
  if (!row || !target || row.request_id !== pending.id) return false
  if ((lookup || row.kind !== undefined) && row.kind !== pending.kind) return false
  if (!lookup && pending.kind === 'operation' && compact(row)) return true
  if (!pending.source || row.source !== pending.source) return false
  if (pending.kind === 'cascade') return matchesBatch(target, row)
  if (!target.key || !sameKey(row.key, target.key) || !target.action || row.action !== target.action) return false
  if (row.status === 'rejected' || (lookup && row.status === 'pending_lookup')) return true
  if (row.status !== 'accepted' && row.status !== 'stopping' && !(lookup && row.status === 'stop_resolved'))
    return false
  // Worker stop binds one dispatch. Ordinary cancellation can apply to a retry
  // created in the same frame. A forced run also returns a different ID.
  return positive(row.execution_id) && (target.guarded === undefined || target.guarded === row.execution_id)
}
