import React, { useContext, useEffect, useMemo, useRef, useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { ArrowLeft, Filter, RefreshCw, Plus } from 'lucide-react'
import {
  canAccess,
  SessionContext,
  changeView,
  openTask,
  RouteState,
  TaskKey,
  useSnapshot,
  ViewPage,
  showTime,
} from '../desk_client'
import { TaskDetail } from '../task_detail'
import { DateRange } from '../date_range'
import { getQuery, getId, GridCell, showStart } from './grid_order'
import { buildAxes, type GridForecast } from './grid_forecast'
import './grid_styles.css'

import { GridLegend, collectLinks } from './grid_links'
import { GridSquares } from './grid_squares'
import { GridInspector } from './grid_inspector'
import { width, height, left, top, square } from './grid_geometry'
type GridResult = ViewPage<GridCell> & {
  truncated: boolean
  forecasts?: GridForecast[]
  forecasts_truncated?: boolean
  range_start?: string
  range_end?: string
}
export function TaskGrid({ route: r }: { route: RouteState }) {
  const client = useQueryClient()
  const session = useContext(SessionContext)
  const dynamic = r.grid === 'anchor'
  const query = getQuery(r)
  const { data, error } = useSnapshot<GridResult>('grid?' + query, r.source)
  const [base, setBase] = useState(r.sort)
  const pane = useRef<HTMLDivElement>(null)
  const cells = useMemo(() => (error ? [] : (data?.items ?? [])), [data, error])
  const edge = 8
  const sort = r.sort || (dynamic && r.center) || base
  const { days, rows, ref, groups, coords, planned } = useMemo(
    () => buildAxes(cells, error ? [] : data?.forecasts, sort, edge),
    [cells, data, error, sort],
  )
  useEffect(() => {
    if (!base && ref) setBase(ref)
  }, [ref, base])
  const family = dynamic ? r.family : ''
  const anchor = dynamic ? r.target : ''
  const focus = getId({ task_instance_id: r.focus, as_of_date: r.dayKey })
  const { visible, shown, links, selected } = useMemo(() => {
    const shown = new Map(
      [...coords].filter(
        ([, { t }]) =>
          t.key.task_instance_id === anchor || ((!r.status || t.state === r.status) && (!family || family === t.group)),
      ),
    )
    const visible = [...shown.values()].map(({ t }) => t)
    const selected = shown.get(focus)?.t
    const links = selected
      ? collectLinks(visible, focus).filter((l) => !coords.has(getId(l.peer)) || shown.has(getId(l.peer)))
      : []
    return { visible, shown, links, selected }
  }, [coords, family, r.status, focus, anchor])
  const fullWidth = left + days.length * width + 2 * edge,
    fullHeight = top + rows.length * height
  const back = { ...r, id: '', date: '', run: '', sort: ref }
  function showCell(key: TaskKey, inspect = false) {
    const next = { ...back, focus: key.task_instance_id, dayKey: key.as_of_date }
    if (inspect || r.id) openTask(key, data!.source, next)
    else changeView(next)
  }
  function expandCell(direction: 'upstream' | 'downstream') {
    const expansions = r.expand ? JSON.parse(r.expand) : []
    changeView({ ...back, expand: JSON.stringify([...expansions, { key: selected!.key, direction }]) })
  }
  useEffect(() => {
    const panel = pane.current
    const el = panel?.querySelector<HTMLElement>('.matrixCell[aria-pressed=true]')
    if (el && panel) {
      const x = el.offsetLeft - (width - square) / 2
      const y = el.offsetTop - (height - square) / 2
      if (x - edge < panel.scrollLeft + left || x + width + edge > panel.scrollLeft + panel.clientWidth)
        panel.scrollLeft = x - left - edge
      if (y < panel.scrollTop + top || y + height > panel.scrollTop + panel.clientHeight) panel.scrollTop = y - top
    }
  }, [focus, !!selected, !!r.id, ref, query.toString()])
  return (
    <section className="matrix">
      <div className="matrixBar">
        <button
          onClick={() =>
            changeView({
              page: 'tasks',
              group: r.group || '',
              start: r.listStart || '',
              end: r.listEnd || '',
              state: r.state || '',
              offset: r.offset || '0',
            })
          }
        >
          <ArrowLeft size={15} />
          任务列表
        </button>
        <strong title={r.target}>
          {dynamic ? '依赖' : '任务组'} Grid · {r.target}
        </strong>
        <form
          key={query.toString()}
          onSubmit={(e) => {
            e.preventDefault()
            setBase('')
            changeView({
              ...back,
              sort: '',
              center: '',
              centerId: '',
              expand: '',
              ...(Object.fromEntries(new FormData(e.currentTarget)) as RouteState),
            })
          }}
        >
          <DateRange start={r.start || data?.range_start || ''} end={r.end || data?.range_end || ''} />
          <label>
            上限
            <input name="limit" type="number" min="1" max="2000" defaultValue={r.limit || '600'} />
          </label>
          <button>
            <Filter size={14} />
            应用范围
          </button>
          <select
            aria-label="显示状态"
            value={r.status || ''}
            onChange={(e) => changeView({ ...back, status: e.target.value })}
          >
            <option value="">全部状态</option>
            {[...new Set(cells.map((t) => t.state))].map((s) => (
              <option key={s}>{s}</option>
            ))}
          </select>
          {dynamic && (
            <select
              aria-label="显示任务组"
              value={r.family || ''}
              onChange={(e) => changeView({ ...back, family: e.target.value })}
            >
              <option value="">全部任务组</option>
              {groups.map((g) => (
                <option key={g}>{g}</option>
              ))}
            </select>
          )}
        </form>
        <button aria-label="刷新视图" title="刷新视图" onClick={() => client.invalidateQueries()}>
          <RefreshCw size={15} />
        </button>
        {canAccess(session, 'temporary') && (
          <button
            className="primary"
            title="新建临时任务"
            aria-label="新建临时任务"
            onClick={() => changeView({ page: 'new' })}
          >
            <Plus size={16} />
          </button>
        )}
      </div>
      {error && <p role="alert">{error.message}</p>}
      <GridLegend cells={visible}>
        <small title={Intl.DateTimeFormat().resolvedOptions().timeZone + ' · 修订 ' + (data?.revision ?? '—')}>
          {visible.length}/{cells.length} 实例 · {showTime(data?.observed_at || '')}
        </small>
        {data?.truncated && <strong role="alert">部分结果 · 请提高上限或缩小日期范围</strong>}
        {planned.size > 0 && (
          <span>
            <i className="forecastSample" />待 Seed
          </span>
        )}
        {data?.forecasts_truncated && <strong role="alert">仅显示部分预计任务</strong>}
      </GridLegend>
      <div className="matrixSplit">
        <div className="matrixPane" ref={pane}>
          {!rows.length && <p>{data ? '该范围内没有可见实例' : '正在读取实例…'}</p>}
          {!!rows.length && (
            <div
              className="matrixCanvas"
              style={
                {
                  width: fullWidth,
                  height: fullHeight,
                  '--cell-width': width + 'px',
                  '--cell-height': height + 'px',
                  '--cell-size': square + 'px',
                  '--axis-width': left + 'px',
                  '--grid-edge': edge + 'px',
                  '--header-height': top + 'px',
                } as React.CSSProperties
              }
            >
              {selected && (
                <>
                  <div className="matrixRowBand" aria-hidden="true" style={{ top: shown.get(focus)!.y }} />
                  <div className="matrixDayBand" aria-hidden="true" style={{ left: shown.get(focus)!.x }} />
                </>
              )}
              <header>
                <strong>
                  任务 <small>· 最早启动</small>
                </strong>
                {days.map((day) => (
                  <button
                    key={day}
                    aria-label={day.slice(2) + ' (' + '日一二三四五六'[new Date(day).getUTCDay()] + ')'}
                    title={'按 ' + day + ' 的依赖与最早启动时间排序'}
                    aria-pressed={day === ref}
                    data-selected={selected?.key.as_of_date === day}
                    onClick={() => changeView({ ...back, sort: day })}
                  >
                    <span>{day.slice(2, 4)}</span>
                    <b>{day.slice(5)}</b>
                    <span>({'日一二三四五六'[new Date(day).getUTCDay()]})</span>
                  </button>
                ))}
              </header>
              <div className="matrixAxis">
                {rows.map((t) => (
                  <div
                    key={getId(t.key)}
                    data-anchor={dynamic && t.key.task_instance_id === r.target}
                    data-selected={selected?.key.task_instance_id === t.key.task_instance_id}
                    title={t.key.task_instance_id}
                  >
                    <b>
                      {t.key.task_instance_id.startsWith(t.group + '.')
                        ? t.key.task_instance_id.slice(t.group.length + 1)
                        : t.key.task_instance_id}
                    </b>
                    {(!('masked' in t) || !t.masked) && (
                      <small>
                        {dynamic && t.group && t.group + ' · '}
                        {'seeder' in t ? '未登记' : showStart(t)}
                      </small>
                    )}
                  </div>
                ))}
              </div>
              <GridSquares
                positions={coords}
                forecasts={planned}
                status={r.status}
                family={family}
                anchor={anchor}
                shown={shown}
                focus={focus}
                links={links}
                fullWidth={fullWidth}
                fullHeight={fullHeight}
                onSelect={showCell}
                onExpand={dynamic ? expandCell : undefined}
              />
            </div>
          )}
        </div>
        {r.id && (
          <TaskDetail
            key={r.id + r.date}
            task={{ task_instance_id: r.id, as_of_date: r.date }}
            source={r.source}
            route={r}
            back={back}
            stale={!!error}
          />
        )}
      </div>
      <GridInspector
        key={focus}
        selected={selected}
        source={data?.source || r.source}
        expand={dynamic ? r.expand : ''}
        onInspect={() => showCell(selected!.key, true)}
      />
    </section>
  )
}
