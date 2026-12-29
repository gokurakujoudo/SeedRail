import type { ExecutionFact, InputFact, TaskKey, TaskRecord } from '../desk_client'
type DependencyCount = number | null | { n: number; children: DependencyCount[] }
export type CascadeItem = {
  id: number
  key: TaskKey
  version: number
  state: string
  execution_number: number
  reason: string
  action: 'new' | 'reuse' | 'interrupt' | 'blocked' | 'context'
  required: boolean
  parents: number[]
  actual: number[]
  current_actual?: number[]
  inputs?: (InputFact & { parent_id: number; correction_count: number })[]
  conditions?: DependencyCount
  priority?: number
  deadline: string | null
  bypassed?: boolean
  worker?: string
  dispatch_seq?: number
}
export type CascadePlan = {
  source: string
  token: string
  roots: number[]
  items: CascadeItem[]
  missing: string[]
}
export type Choice = { id: number; paused: boolean; extend: boolean }
export function recoveryReason(reason: string) {
  if (reason === 'Another batch owns this task.') return '另一批操作正在处理这项任务，请稍后重新预览。'
  if (reason === 'A stop is already pending.') return '正在等待停止确认，请稍后重新预览。'
  if (reason === 'Reconcile or cancel the existing dispatch first.') return '请先核对或取消原派发，再重新预览。'
  return reason
}
export const labels = {
  new: '新建执行',
  reuse: '沿用',
  interrupt: '中断后重开',
  blocked: '暂不可操作',
  context: '上游参考',
}
export function initialChoice(row: CascadeItem, single = false): Choice {
  return {
    id: row.id,
    paused: row.action === 'reuse' ? row.state === 'Paused' : !row.required,
    extend: !single && !!row.deadline && !(row.action === 'reuse' && row.bypassed),
  }
}
export function canSelect(row: CascadeItem) {
  return row.action === 'new' || row.action === 'interrupt' || row.action === 'reuse'
}
export function findRequired(plan: CascadePlan, selected: Set<number>) {
  // Current definitions arrive in topological order. Historical evidence may contain cycles.
  const required = new Set(plan.roots.filter((id) => selected.has(id)))
  function needsOrigin(expr: DependencyCount): boolean {
    if (expr === null) return false
    if (typeof expr === 'number') return required.has(expr)
    return expr.children.filter((child) => !needsOrigin(child)).length < expr.n
  }
  for (const row of plan.items) {
    if (selected.has(row.id) && row.conditions !== undefined && needsOrigin(row.conditions)) required.add(row.id)
  }
  return required
}
function buildChildren(plan: CascadePlan) {
  const children = new Map<number, number[]>()
  for (const item of plan.items)
    for (const parent of item.parents) {
      if (!children.has(parent)) children.set(parent, [])
      children.get(parent)!.push(item.id)
    }
  return children
}
export function reviseSelection(plan: CascadePlan, selected: Set<number>, id: number) {
  const next = new Set(selected)
  if (!next.delete(id)) return next.add(id)
  // A shared descendant remains selected when another selected route still reaches it.
  const children = buildChildren(plan)
  const kept = new Set(plan.roots.filter((root) => next.has(root)))
  for (const parent of kept) for (const child of children.get(parent) ?? []) if (next.has(child)) kept.add(child)
  return new Set([...next].filter((n) => kept.has(n)))
}
export function calculateScope(plan: CascadePlan, selected: Set<number>, expanded: Set<number>) {
  const children = buildChildren(plan)
  const roots = new Set(plan.roots)
  const visible = new Set([...roots, ...selected])
  const eligible = new Set(visible)
  const expandable = new Set<number>()
  for (const id of selected) {
    if (!children.has(id)) continue
    if (!roots.has(id) && !expanded.has(id)) {
      expandable.add(id)
      continue
    }
    for (const child of children.get(id)!) {
      visible.add(child)
      eligible.add(child)
    }
  }
  for (const item of plan.items) if (eligible.has(item.id)) for (const p of item.parents) visible.add(p)
  const shown = plan.items.filter((row) => visible.has(row.id))
  return { shown, eligible, expandable }
}

export type RecoveryTarget = { task: TaskKey; source: string; detail?: TaskRecord; run?: ExecutionFact }

export function targetSignature({ task, source, detail, run }: RecoveryTarget) {
  // Periodic observation timestamps change even when the target has not.
  return JSON.stringify([
    source,
    task.task_instance_id,
    task.as_of_date,
    detail?.version,
    detail?.latest_id,
    detail?.active_id,
    detail?.state,
    detail?.correction_count,
    detail?.priority,
    detail?.deadline,
    detail?.retry_at,
    detail?.can_recover,
    run?.execution_id,
    run?.manual_action,
    run?.stop_pending,
    run?.assignments,
  ])
}

export function matchesSingle(plan: CascadePlan, { task, source, detail, run }: RecoveryTarget) {
  if (
    !detail?.can_recover ||
    detail.source !== source ||
    !run ||
    !plan.token ||
    plan.source !== source ||
    plan.roots.length !== 1
  )
    return false
  if (detail.key.task_instance_id !== task.task_instance_id || detail.key.as_of_date !== task.as_of_date) return false
  const matches = plan.items.filter(
    (item) =>
      item.id === plan.roots[0] ||
      (item.key.task_instance_id === task.task_instance_id && item.key.as_of_date === task.as_of_date),
  )
  const row = matches[0]
  if (
    matches.length !== 1 ||
    row.id !== plan.roots[0] ||
    row.id !== detail.latest_id ||
    row.id !== run.execution_id ||
    row.version !== detail.version ||
    row.state !== detail.state ||
    row.key.task_instance_id !== task.task_instance_id ||
    row.key.as_of_date !== task.as_of_date ||
    row.version !== run.version ||
    row.state !== run.state ||
    row.execution_number !== run.execution_number
  )
    return false
  if (row.action === 'new') return detail.active_id == null
  if (row.action === 'interrupt') return detail.active_id === row.id && row.state === 'Running'
  if (row.action === 'reuse')
    return (
      detail.active_id === row.id &&
      row.dispatch_seq === 0 &&
      !run.dispatch_seq &&
      !run.assignments?.length &&
      row.state !== 'Running' &&
      Number.isSafeInteger(row.priority) &&
      row.priority === detail.priority
    )
  return row.action === 'blocked' || row.action === 'context'
}

export function unchangedWait(row: CascadeItem, choice: Choice, priority?: number, target?: string) {
  if (row.action !== 'reuse' || (row.state === 'Paused') !== choice.paused) return false
  if (priority !== undefined && priority !== row.priority) return false
  // A common target earlier than this execution's deadline leaves the deadline unchanged.
  return !choice.extend || (!!target && Date.parse(target) <= Date.parse(row.deadline!))
}
