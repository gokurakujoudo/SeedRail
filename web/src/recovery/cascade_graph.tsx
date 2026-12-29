import React from 'react'
import { InteractiveDag, type DiagramItem } from '../grid/interactive_dag'
import { openInstance } from '../document_navigation'
import { calculateScope, canSelect, labels, type CascadePlan } from './cascade_paths'

type GraphOptions = {
  plan: CascadePlan
  selected: Set<number>
  expanded: Set<number>
  toggle: (id: number) => void
  expand: (id: number) => void
  originDate: string
}

export function CascadeGraph({ plan, selected, expanded, toggle, expand, originDate }: GraphOptions) {
  const { shown, eligible, expandable } = calculateScope(plan, selected, expanded)
  const keys = new Map(shown.map((r) => [r.id, r.key]))
  const resolve = (ids: number[]) => ids.filter((id) => keys.has(id)).map((id) => keys.get(id)!)
  const nodes: DiagramItem[] = shown.map((row) => {
    const title = row.key.task_instance_id + ' · ' + row.key.as_of_date
    const role = eligible.has(row.id) ? labels[row.action] : labels.context
    return {
      key: row.key,
      parents: resolve(row.parents),
      used: resolve(row.actual),
      recent: resolve(row.current_actual ?? []),
      state: row.state,
      selected: selected.has(row.id),
      current: plan.roots.includes(row.id) && row.key.as_of_date === originDate,
      onSelect: eligible.has(row.id) && canSelect(row) ? () => toggle(row.id) : undefined,
      onExpand: expandable.has(row.id) ? () => expand(row.id) : undefined,
      onOpen: () => openInstance(row.key, plan.source, row.version),
      subtitle: row.key.as_of_date + ' · v' + row.version + ' #' + row.execution_number,
      caption: role,
      title: title + ' · ' + role + ' ' + row.reason,
    }
  })
  return (
    <InteractiveDag
      nodes={nodes}
      anchor={nodes.find((n) => n.current)?.key}
      label="选择重跑路径"
      className="cascadeGraph"
    />
  )
}
