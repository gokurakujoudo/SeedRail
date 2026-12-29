import React, { useState } from 'react'
import { GitFork } from 'lucide-react'
import { useSnapshot, ViewPage } from '../desk_client'
import { getQuery, getId, GridCell } from './grid_order'
import { TaskDag } from './task_dag'
import { DispatchReview } from './dispatch_review'
import type { TraceTarget } from './dispatch_records'
import { showGridState } from './grid_status'
import { showTime } from '../desk_client'
import type { GridForecast } from './grid_forecast'
import { PlanDag, type PlanCells } from './plan_dag'

type InspectorProps = {
  selected: Pick<GridCell, 'key'>
  source: string
  expand?: string
  limit?: string
  onClose: () => void
}

export function InstanceDag({ selected, source, expand = '', limit = '600', onClose }: InspectorProps) {
  const [review, setReview] = useState<TraceTarget>()
  const [bookmark] = useState({})
  const { task_instance_id: target, as_of_date: day } = selected.key
  const query = getQuery({ grid: 'anchor', target, start: day, end: day, limit, expand })
  const { data, error } = useSnapshot<ViewPage<GridCell> & { truncated: boolean; access_stamp: string }>(
    'grid?' + query,
    source,
  )
  const current = data?.items.find((t) => getId(t.key) === getId(selected.key) && !t.masked)
  if (!error && current && data)
    return review ? (
      <DispatchReview
        initial={review}
        source={source}
        stamp={data.access_stamp}
        cells={limit}
        onReturn={() => setReview(undefined)}
        onClose={onClose}
      />
    ) : (
      <TaskDag
        source={source}
        cells={data.items}
        selected={current}
        onClose={onClose}
        truncated={data.truncated}
        bookmark={bookmark}
        review={setReview}
      />
    )
  return (
    <>
      <span role={error || data ? 'alert' : 'status'}>
        {error?.message || (data ? '当前实例不可见' : '正在读取上下游…')}
      </span>
      <button onClick={onClose}>关闭</button>
    </>
  )
}

export function GridInspector({
  selected,
  source,
  expand,
  limit,
  cells,
  truncated,
  onInspect,
}: {
  selected?: GridCell | GridForecast
  source: string
  expand: string
  limit?: string
  cells: PlanCells
  truncated?: boolean
  onInspect: () => void
}) {
  const [open, setOpen] = useState(false)
  if (!selected) return <footer>选择一个任务实例</footer>
  if ('seeder' in selected)
    return (
      <footer aria-label="预计任务">
        <i className="forecastSample" />
        <b>未登记</b>
        <span>
          {selected.key.as_of_date} · {selected.key.task_instance_id}
        </span>
        <span>
          预计由 {selected.seeder.task_instance_id}（{selected.seeder.as_of_date}）创建
        </span>
        <span>
          {selected.blocked
            ? '接续中断 · ' + showGridState(selected.blocked)
            : '最早 ' + showTime(selected.expected_at || '')}
        </span>
        <button type="button" onClick={() => setOpen(true)}>
          <GitFork size={15} /> 计划推算
        </button>
        {open && <PlanDag selected={selected} cells={cells} truncated={truncated} onClose={() => setOpen(false)} />}
      </footer>
    )
  return (
    <footer aria-label="当前实例">
      <i className="stateSwatch" data-state={selected.state} />
      <b>{selected.state}</b>
      <span>{selected.key.as_of_date}</span>
      {selected.masked ? (
        <span>{selected.key.task_instance_id}</span>
      ) : (
        <>
          <button
            type="button"
            aria-label="查看实例详情"
            title="查看实例详情"
            className="instanceName"
            onClick={onInspect}
          >
            {selected.key.task_instance_id}
          </button>
          <span>v{selected.version}</span>
          <button type="button" onClick={() => setOpen(true)}>
            <GitFork size={15} />
            DAG
          </button>
          {open && (
            <InstanceDag
              selected={selected}
              source={source}
              expand={expand}
              limit={limit}
              onClose={() => setOpen(false)}
            />
          )}
        </>
      )}
    </footer>
  )
}
