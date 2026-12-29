import React, { useContext, useEffect, useMemo, useRef, useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { ArrowLeft, Filter, RefreshCw, Plus } from 'lucide-react'
import { canAccess, SessionContext, changeView, openTask, RouteState, TaskKey, showTime } from '../desk_client'
import { TaskDetail } from '../task_detail'
import { DateRange } from '../date_range'
import { getQuery, getId } from './grid_order'
import { useGridParts } from './grid_parts'
import { GridLabels } from './grid_labels'
import { groupGridCells, groupGridCounts, showGridState } from './grid_status'
import { useGridFolds, GridPages } from './grid_folds'
import { useBatchOverlay } from './grid_batches'
import { buildAxes, selectGrid } from './grid_forecast'
import './grid_styles.css'

import { GridLegend } from './grid_links'
import { GridSquares } from './grid_squares'
import { GridInspector } from './grid_inspector'
import { width, height, left, top, square } from './grid_geometry'
export function TaskGrid({ route: r }: { route: RouteState }) {
  const client = useQueryClient()
  const session = useContext(SessionContext)
  const dynamic = r.grid === 'anchor'
  const fromOverview = r.overviewBack?.startsWith('page=overview&')
  const query = getQuery(r)
  const { data, error, loading, registeredReady } = useGridParts(query, r.source)
  const overlay = useBatchOverlay(dynamic ? undefined : data)
  const [base, setBase] = useState(r.sort)
  const pane = useRef<HTMLDivElement>(null)
  const cells = useMemo(() => groupGridCells(data?.items ?? []), [data])
  const counts = groupGridCounts(data?.registered_counts)
  const status = showGridState(r.status || '')
  const edge = 8
  const sort = r.sort || (dynamic && r.center) || base
  const axes = useMemo(() => buildAxes(cells, data?.forecasts, sort, edge), [cells, data, sort])
  const { ref, groups } = axes
  useEffect(() => {
    if (registeredReady && !base && ref) setBase(ref)
  }, [registeredReady, ref, base])
  const family = dynamic ? r.family : ''
  const anchor = dynamic ? r.target : ''
  const focus = getId({ task_instance_id: r.focus, as_of_date: r.dayKey })
  const folds = useGridFolds(axes, dynamic ? '' : query.toString(), focus, edge, status)
  const { days, rows, coords, planned } = folds
  const { visible, shown, all, plans, links, selected } = useMemo(
    () => selectGrid(coords, planned, family, status, focus, anchor),
    [coords, planned, family, status, focus, anchor],
  )
  const fullWidth = left + days.length * width + 2 * edge,
    fullHeight = top + rows.length * height
  const back = { ...r, id: '', date: '', run: '', sort: ref }
  function showCell(key: TaskKey, inspect = false) {
    if (!inspect && overlay.marks.has(getId(key))) return overlay.inspect(getId(key))
    const next: RouteState = { ...back, focus: key.task_instance_id, dayKey: key.as_of_date }
    if (plans.has(getId(key))) {
      delete next.id
      delete next.date
      delete next.run
    } else if (inspect || r.id) return openTask(key, data!.source, next)
    changeView(next)
  }
  function expandCell(direction: 'upstream' | 'downstream') {
    const expansions = r.expand ? JSON.parse(r.expand) : []
    changeView({ ...back, expand: JSON.stringify([...expansions, { key: selected!.key, direction }]) })
  }
  useEffect(() => {
    const panel = pane.current
    const el = panel?.querySelector<HTMLElement>(':is(.matrixCell,.matrixForecast)[aria-pressed=true]')
    if (el && panel) {
      const x = el.offsetLeft - (width - square) / 2
      const y = el.offsetTop - (height - square) / 2
      if (x - edge < panel.scrollLeft + left || x + width + edge > panel.scrollLeft + panel.clientWidth)
        panel.scrollLeft = x - left - edge
      if (y < panel.scrollTop + top || y + height > panel.scrollTop + panel.clientHeight) panel.scrollTop = y - top
    }
  }, [focus, all.get(focus)?.x, all.get(focus)?.y, !!r.id, ref, query.toString()])
  return (
    <section className="matrix">
      <div className="matrixBar">
        <button
          onClick={() =>
            fromOverview
              ? changeView(Object.fromEntries(new URLSearchParams(r.overviewBack)))
              : changeView({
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
          {fromOverview ? '返回总览' : '任务列表'}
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
              before: '',
              beforeId: '',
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
            value={status}
            onChange={(e) => changeView({ ...back, status: e.target.value })}
          >
            <option value="">全部状态</option>
            {[...new Set([...cells.map((t) => t.state), ...counts.keys(), status])].filter(Boolean).map((s) => (
              <option key={s} title={counts.has(s) ? '授权范围内已登记 ' + counts.get(s) + ' 项' : undefined}>
                {s}
              </option>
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
      {error && <p role="alert">{error}</p>}
      <GridLegend cells={visible}>
        {loading && <small role="status">正在读取{loading}…</small>}
        <small title={Intl.DateTimeFormat().resolvedOptions().timeZone + ' · 修订 ' + (data?.revision ?? '—')}>
          {visible.length}/{data?.registered_total ?? cells.length} 实例 · {showTime(data?.observed_at || '')}
          {counts.has(status) && ' · ' + status + ' 共 ' + counts.get(status) + ' 项'}
        </small>
        {(data?.truncated || r.before) && (
          <strong role="alert">部分结果 · {dynamic ? '请提高上限或缩小日期范围' : '仅显示本页'}</strong>
        )}
        <span>
          <i className="stateSwatch" />
          历史
        </span>
        <span>
          <i className="futureSample" />
          未来
        </span>
        {planned.size > 0 && (
          <span>
            <i className="forecastSample" />待 Seed
          </span>
        )}
        {data?.forecasts_truncated && <strong role="alert">仅显示部分预计任务</strong>}
      </GridLegend>
      {!dynamic && !!data && (
        <div className="gridTools">
          <GridPages route={r} journal={data} />
          {folds.controls}
          {overlay.controls}
        </div>
      )}
      <div className="matrixSplit">
        <div className="matrixPane" ref={pane}>
          {(!rows.length || !days.length) && (
            <p>
              {folds.active
                ? '已折叠全部实例'
                : loading
                  ? '正在读取实例…'
                  : error
                    ? '数据未完整载入，请刷新重试'
                    : '该范围内没有可见实例'}
            </p>
          )}
          {!!rows.length && !!days.length && (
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
                  <div className="matrixRowBand" aria-hidden="true" style={{ top: all.get(focus)!.y }} />
                  <div className="matrixDayBand" aria-hidden="true" style={{ left: all.get(focus)!.x }} />
                </>
              )}
              <GridLabels days={days} rows={rows} selected={selected} reference={ref} back={back} />
              <GridSquares
                marks={overlay.marks}
                positions={coords}
                forecasts={plans}
                all={all}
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
            stale={!!error && !selected}
          />
        )}
      </div>
      <GridInspector
        key={JSON.stringify([focus, !!selected, plans.has(focus), data?.source, data?.access_stamp])}
        cells={all}
        truncated={data?.truncated || data?.forecasts_truncated}
        selected={selected}
        source={data?.source || r.source}
        limit={r.limit || '600'}
        expand={dynamic ? r.expand : ''}
        onInspect={() => showCell(selected!.key, true)}
      />
    </section>
  )
}
