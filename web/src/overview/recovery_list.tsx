import React from 'react'
import { ChevronDown, ChevronLeft, ChevronRight, ExternalLink } from 'lucide-react'
import { changeView, showTime, type RouteState, type TaskKey } from '../desk_client'
import { StatusBadge } from '../desk_labels'
import { openDocument } from '../document_navigation'
import { InteractiveDag } from '../grid/interactive_dag'
import './recovery_list.css'

type RecoveryTask = {
  key: TaskKey
  state: string
  version: number
  execution_id: number
  execution_number: number
  parents: TaskKey[]
  used: TaskKey[]
  priority: number
}
const labels = { waiting: '等待停止', refresh: '需重新确认', applied: '已生效' }
type RecoveryEntry = {
  id: string
  at: string
  actor: string
  status: keyof typeof labels
  first: TaskKey
  counts: Record<string, number>
  tasks: RecoveryTask[]
}
export type RecoveryPage = { total: number; items: RecoveryEntry[]; offset?: number }

function RecoveryDetails({ source, tasks }: { source: string; tasks: RecoveryTask[] }) {
  const nodes = tasks.map((row) => ({
    ...row,
    focusable: true,
    subtitle: row.key.as_of_date + ' · v' + row.version + ' #' + row.execution_number,
    caption: '优先级 ' + row.priority,
    onOpen: () =>
      openDocument({
        page: 'tasks',
        source,
        id: row.key.task_instance_id,
        date: row.key.as_of_date,
        run: String(row.execution_id),
      }),
  }))
  return (
    <div className="repairDetails">
      <div>
        {nodes.map((item) => (
          <button
            key={item.execution_id}
            onClick={item.onOpen}
            aria-label={
              '查看执行 #' + item.execution_number + ' ' + item.key.task_instance_id + ' ' + item.key.as_of_date
            }
          >
            <strong>{item.key.task_instance_id}</strong>
            <ExternalLink size={13} />
            <small>
              {item.subtitle} · {item.caption}
            </small>
            <StatusBadge state={item.state} />
          </button>
        ))}
      </div>
      <InteractiveDag nodes={nodes} label="批次任务 DAG" fitInitially />
    </div>
  )
}
export function RecoveryList({ page, source, route }: { page: RecoveryPage; source: string; route: RouteState }) {
  const offset = page.offset ?? (Number(route.recovery_offset) || 0)
  const show = (id: string, start = offset) =>
    changeView({ ...route, tab: 'recoveries', recovery: id, recovery_offset: String(start) })
  return (
    <>
      <div className="shiftScroll repairScroll">
        {page.items.map((entry) => {
          const expanded = route.recovery === entry.id
          return (
            <section key={entry.id}>
              <button className="repairHeader" aria-expanded={expanded} onClick={() => show(expanded ? '' : entry.id)}>
                {expanded ? <ChevronDown size={15} /> : <ChevronRight size={15} />}
                <time>{showTime(entry.at)}</time>
                <strong>{entry.actor}</strong>
                <span>{labels[entry.status]}</span>
                <b title={entry.first.task_instance_id}>{entry.first.task_instance_id}</b>
                {Object.entries(entry.counts).map(([name, count]) => (
                  <span key={name}>
                    <StatusBadge state={name} /> × {count}
                  </span>
                ))}
              </button>
              {expanded && !!entry.tasks.length && <RecoveryDetails tasks={entry.tasks} source={source} />}
            </section>
          )
        })}
        {!page.items.length && <p className="shiftEmpty">没有可见批次</p>}
      </div>
      <footer>
        <small>按受理时间倒序 · 不限业务日期 · 实线标出受理前采用过的依赖</small>
        <span>
          {Math.min(offset + 1, page.total)}–{Math.min(offset + 10, page.total)} / {page.total}
        </span>
        <button aria-label="上一页批次" disabled={!offset} onClick={() => show('', Math.max(0, offset - 10))}>
          <ChevronLeft size={14} />
        </button>
        <button aria-label="下一页批次" disabled={offset + 10 >= page.total} onClick={() => show('', offset + 10)}>
          <ChevronRight size={14} />
        </button>
      </footer>
    </>
  )
}
