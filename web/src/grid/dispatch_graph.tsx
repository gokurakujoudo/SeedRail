import React from 'react'
import { showExecution, showTime } from '../desk_client'
import { openInstance } from '../document_navigation'
import { getVertexId } from './dag_layout'
import { DispatchConditions } from './dispatch_conditions'
import { InteractiveDag, type DiagramItem } from './interactive_dag'
import { getObservationKey, pageSize, type DecisionPage, type TraceVisit, type TraceTarget } from './dispatch_records'

type TraceGraphProps = {
  visit: TraceVisit
  data: DecisionPage
  goTo: (target: TraceTarget) => void
  goBack?: () => void
  setPage: (offset: number, position?: number) => void
  onClose: () => void
}

// A shared input can still be running for one consumer and have finished for another.
// Preserve a single vertex and attribute each observation to its own downstream attempt.
function collectObservations(data: DecisionPage) {
  const notes = new Map<string, string[]>()
  for (const node of data.items) {
    if (!node.masked) notes.set(getVertexId(getObservationKey(node)), [])
  }
  for (const node of data.items) {
    if (node.masked) continue
    for (const parent of node.parents) {
      const rows = notes.get(getVertexId(getObservationKey(parent)))
      if (!rows || parent.observed_state === undefined) continue
      const state = [parent.observed_state, parent.switching && '换版中'].filter(Boolean).join(' · ') || '未登记'
      rows.push([node.key.task_instance_id, node.key.as_of_date, 'ID ' + node.execution_id, state].join(' · '))
    }
  }
  return notes
}

export function DispatchGraph({ visit, data, goTo, goBack, setPage, onClose }: TraceGraphProps) {
  const { id, mode, position, offset } = visit
  const historical = mode === 'dispatch'
  const row = position == null ? undefined : data.conditions[position - offset]
  const peer = row && 'key' in row ? getVertexId(getObservationKey(row)) : undefined
  const anchor = getObservationKey(data)
  const notes = collectObservations(data)
  const nodes: DiagramItem[] = data.items.map((node) => {
    const { key, execution_id: run, masked, dispatched_at, execution_number, version } = node
    const current = run === id
    const select = !masked && run && !current ? () => goTo({ id: run, mode }) : undefined
    const relations = new Map<string, () => void>()
    const restricted = current
      ? (data.conditions_restricted ?? data.restricted)
      : (node.conditions_restricted ?? (data.conditions_restricted == null && data.restricted))
    for (const parent of node.parents) {
      const index = parent.offset
      if (restricted || !run || (current && index == null)) continue
      const input = getVertexId(getObservationKey(parent))
      relations.set(input, () => {
        if (current) setPage(Math.floor(index! / pageSize) * pageSize, index!)
        else goTo({ id: run, mode, input })
      })
    }
    const observations = notes.get(getVertexId(getObservationKey(node)))
    const state =
      node.varied && node.state == null
        ? '多次观察不同'
        : !masked && node.switching
          ? '换版中'
          : (node.state ?? '未登记')
    const variation = node.varied && node.state != null ? '多次观察不同' : ''
    const identity =
      !masked && version != null ? 'v' + version + (run ? ' ' + showExecution(execution_number ?? undefined) : '') : ''
    const label = [key.task_instance_id, key.as_of_date, identity, state, variation].filter(Boolean).join(' ')
    const when = !masked && historical && dispatched_at ? '首派 ' + showTime(dispatched_at) : ''
    return {
      key: getObservationKey(node),
      parents: node.parents.map(getObservationKey),
      used: node.parents.filter((p) => historical && !(current && data.bypassed) && p.used).map(getObservationKey),
      relations,
      highlighted: current ? peer : undefined,
      current,
      focusable: current,
      onSelect: select,
      onExpand: node.expandable && key.as_of_date !== data.key.as_of_date ? select : undefined,
      onOpen: !masked && run ? () => openInstance(key, data.source, undefined, run) : undefined,
      subtitle: [key.as_of_date, identity, !masked && node.group].filter(Boolean).join(' · '),
      state,
      label,
      title: [[label, when].filter(Boolean).join(' · '), ...(observations ?? [])].join('\n'),
      caption: [when, variation].filter(Boolean).join(' · '),
    }
  })
  return (
    <InteractiveDag
      label="任务依赖画布"
      anchor={anchor}
      nodes={nodes}
      bookmark={visit.bookmark}
      locate={peer && nodes.some((n) => getVertexId(n.key) === peer) ? peer : undefined}
      truncated={data.truncated}
      toolbar={() => (
        <>
          {goBack && <button onClick={goBack}>返回上一步</button>}
          <div className="decisionModes">
            <button
              aria-pressed={!historical}
              disabled={!historical || !data.latest_id}
              onClick={() => goTo({ id: data.latest_id!, mode: 'current' })}
            >
              当前判定
            </button>
            <button aria-pressed={historical} disabled={historical} onClick={() => goTo({ id, mode: 'dispatch' })}>
              首次派发时
            </button>
          </div>
        </>
      )}
      legend={
        <>
          {historical && (
            <span>
              <i className="linkSample" />
              派发依据
            </span>
          )}
          <span>
            <i className="linkSample unused" />
            {data.restricted ? '依据受限' : '候选依赖'}
          </span>
          {historical && <span>上游显示各次放行所见状态 · 中心和下游显示该次执行结果</span>}
        </>
      }
      inspector={<DispatchConditions data={data} visit={visit} setPage={setPage} goTo={goTo} />}
      onClose={onClose}
    />
  )
}
