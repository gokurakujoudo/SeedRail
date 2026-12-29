import React from 'react'
import { showTime } from '../desk_client'
import { openInstance } from '../document_navigation'
import { getId, type GridCell } from './grid_order'
import { showGridState } from './grid_status'
import { InteractiveDag, type DiagramItem } from './interactive_dag'

type DiagramProps = { cells: GridCell[]; selected: GridCell; onClose: () => void; truncated?: boolean; source?: string }

export function TaskDag({ cells, selected, onClose, truncated, source }: DiagramProps) {
  const nodes: DiagramItem[] = cells.map((cell) => {
    const name = cell.key.task_instance_id
    const updated = cell.masked ? undefined : (cell.state_changed_at ?? undefined)
    const state = showGridState(cell.state)
    const label = [name, cell.key.as_of_date, state].join(' ')
    return {
      key: cell.key,
      parents: cell.parents,
      used: cell.evidence_parents,
      candidates: cell.candidate_parents,
      focusable: !cell.masked,
      current: getId(cell.key) === getId(selected.key),
      onOpen:
        !source || cell.masked || cell.version < 0 ? undefined : () => openInstance(cell.key, source, cell.version),
      state,
      label,
      title: updated ? label + ' · 状态更新 ' + showTime(updated) : label,
      updated,
      phase: cell.masked ? undefined : cell.phase === 'future' ? '未来' : '历史',
      subtitle: cell.masked
        ? cell.key.as_of_date
        : [cell.key.as_of_date, cell.group, cell.task_id].filter(Boolean).join(' · '),
    }
  })
  const legend = (
    <>
      <span>
        <i className="linkSample" />
        派发依据
      </span>
      <span>
        <i className="linkSample unused" />
        {cells.some((c) => c.restricted || c.masked) ? '无可见派发依据' : '未用候选'}
      </span>
    </>
  )
  return (
    <InteractiveDag
      nodes={nodes}
      anchor={selected.key}
      label="任务依赖画布"
      onClose={onClose}
      truncated={truncated}
      legend={legend}
    />
  )
}
