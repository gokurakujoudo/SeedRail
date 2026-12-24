import React from 'react'
import { showTime, type TaskKey } from '../desk_client'
import { getId, orderRows, type GridCell } from './grid_order'
import { placeCells, placeItems } from './grid_geometry'

export type GridForecast = {
  key: TaskKey
  group: string
  seeder: TaskKey
  expected_at: string | null
  projected?: boolean
  blocked?: string | null
  blocked_by?: TaskKey | null
}

export type ForecastPositions = ReturnType<typeof placeItems<GridForecast>>

export function buildAxes(cells: GridCell[], estimates: GridForecast[] = [], sort: string, edge: number) {
  const actual = new Set(cells.map((t) => getId(t.key)))
  const forecasts = [
    ...new Map(estimates.filter((f) => !actual.has(getId(f.key))).map((f) => [getId(f.key), f])).values(),
  ]
  const all = [...cells, ...forecasts]
  const days = [...new Set(all.map((t) => t.key.as_of_date))].sort()
  const observed = [...new Set(cells.map((t) => t.key.as_of_date))].sort()
  const ref = days.includes(sort) ? sort : observed.at(-1) || days.at(-1) || ''
  const known = orderRows(cells, ref)
  const names = new Set(known.map((t) => t.key.task_instance_id))
  const rows: (GridCell | GridForecast)[] = [...known]
  // A forecast may have no registered counterpart in the requested period.
  // Keep its coordinates separate from selectable instances and dependency paths.
  for (const item of forecasts) {
    const id = item.key.task_instance_id
    if (names.has(id)) continue
    names.add(id)
    rows.push(item)
  }
  return {
    days,
    rows,
    ref,
    groups: [...new Set(all.map((t) => t.group).filter(Boolean))],
    coords: placeCells(cells, days, rows, edge),
    planned: placeItems(forecasts, days, rows, edge),
  }
}

const reasons: Record<string, string> = {
  Cancelled: 'Seeder 已取消，接续中断',
  Paused: 'Seeder 已暂停，恢复后才能继续',
  Skipped: 'Seeder 已跳过，未登记后续任务',
  Abolished: 'Seeder 结果已废弃，接续中断',
  Failure: 'Seeder 执行失败，接续中断',
  Error: 'Seeder 运行出错，接续中断',
  Overdue: 'Seeder 已过期，接续中断',
  Success: 'Seeder 已成功，但未登记后续任务',
}
export function ForecastTip({ forecast }: { forecast: GridForecast }) {
  const { key, seeder, expected_at, projected, blocked, blocked_by } = forecast
  return (
    <>
      <strong>{key.task_instance_id}</strong>
      <div>未登记 · {key.as_of_date}</div>
      <dl>
        <dt>预计最早</dt>
        <dd>{expected_at ? showTime(expected_at) : '时间未定'}</dd>
        <dt>{projected ? '推算 Seeder' : '来源 Seeder'}</dt>
        <dd>
          {seeder.task_instance_id}
          <small>业务日 {seeder.as_of_date}</small>
        </dd>
      </dl>
      {projected && <small>按激活模板推算，来源 Seeder 尚未登记</small>}
      {blocked && (
        <div className="tipRelation">
          原计划 · {reasons[blocked] || '接续中断'}（{blocked}）
          {blocked_by && getId(blocked_by) !== getId(seeder) && (
            <small>
              中断源 · {blocked_by.task_instance_id} · {blocked_by.as_of_date}
            </small>
          )}
        </div>
      )}
    </>
  )
}
