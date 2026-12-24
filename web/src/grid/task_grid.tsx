import React, { useEffect, useMemo, useRef, useState } from 'react'
import { ArrowLeft, ArrowRight, Filter } from 'lucide-react'
import {
  showEvidence,
  changeView,
  openTask,
  RouteState,
  TaskKey,
  useSnapshot,
  ViewPage,
  showTime,
} from '../desk_client'
import { TaskDetail } from '../task_detail'
import { getQuery, getId, GridCell, orderRows, showStart } from './grid_order'
import './grid_styles.css'

import { placeCells, connectCells, width, height, left, top } from './grid_geometry'
type GridResult = ViewPage<GridCell> & { truncated: boolean }
export function TaskGrid({ route: r }: { route: RouteState }) {
  const dynamic = r.grid === 'anchor'
  const query = getQuery(r)
  const { data, error } = useSnapshot<GridResult>('grid?' + query, r.source)
  const [base, setBase] = useState(r.sort)
  const pane = useRef<HTMLDivElement>(null)
  const cells = useMemo(() => (error ? [] : (data?.items ?? [])), [data, error])
  const days = [...new Set(cells.map((t) => t.key.as_of_date))].sort()
  const ref = r.sort || base || days.at(-1) || ''
  useEffect(() => {
    if (!base && ref) setBase(ref)
  }, [ref, base])
  const rows = useMemo(() => orderRows(cells, ref), [cells, ref])
  const groups = [...new Set(cells.map((t) => t.group).filter(Boolean))]
  const filter = (t: GridCell) => (!r.status || t.state === r.status) && (!r.family || r.family === t.group)
  const coords = placeCells(cells, days, rows)
  const focus = getId({ task_instance_id: r.focus, as_of_date: r.dayKey })
  const selected = coords.get(focus)?.t
  const fullWidth = left + days.length * width,
    fullHeight = top + rows.length * height
  const back = { ...r, id: '', date: '', run: '', sort: ref }
  const links = cells.flatMap((t) => t.parents.map((k) => ({ a: getId(k), b: getId(t.key), k, t })))
  const connected = links.filter((l) => l.a === focus || l.b === focus)
  const highlighted = new Set(connected.flatMap((l) => [l.a, l.b]))
  function showCell(key: TaskKey) {
    openTask(key, data!.source, { ...back, focus: key.task_instance_id, dayKey: key.as_of_date })
  }
  useEffect(() => {
    const el = pane.current?.querySelector<HTMLElement>('.matrixCell[aria-pressed=true]')
    if (el && pane.current) {
      const panel = pane.current
      if (el.offsetLeft < panel.scrollLeft + left || el.offsetLeft + width > panel.scrollLeft + panel.clientWidth)
        panel.scrollLeft = el.offsetLeft - left
      if (el.offsetTop < panel.scrollTop + top || el.offsetTop + height > panel.scrollTop + panel.clientHeight)
        panel.scrollTop = el.offsetTop - top
    }
  }, [focus, !!selected, !!r.id])
  return (
    <section className="matrix">
      <div className="matrixBar">
        <button
          onClick={() =>
            changeView({
              page: 'tasks',
              group: r.group || '',
              day: r.day || '',
              state: r.state || '',
              offset: r.offset || '0',
            })
          }
        >
          <ArrowLeft size={15} />
          任务列表
        </button>
        <strong>
          {dynamic ? '依赖' : '任务组'} Grid · {r.target}
        </strong>
        {['候选依赖', '派发证据'].map((label, i) => (
          <button
            key={label}
            aria-pressed={Boolean(i) === (r.mode === 'facts')}
            onClick={() => changeView({ ...back, mode: i ? 'facts' : '' })}
          >
            {label}
          </button>
        ))}
        <small>
          {Intl.DateTimeFormat().resolvedOptions().timeZone} · {showTime(data?.observed_at || '')} · 帧{' '}
          {data?.revision ?? '—'}
        </small>
      </div>
      <form
        className="matrixBar"
        key={query.toString()}
        onSubmit={(e) => {
          e.preventDefault()
          setBase('')
          changeView({ ...back, sort: '', ...(Object.fromEntries(new FormData(e.currentTarget)) as RouteState) })
        }}
      >
        <label>
          起始日
          <input type="date" name="start" defaultValue={r.start} />
        </label>
        <label>
          截至
          <input type="date" name="end" defaultValue={r.end} />
        </label>
        {dynamic && (
          <label>
            深度
            <input name="depth" type="number" min="0" max="24" defaultValue={r.depth || '4'} />
          </label>
        )}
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
        <small>
          {cells.filter(filter).length} / {cells.length} 格
        </small>
        {data?.truncated && <strong role="alert">部分结果 · 请扩大深度或上限，或缩小日期范围</strong>}
      </form>
      {error && <p role="alert">{error.message}</p>}
      <div className="matrixSplit">
        <div className="matrixPane" ref={pane}>
          {!cells.length && <p>{data ? '该范围内没有可见实例' : '正在读取实例…'}</p>}
          {!!cells.length && (
            <div className="matrixCanvas" style={{ width: fullWidth, height: fullHeight }}>
              <header>
                <strong>任务 · 排序基准 ↓</strong>
                {days.map((day) => (
                  <button
                    key={day}
                    aria-label={day + (day === ref ? ' ↓' : '')}
                    aria-pressed={day === ref}
                    onClick={() => changeView({ ...back, sort: day })}
                  >
                    {day}{' '}
                    <small>
                      {'日一二三四五六'[new Date(day).getUTCDay()]}
                      {day === ref ? ' ↓' : ''}
                    </small>
                  </button>
                ))}
              </header>
              <div className="matrixAxis">
                {rows.map((t) => (
                  <div
                    key={getId(t.key)}
                    data-anchor={dynamic && t.key.task_instance_id === r.target}
                    title={t.key.task_instance_id}
                  >
                    <b>
                      {t.key.task_instance_id.startsWith(t.group + '.')
                        ? t.key.task_instance_id.slice(t.group.length + 1)
                        : t.key.task_instance_id}
                    </b>
                    <small>
                      {t.group} · {showStart(t)}
                    </small>
                  </div>
                ))}
              </div>
              {[...coords].map(([id, { x, y, t }]) => (
                <button
                  className="matrixCell"
                  style={{ left: x + 7, top: y + 4 }}
                  title={t.key.task_instance_id + ' · ' + showTime(t.not_before ?? '') + ' · v' + t.version}
                  key={id}
                  data-state={t.state}
                  aria-pressed={id === focus}
                  data-linked={highlighted.has(id)}
                  disabled={!filter(t)}
                  aria-label={[t.key.task_instance_id, t.key.as_of_date, t.state].join(' ')}
                  onClick={() => showCell(t.key)}
                >
                  {filter(t) ? (
                    <>
                      <b>
                        {t.switching
                          ? '↻ '
                          : t.restricted
                            ? '◐ '
                            : t.parents.some((k) => k.as_of_date !== t.key.as_of_date)
                              ? '↗ '
                              : '● '}
                        {t.state}
                        {(t.attempts ?? 0) > 1 && <em title={'本版共 ' + t.attempts + ' 次执行'}>×{t.attempts}</em>}
                      </b>
                      <small>
                        {showStart(t)}
                        {!t.holiday && t.offset != null && ' · v' + t.version}
                      </small>
                    </>
                  ) : (
                    '已筛除'
                  )}
                </button>
              ))}
              <svg width={fullWidth} height={fullHeight} aria-hidden="true">
                <defs>
                  <marker id="railTip" markerWidth="6" markerHeight="6" refX="4" refY="3" orient="auto">
                    <path d="M0 0L5 3L0 6Z" fill="#175a96" />
                  </marker>
                </defs>
                {connected.map(({ a, b }) => {
                  const p = coords.get(a),
                    q = coords.get(b)
                  if (!p || !q || !filter(p.t) || !filter(q.t)) return null
                  const path = connectCells(p, q)
                  return (
                    <path
                      key={a + '>' + b}
                      d={path}
                      fill="none"
                      stroke="#175a96"
                      strokeWidth="2"
                      markerEnd="url(#railTip)"
                    />
                  )
                })}
              </svg>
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
      <footer>
        {selected && (
          <strong>
            {selected.key.task_instance_id} · {selected.key.as_of_date}
          </strong>
        )}
        {selected?.restricted && <span>存在受限依赖</span>}
        {selected?.switching && <span>等待换版</span>}
        {connected.map(({ a, b, k, t }) => (
          <span key={a + b}>
            {k.task_instance_id} {k.as_of_date}
            <ArrowRight size={14} />
            {t.key.task_instance_id} {t.key.as_of_date}
            {!coords.has(a) && ' · 未登记或范围外'}
          </span>
        ))}
        {selected?.inputs.map(({ run, input }, i) => (
          <span key={i}>
            #{run} ← {input.key.task_instance_id} {showEvidence(input)}
          </span>
        ))}
        {selected?.more && '更多证据见执行历史'}
        {!connected.length && '空格表示未登记或不在关系范围 · 选择实例查看详情和相邻关系'}
      </footer>
    </section>
  )
}
