import React from 'react'
import { getId, type GridCell } from './grid_order'
import type { GridForecast } from './grid_forecast'
import { InteractiveDag, type DiagramItem } from './interactive_dag'
import { showGridState } from './grid_status'

export type PlanCells = ReadonlyMap<string, { t: GridCell | GridForecast }>

function collectPlan(selected: GridForecast, cells: PlanCells) {
  const parentsById = new Map<string, string[]>()
  const childrenById = new Map<string, string[]>()
  for (const key of cells.keys()) {
    parentsById.set(key, [])
    childrenById.set(key, [])
  }
  const nodes = new Map<string, DiagramItem>()
  for (const [id, { t }] of cells) {
    const planned = 'seeder' in t
    const masked = !planned && t.masked
    const parents = planned ? (t.parents ?? []) : t.candidate_parents
    for (const parent of parents) {
      const peer = getId(parent)
      if (!cells.has(peer)) continue
      childrenById.get(peer)!.push(id)
      parentsById.get(id)!.push(peer)
    }
    nodes.set(id, {
      key: t.key,
      parents,
      used: [],
      state: planned ? '待 Seed' : showGridState(t.state),
      subtitle: masked ? t.key.as_of_date : [t.key.as_of_date, t.group].join(' · '),
      focusable: !masked,
    })
  }
  // A projected Seed creates tasks, but only declared inputs belong in a DAG.
  const visible = new Set<string>()
  for (const direction of [parentsById, childrenById]) {
    const pending = new Set([getId(selected.key)])
    for (const id of pending) {
      visible.add(id)
      const item = nodes.get(id)!
      if (!item.focusable || item.key.as_of_date !== selected.key.as_of_date) continue
      for (const peer of direction.get(id)!) pending.add(peer)
    }
  }
  return [...visible].map((id) => nodes.get(id)!)
}

type PlanProps = { selected: GridForecast; cells: PlanCells; truncated?: boolean; onClose: () => void }
export function PlanDag({ selected, cells, truncated, onClose }: PlanProps) {
  return (
    <InteractiveDag
      nodes={collectPlan(selected, cells)}
      anchor={selected.key}
      label="任务依赖画布"
      onClose={onClose}
      toolbar={() => <strong>计划推算</strong>}
      truncated={truncated}
      legend={
        <span>
          <i className="linkSample unused" />
          当前范围内的候选依赖
        </span>
      }
    />
  )
}
