import React, { useState } from 'react'
import { ChevronLeft, ChevronRight, FilterX, Search } from 'lucide-react'
import { isTransient } from './desk_access'
import { changeView, RouteState, SessionContext, showTime, useSnapshot, ViewPage } from './desk_client'
import { DateRange } from './date_range'
import { TaskTree, type InstanceRow } from './task_tree'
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
  'ManuallySucceeded',
  'Interrupted',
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
  const [generation, setGeneration] = useState(0)
  const filters = { start: route.start || '', end: route.end || '', group: route.group || '', state: route.state || '' }
  const page = Math.max(0, Number(route.offset) || 0)
  const args = new URLSearchParams({ tree: 'true', limit: '25', offset: String(page) })
  if (filters.start) args.set('start', filters.start)
  if (filters.end) args.set('end', filters.end)
  if (filters.group) args.set('group', filters.group)
  if (filters.state) args.set('state', filters.state)
  const list = useSnapshot<ViewPage<InstanceRow> & { group_total: number }>('instances?' + args)
  const data = list.error && !isTransient(list.error) ? undefined : list.data
  const back = { ...filters, page: 'tasks', offset: String(page) }
  const access = React.useContext(SessionContext).access
  const first = access?.snapshot().refused.tasks || access?.requireSelection ? undefined : data?.items[0]
  const selected = route.id ? { task_instance_id: route.id, as_of_date: route.date } : first?.key
  const source = route.source || data?.source
  return (
    <div className={'taskGrid ' + (route.id ? 'hasSelection' : '')}>
      <section className="card taskList">
        <form
          key={JSON.stringify([filters, generation])}
          className="filters"
          onSubmit={(e) => {
            e.preventDefault()
            changeView({ page: 'tasks', ...(Object.fromEntries(new FormData(e.currentTarget)) as RouteState) })
          }}
        >
          <DateRange start={filters.start} end={filters.end} />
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
          <button aria-label="应用筛选" title="应用筛选">
            <Search size={17} />
          </button>
          <button
            type="button"
            aria-label="清空筛选"
            title="清空筛选"
            onClick={() => {
              setGeneration((n) => n + 1)
              changeView({ page: 'tasks' })
            }}
          >
            <FilterX size={16} />
          </button>
        </form>
        {list.error && <p role="alert">快照已过时 · {list.error.message}</p>}
        {data && (
          <TaskTree
            key={args.toString() + data.source}
            items={data.items}
            selected={selected}
            source={data.source}
            back={back}
          />
        )}
        <div className="pagination">
          <h2>任务实例 · {data?.total ?? '—'}</h2>
          <small>
            {showTime(data?.observed_at || '')}　·　帧 {data?.revision ?? '—'}
          </small>
          {data && (page > 0 || data.group_total > 25) && (
            <>
              <button
                aria-label="上一页"
                title="前 25 组"
                disabled={!page}
                onClick={() => changeView({ ...back, offset: String(page - 25) })}
              >
                <ChevronLeft size={16} />
              </button>
              <button
                aria-label="下一页"
                title="后 25 组"
                disabled={page + 25 >= data.group_total}
                onClick={() => changeView({ ...back, offset: String(page + 25) })}
              >
                <ChevronRight size={16} />
              </button>
            </>
          )}
        </div>
      </section>
      {selected && source ? (
        <TaskDetail
          key={JSON.stringify([selected, source])}
          task={selected}
          source={source}
          route={route}
          back={back}
          stale={(!!list.error && !isTransient(list.error)) || data?.source !== source}
        />
      ) : (
        <section className="card empty">选择任务查看等待原因和执行记录</section>
      )}
    </div>
  )
}
