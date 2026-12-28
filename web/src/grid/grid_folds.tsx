import React, { useMemo, useState } from 'react'
import { changeView, type RouteState } from '../desk_client'
import type { GridJournal } from './grid_batches'
import type { buildAxes } from './grid_forecast'
import { placeItems } from './grid_geometry'
import type { GridCell } from './grid_order'

type Axes = ReturnType<typeof buildAxes>
type Segment = { label: string; ids: string[]; key: string }

function showPeriod(t: Axes['rows'][number]) {
  if (!t.not_before) return '不限时间'
  if (t.holiday || t.offset == null) return t.holiday ? '休市日' : '未映射'
  return 'T' + (t.offset === 0 ? '' : t.offset > 0 ? '+' + t.offset : t.offset)
}

function showWeek(day: string) {
  const date = new Date(day)
  date.setUTCDate(date.getUTCDate() - ((date.getUTCDay() + 6) % 7))
  return date.toISOString().slice(0, 10)
}

function listSegments(entries: [string, string][]) {
  const segments: Segment[] = []
  for (const [id, label] of entries) {
    const last = segments.at(-1)
    if (last && last.label === label) last.ids.push(id)
    else segments.push({ label, ids: [id], key: JSON.stringify([label, id]) })
  }
  return segments
}

function FoldMenu({
  name,
  segments,
  folded,
  toggle,
}: {
  name: string
  segments: Segment[]
  folded: Set<string>
  toggle: (key: string) => void
}) {
  return (
    <select aria-label={name} value="" onChange={(e) => toggle(e.target.value)}>
      <option value="">{name}</option>
      {segments.map(({ key, label, ids }) => (
        <option key={key} value={key}>
          {folded.has(key) ? '展开' : '折叠'} {label}
          {name === '相对日'
            ? ' · ' + ids[0].split('.').at(-1) + ' 起 ' + ids.length + ' 行'
            : ' 当周 · ' + ids.length + ' 列'}
        </option>
      ))}
    </select>
  )
}

export function useGridFolds(axes: Axes, scope: string, focus: string, edge: number, status: string) {
  const [state, setState] = useState({ scope, folded: new Set<string>() })
  const result = useMemo(() => {
    const folded = state.scope === scope ? state.folded : new Set<string>()
    const periods = listSegments(axes.rows.map((t) => [t.key.task_instance_id, showPeriod(t)]))
    const weeks = listSegments(axes.days.map((day) => [day, showWeek(day)]))
    const hidden = (segments: Segment[]) => new Set(segments.filter((s) => folded.has(s.key)).flatMap((s) => s.ids))
    const tasks = hidden(periods)
    const dates = hidden(weeks)
    const active = scope && (tasks.size || dates.size)
    const rows = axes.rows.filter((t) => !tasks.has(t.key.task_instance_id))
    const days = axes.days.filter((date) => !dates.has(date))
    const shown = <T extends Pick<GridCell, 'key'>>(items: Map<string, { t: T }>) =>
      [...items.values()]
        .map(({ t }) => t)
        .filter((t) => !tasks.has(t.key.task_instance_id) && !dates.has(t.key.as_of_date))
    const coords = active ? placeItems(shown(axes.coords), days, rows, edge) : axes.coords
    const planned = active ? placeItems(shown(axes.planned), days, rows, edge) : axes.planned
    return { periods, weeks, folded, active, rows, days, coords, planned }
  }, [axes, scope, state, edge])
  const { periods, weeks, folded, active, coords, planned } = result
  const toggle = (key: string) => {
    const next = new Set(folded)
    if (next.has(key)) next.delete(key)
    else next.add(key)
    setState({ scope, folded: next })
  }
  const alarms = active
    ? [...axes.coords].filter(
        ([id, { t }]) =>
          !coords.has(id) &&
          (!status || t.state === status) &&
          !t.masked &&
          ['Failure', 'Error', 'Overdue', 'Interrupted', 'Abolished'].includes(t.state),
      ).length
    : 0
  const hiddenFocus = (axes.coords.has(focus) || axes.planned.has(focus)) && !coords.has(focus) && !planned.has(focus)
  const controls = (
    <>
      {!!periods.length && <FoldMenu name="相对日" segments={periods} folded={folded} toggle={toggle} />}
      {!!weeks.length && <FoldMenu name="自然周" segments={weeks} folded={folded} toggle={toggle} />}
      {!!active && (
        <>
          <button onClick={() => setState({ scope, folded: new Set() })}>全部展开</button>
          {hiddenFocus && <span role="status">选中项已折叠</span>}
          {!!alarms && <span role="status">折叠区有 {alarms} 个异常</span>}
        </>
      )}
    </>
  )
  return { ...result, controls }
}

export function GridPages({ route, journal }: { route: RouteState; journal?: GridJournal }) {
  const next = journal?.next_page
  if (!next && !route.before) return null
  function goTo(day = '', task = '') {
    changeView({ ...route, before: day, beforeId: task, sort: '', id: '', date: '', run: '' })
  }
  return (
    <>
      {route.before && <button onClick={() => goTo()}>回到首页</button>}
      {next && <button onClick={() => goTo(next.day, next.task)}>下一页</button>}
    </>
  )
}
