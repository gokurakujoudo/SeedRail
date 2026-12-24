import React from 'react'
import { ChevronLeft, ChevronRight, ListFilter, Search } from 'lucide-react'
import { changeView, openTask, RouteState, showTime, TaskRecord, useSnapshot, ViewPage } from './desk_client'
import { StatusBadge } from './desk_labels'
import { TaskGrid } from './grid/task_grid'
import { TaskDetail } from './task_detail'
const states = [
  'Initialized',
  'Paused',
  'WaitTime',
  'WaitDependency',
  'Ready',
  'Running',
  'Success',
  'Cancelled',
  'Skipped',
  'Failure',
  'Error',
  'Overdue',
  'Abolished',
]

export function TaskBrowser({ route }: { route: RouteState }) {
  if (route.grid && route.target) return <TaskGrid key={route.grid + route.target} route={route} />
  return <TaskList route={route} />
}
function TaskList({ route }: { route: RouteState }) {
  const filters = { day: route.day || '', group: route.group || '', state: route.state || '' }
  const page = Math.max(0, Number(route.offset) || 0)
  const args = new URLSearchParams({ limit: '25', offset: String(page) })
  if (filters.day) args.set('as_of_date', filters.day)
  if (filters.group) args.set('group', filters.group)
  if (filters.state) args.set('state', filters.state)
  const list = useSnapshot<ViewPage<TaskRecord>>('instances?' + args)
  const data = list.data
  const back = { ...filters, page: 'tasks', offset: String(page) }
  const first = data?.items[0]
  const selected = route.id ? { task_instance_id: route.id, as_of_date: route.date } : first?.key
  const source = route.source || data?.source
  return (
    <div className={'taskGrid ' + (route.id ? 'hasSelection' : '')}>
      <section className="card taskList">
        <form
          key={JSON.stringify(filters)}
          className="filters"
          onSubmit={(e) => {
            e.preventDefault()
            changeView({ page: 'tasks', ...(Object.fromEntries(new FormData(e.currentTarget)) as RouteState) })
          }}
        >
          <label>
            <span>业务日期</span>
            <input name="day" type="date" defaultValue={filters.day} />
          </label>
          <label>
            <span>任务组</span>
            <input name="group" placeholder="全部任务组" defaultValue={filters.group} />
          </label>
          <label>
            <span>实例状态</span>
            <select name="state" defaultValue={filters.state}>
              <option value="">全部状态</option>
              {states.map((s) => (
                <option key={s}>{s}</option>
              ))}
            </select>
          </label>
          <button aria-label="应用筛选">
            <Search size={17} />
          </button>
          <button type="button" className="textButton" onClick={() => changeView({ page: 'tasks' })}>
            <ListFilter size={15} />
            清空筛选
          </button>
        </form>
        {list.error && <p role="alert">快照已过时 · {list.error.message}</p>}
        <div className="taskRows" key={args.toString()}>
          {data && !data.total && <p className="empty">没有匹配的任务实例</p>}
          {data?.items.map((t) => (
            <button
              className="taskRow"
              key={JSON.stringify(t.key)}
              aria-pressed={
                t.key.task_instance_id === selected?.task_instance_id && t.key.as_of_date === selected?.as_of_date
              }
              onClick={() => openTask(t.key, data.source, back)}
            >
              <strong title={t.key.task_instance_id}>{t.key.task_instance_id}</strong>
              <small>{t.key.as_of_date}</small>
              <small title={t.group}>{t.group || '—'}</small>
              <small>v{t.version}</small>
              <StatusBadge state={t.state} />
            </button>
          ))}
        </div>
        <div className="pagination">
          <h2>任务实例 · {data?.total ?? '—'}</h2>
          <small>
            {showTime(data?.observed_at || '')}　·　帧 {data?.revision ?? '—'}
          </small>
          <button
            aria-label="上一页"
            disabled={!page}
            onClick={() => changeView({ ...back, offset: String(page - 25) })}
          >
            <ChevronLeft size={16} />
          </button>
          <button
            aria-label="下一页"
            disabled={!data || page + 25 >= data.total}
            onClick={() => changeView({ ...back, offset: String(page + 25) })}
          >
            <ChevronRight size={16} />
          </button>
        </div>
      </section>
      {selected && source ? (
        <TaskDetail
          key={JSON.stringify([selected, source])}
          task={selected}
          source={source}
          route={route}
          back={back}
          stale={!!list.error || data?.source !== source}
        />
      ) : (
        <section className="card empty">选择任务查看等待原因和执行记录</section>
      )}
    </div>
  )
}
