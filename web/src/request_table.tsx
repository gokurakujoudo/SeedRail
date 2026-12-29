import React, { useContext, useEffect, useState } from 'react'
import { ChevronDown, ChevronRight, ChevronLeft } from 'lucide-react'
import {
  actions,
  SessionContext,
  openTask,
  showExecution,
  showText,
  showTime,
  useSnapshot,
  type DeskReceipt,
  type RouteState,
  type TaskKey,
} from './desk_client'
import { DateControl } from './date_control'
import { DateRange } from './date_range'
import { StatusBadge } from './desk_labels'
import { ReceiptDetail } from './request_records'
import './request_table.css'
import { recoveryIds } from './operation_receipts'

type RequestItem = {
  key: TaskKey
  state: string
  execution_id?: number
  execution_number?: number
  choice?: string
  version?: number
  target?: number
  reason?: string
  before?: string
  deadline?: string
  paused?: boolean
  id?: number
}
type Report = DeskReceipt & {
  kind: 'operation' | 'seed' | 'cascade'
  at: string
  end_day?: string
  version?: number
  items?: RequestItem[]
}
type RequestPage = { items: Report[]; total: number; partial?: boolean }
const labels = {
  at: '提交时间',
  as_of_date: '业务日期',
  target: '操作对象',
  action: '操作',
  status: '进度',
  version: '版本',
  execution_number: '执行序号',
  request_id: '请求 ID',
}
type SortColumn = keyof typeof labels
const statuses: RouteState = {
  accepted: '已受理',
  rejected: '已拒绝',
  pending_lookup: '待核对',
  confirmation_required: '未受理，等待人工确认',
  stopping: '等待停止确认',
  stop_resolved: '已确认执行结束',
  registered: '已登记',
  queued: '排队中',
  unchanged: '未改动',
  pending: '登记待核实',
  waiting: '等待生效',
  applied: '已生效',
  refresh: '需重新核对',
}
const decisions: RouteState = {
  add: '新增',
  keep: '保留',
  replace: '换版',
  new: '新建执行',
  reuse: '沿用',
  interrupt: '中断后重开',
  added: '新增',
  kept: '保留',
  replaced: '换版',
}
const columns = Object.keys(labels) as SortColumn[]
const pageSize = 50

export function filterRequests(values: FormData) {
  const params = new URLSearchParams()
  for (const [k, raw] of values) {
    const v = String(raw).trim()
    if (!v) continue
    if (k === 'start' || k === 'end') {
      const date = new Date(v + 'T00:00:00')
      if (k === 'end') date.setDate(date.getDate() + 1)
      params.set(k, date.toISOString())
    } else params.set(k, v)
  }
  return params
}
function BatchDetails({ row }: { row: Report }) {
  return (
    <article className="requestBatch">
      <b>
        {actions[row.action]} · {statuses[row.status] || row.status}　{row.request_id}
      </b>
      <p>{row.reason}</p>
      {row.items?.map((t, i) => (
        <div key={i} className="line">
          <time>{t.key.as_of_date}</time>
          <strong>{t.key.task_instance_id}</strong>
          {t.choice && <span>{decisions[t.choice] || t.choice}</span>}
          {t.version != null && <span>v{t.version}</span>}
          {t.target != null && <span>→ v{t.target}</span>}
          {t.before && <span>{t.before} →</span>}
          {t.state && <StatusBadge state={t.state} />}
          {t.paused != null && (
            <span>
              {t.paused ? '暂停' : '正常等待'} · 截止 {t.deadline ? showTime(t.deadline) : '无限期'}
            </span>
          )}
          <span>{t.reason}</span>
          {row.kind === 'cascade' && t.id != null && <span>{recoveryIds(t.id, t.execution_id, row.status)}</span>}
          {t.execution_id && row.source && (
            <button onClick={() => openTask(t.key, row.source, {}, t.execution_id)}>
              {row.kind === 'seed' ? '原执行' : '执行'} {showExecution(t.execution_number)} · 查看实例
            </button>
          )}
        </div>
      ))}
    </article>
  )
}
export function RequestList({ route }: { route: RouteState }) {
  return (
    <RequestTable key={route.kind + '/' + route.request} deepLink={route.request} kind={route.kind || 'operation'} />
  )
}
function RequestTable({ deepLink, kind }: { deepLink?: string; kind: string }) {
  const [filters, setFilters] = useState(new URLSearchParams(deepLink ? { request_id: deepLink } : {}))
  const [sort, setSort] = useState<SortColumn>('at')
  const [order, setOrder] = useState('desc')
  const [offset, setOffset] = useState(0)
  const [opened, setOpened] = useState(new Set<string>())
  const [generation, reset] = useState(0)
  const args = new URLSearchParams(filters)
  for (const [key, v] of Object.entries({ sort, order, offset, limit: pageSize })) args.set(key, String(v))
  const records = useSnapshot<RequestPage>('operations?' + args)
  const { access } = useContext(SessionContext)
  const [pending] = useState(() => access?.snapshot().uncertain.find((r) => r.id === deepLink && r.kind === kind))
  const checking = pending && !generation && filters.get('request_id') === deepLink
  const page = records.error ? undefined : records.data
  const verified =
    checking && !page?.partial && pending.source
      ? page?.items.filter((r) => r.request_id === deepLink && r.kind === kind && r.source === pending.source)
      : undefined
  const match = verified?.length === 1 ? verified[0] : undefined
  const receipt = match && access?.matches(match.request_id, match) ? match : undefined
  const data = !checking ? page : receipt ? { items: [receipt], total: 1, partial: false } : undefined
  useEffect(() => {
    if (receipt) access?.finish(receipt.request_id, receipt)
  }, [access, receipt])
  const total = data?.total ?? 0
  const pinned = !generation && (!pending || checking) && deepLink
  function sortRows(column: SortColumn) {
    setOrder(sort === column && order === 'asc' ? 'desc' : 'asc')
    setSort(column)
    setOffset(0)
  }
  return (
    <section className="card requestDesk">
      <header className="cardTitle">
        <h2>最近提交与待处理请求</h2>
        <small>共 {total} 笔 · 回执表示请求进度，展开查看执行结果</small>
        <button disabled={!offset} aria-label="上一页" onClick={() => setOffset(offset - pageSize)}>
          <ChevronLeft size={15} />
        </button>
        <span>
          {Math.floor(offset / pageSize) + 1} / {Math.max(1, Math.ceil(total / pageSize))}
        </span>
        <button disabled={offset + pageSize >= total} aria-label="下一页" onClick={() => setOffset(offset + pageSize)}>
          <ChevronRight size={15} />
        </button>
      </header>
      <form
        className="filters"
        key={generation}
        onSubmit={(e) => {
          e.preventDefault()
          setFilters(filterRequests(new FormData(e.currentTarget)))
          setOffset(0)
        }}
      >
        <input name="q" aria-label="搜索请求" placeholder="任务组、任务或请求 ID" />
        <input name="request_id" aria-label="精确请求 ID" defaultValue={pinned || ''} placeholder="精确请求 ID" />
        提交日期
        <DateRange label="提交日期段" />
        <DateControl title="业务日期" name="as_of_date" />
        <select name="action" aria-label="操作类型">
          <option value="">全部操作</option>
          {Object.entries(actions).map(([k, v]) => (
            <option key={k} value={k}>
              {v}
            </option>
          ))}
        </select>
        <select name="status" aria-label="请求进度">
          <option value="">全部进度</option>
          {Object.entries(statuses).map(([k, v]) => (
            <option key={k} value={k}>
              {v}
            </option>
          ))}
        </select>
        <button className="primary">筛选</button>
        <button
          type="button"
          onClick={() => {
            setFilters(new URLSearchParams())
            reset(generation + 1)
            setOffset(0)
            setSort('at')
            setOrder('desc')
          }}
        >
          重置
        </button>
      </form>
      {records.error && <p role="alert">{records.error.message}</p>}
      {checking && page && !data && <p role="alert">尚未核实原运行库的回执，请勿重投。保留原请求号并核对登记记录。</p>}
      {data?.partial && <p role="alert">部分请求暂时无法查询，请稍后刷新。</p>}
      {pinned && data && kind === 'operation' && !data.items.some((row) => row.request_id === pinned) && (
        <ReceiptDetail id={pinned} />
      )}
      {data && !data.items.length && <p className="empty">尚未提交请求</p>}
      <div className="requestScroll">
        <table>
          <thead>
            <tr>
              {columns.map((col) => (
                <th key={col} aria-sort={col !== sort ? 'none' : order === 'asc' ? 'ascending' : 'descending'}>
                  <button onClick={() => sortRows(col)}>
                    {labels[col]}
                    {col === sort && (order === 'asc' ? ' ↑' : ' ↓')}
                  </button>
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {data?.items.map((r) => {
              const key = r.kind + '/' + r.request_id
              const expanded = opened.has(key) !== (pinned === r.request_id && kind === (r.kind || 'operation'))
              return (
                <React.Fragment key={key}>
                  <tr aria-selected={expanded}>
                    <td>
                      <button
                        className="textButton"
                        aria-label={r.key.task_instance_id + ' · ' + r.request_id}
                        aria-expanded={expanded}
                        onClick={() => {
                          const next = new Set(opened)
                          if (!next.delete(key)) next.add(key)
                          setOpened(next)
                        }}
                      >
                        {expanded ? <ChevronDown size={14} /> : <ChevronRight size={14} />} {showTime(r.at)}
                      </button>
                    </td>
                    <td>
                      {r.key.as_of_date}
                      {r.end_day && r.end_day !== r.key.as_of_date && ' – ' + r.end_day}
                    </td>
                    <td>{r.key.task_instance_id}</td>
                    <td>{actions[r.action] || r.action}</td>
                    <td>{statuses[r.status] || showText(r.status)}</td>
                    <td>{r.version != null ? 'v' + r.version : '—'}</td>
                    <td>{showExecution(r.execution_number)}</td>
                    <td>{r.request_id}</td>
                  </tr>
                  {expanded && (
                    <tr>
                      <td colSpan={columns.length}>
                        {r.kind === 'seed' || r.kind === 'cascade' ? (
                          <BatchDetails row={r} />
                        ) : (
                          <ReceiptDetail id={r.request_id} />
                        )}
                      </td>
                    </tr>
                  )}
                </React.Fragment>
              )
            })}
          </tbody>
        </table>
      </div>
    </section>
  )
}
