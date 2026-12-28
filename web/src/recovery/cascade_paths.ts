import type { InputFact, TaskKey } from '../desk_client'
import type { GridCell } from '../grid/grid_order'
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
  deadline: string | null
  bypassed?: boolean
  worker?: string
}
export type CascadePlan = {
  source: string
  token: string
  roots: number[]
  items: CascadeItem[]
  missing: string[]
}
export type Choice = { id: number; paused: boolean; extend: boolean }
export const labels = {
  new: '新建执行',
  reuse: '沿用',
  interrupt: '中断后重开',
  blocked: '暂不可操作',
  context: '上游参考',
}
export function initialChoice(row: CascadeItem): Choice {
  return {
    id: row.id,
    paused: row.action === 'reuse' ? row.state === 'Paused' : !row.required,
    extend: !!row.deadline && !(row.action === 'reuse' && row.bypassed),
  }
}
export function canSelect(row: CascadeItem) {
  return row.action !== 'context' && row.action !== 'blocked'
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
export function asGridCells(rows: CascadeItem[]): GridCell[] {
  const keys = new Map(rows.map((r) => [r.id, r.key]))
  const resolve = (ids: number[]) => ids.filter((id) => keys.has(id)).map((id) => keys.get(id)!)
  return rows.map((row) => ({
    key: row.key,
    version: row.version,
    state: row.state,
    parents: resolve(row.parents),
    candidate_parents: resolve(row.parents),
    evidence_parents: resolve(row.actual),
    group: '',
    not_before: null,
    offset: null,
    holiday: false,
    restricted: false,
    switching: false,
    inputs: [],
    more: false,
  }))
}
