import React, { useContext, useEffect, useState } from 'react'
import { ChevronLeft, ChevronRight, RefreshCw, Table2, Search } from 'lucide-react'
import { DateRange } from '../date_range'
import { localDate } from '../calendar_values'
import { StatusBadge } from '../desk_labels'
import { changeView, openTask, RouteState, SessionContext, showTime, useSnapshot } from '../desk_client'
import { getItemId, OverviewData, OverviewRow, reasonNames, resolveDates, showClock } from './overview_data'
import { ConnectionImpact, OverviewHealth } from './overview_health'
import { RecoveryList } from './recovery_list'
import './overview_styles.css'

export function SystemOverview({ route }: { route: RouteState }) {
  const session = useContext(SessionContext)
  const [today, setToday] = useState(localDate())
  useEffect(() => {
    const timer = setInterval(() => setToday(localDate()), 1000)
    return () => clearInterval(timer)
  }, [])
  const range = resolveDates(route, today)
  const details = [...session.rights, ...Object.values(session.folders ?? {}).flat()].some((r) =>
    ['audit', 'task_execute', 'one_off_task_execute'].includes(r),
  )
  const resetFilter = !details && !!route.mode && !['state', 'all'].includes(route.mode)
  const mode = resetFilter ? 'all' : route.mode || (details ? 'pending' : 'all')
  const value = mode === 'state' || mode === 'reason' ? route.value || '' : ''
  const folder = route.folder || ''
  const offset = resetFilter ? 0 : Math.max(0, Number(route.offset) || 0)
  const args = new URLSearchParams({ ...range, folder, mode, value, offset: String(offset) })
  const batches = route.tab === 'recoveries' && details
  if (batches) {
    if (route.recovery) args.set('recovery', route.recovery)
    if (route.recovery_offset) args.set('recovery_offset', route.recovery_offset)
  }
  const result = useSnapshot<OverviewData>('overview?' + args, route.source)
  const error = result.error as (Error & { code?: string }) | null
  const data =
    error?.code && !['scheduler_unavailable', 'scheduler_unreachable', 'configuration_unavailable'].includes(error.code)
      ? undefined
      : result.data
  const [panel, switchPanel] = useState('queue')
  const total = data && Object.values(data.states).reduce((a, b) => a + b, 0)
  function applyFilter(update: RouteState) {
    changeView({
      ...route,
      mode,
      value,
      offset: '0',
      selected: '',
      notice: '',
      tab: '',
      recovery: '',
      recovery_offset: '',
      ...update,
    })
    switchPanel('queue')
  }
  function visitWorker(host: string) {
    if (!data || error) return
    const origin = { ...route, page: 'overview', ...range, source: data.source }
    changeView({ page: 'workers', host, source: data.source, overviewBack: new URLSearchParams(origin).toString() })
  }
  function visitRow(row: OverviewRow, grid = false) {
    if (!data || error) return
    const back = new URLSearchParams({ page: 'overview', ...route, selected: getItemId(row) }).toString()
    history.replaceState(history.state, '', '#' + back)
    const dates = mode === 'outside' ? { start: row.key.as_of_date, end: row.key.as_of_date } : range
    openTask(row.key, data.source, {
      ...dates,
      overviewBack: back,
      seenVersion: row.version == null ? '' : String(row.version),
      ...(grid ? { grid: 'anchor', target: row.key.task_instance_id } : {}),
    })
  }
  return (
    <div className="shiftDesk" data-panel={panel}>
      <form
        key={range.start + range.end}
        className="pageTitle shiftToolbar"
        onSubmit={(e) => {
          e.preventDefault()
          applyFilter(Object.fromEntries(new FormData(e.currentTarget)) as RouteState)
        }}
      >
        <h1>系统总览</h1>
        <select aria-label="筛选目录" value={folder} onChange={(e) => applyFilter({ folder: e.target.value })}>
          <option value="">所有可见目录</option>
          {Object.entries(data?.folders ?? {}).map(([id, label]) => (
            <option value={id} key={id}>
              {label}
            </option>
          ))}
        </select>
        <DateRange {...range} />
        <button aria-label="应用日期段">
          <Search size={15} />
        </button>
        <button
          type="button"
          aria-pressed={!route.start}
          title="以今天为中心，前后各 7 个自然日"
          onClick={() => applyFilter({ start: '', end: '' })}
        >
          跟随今天
        </button>
        <small title={data ? data.source + ' · r' + data.revision + ' · ' + showTime(data.observed_at) : ''}>
          {data ? '观测 ' + showClock(data.observed_at) : ''}
        </small>
        <button aria-label="刷新总览" type="button" onClick={() => result.refetch()}>
          <RefreshCw size={15} />
        </button>
      </form>
      {error && (
        <p role="alert">
          {data ? '上次观测已过期，已暂停跳转。' : ''}
          {error.message}
          <ConnectionImpact error={error} />
        </p>
      )}
      {route.notice && <p role="status">所选任务已换版，已按原筛选重新读取总览。</p>}
      {!data && !error && <p role="status">正在读取调度观测…</p>}
      {data && (
        <fieldset disabled={!!error} className="shiftLayout">
          <div className="shiftTabs">
            <button aria-pressed={panel === 'queue'} onClick={() => switchPanel('queue')}>
              实例与告警
            </button>
            <button aria-pressed={panel === 'health'} onClick={() => switchPanel('health')}>
              运行健康
            </button>
          </div>
          <main className="shiftQueue">
            <div className="shiftStates">
              {Object.entries(data.states).map(([name, count]) => (
                <button
                  key={name}
                  aria-label={name + ' ' + count}
                  aria-pressed={!batches && mode === 'state' && value === name}
                  onClick={() => applyFilter({ mode: 'state', value: name })}
                >
                  <StatusBadge state={name} />
                  <b>{count}</b>
                </button>
              ))}
            </div>
            {!!Object.keys(data.reasons).length && (
              <div className="shiftReasons">
                <strong>等待原因</strong>
                {Object.entries(data.reasons).map(([key, count]) => (
                  <button
                    key={key}
                    aria-pressed={!batches && mode === 'reason' && value === key}
                    onClick={() => applyFilter({ mode: 'reason', value: key })}
                  >
                    {reasonNames[key]} <b>{count}</b>
                  </button>
                ))}
              </div>
            )}
            <div className="shiftList">
              <div className="shiftChoices">
                {data.flow && (
                  <button
                    aria-label={'待处理 ' + data.pending}
                    aria-pressed={!batches && mode === 'pending'}
                    onClick={() => applyFilter({ mode: 'pending' })}
                  >
                    待处理 <b>{data.pending}</b>
                  </button>
                )}
                <button aria-pressed={!batches && mode === 'all'} onClick={() => applyFilter({ mode: 'all' })}>
                  全部实例 <b>{total}</b>
                </button>
                {data.flow && (
                  <button
                    aria-pressed={!batches && mode === 'outside'}
                    onClick={() => applyFilter({ mode: 'outside' })}
                  >
                    段外待处理 <b>{data.outside}</b>
                  </button>
                )}
                {!!data.recoveries?.total && (
                  <button aria-pressed={batches} onClick={() => applyFilter({ tab: 'recoveries' })}>
                    级联重跑 <b>{data.recoveries.total}</b>
                  </button>
                )}
                {!batches && (mode === 'state' || mode === 'reason') && (
                  <strong>
                    {reasonNames[value] || value} · {data.total}
                  </strong>
                )}
              </div>
              {batches && data.recoveries ? (
                <RecoveryList source={data.source} page={data.recoveries} route={route} />
              ) : (
                <>
                  <div className="shiftScroll">
                    <table>
                      <thead>
                        <tr>
                          <th>任务实例</th>
                          <th>业务日</th>
                          <th>最新状态</th>
                          {data.flow && (
                            <>
                              <th>状态更新</th>
                              <th>待处理原因</th>
                              <th>首次发现</th>
                              <th>等待原因</th>
                            </>
                          )}
                          <th>查看</th>
                        </tr>
                      </thead>
                      <tbody>
                        {data.items.map((item) => (
                          <tr key={getItemId(item)} className={route.selected === getItemId(item) ? 'isSelected' : ''}>
                            <td>
                              <button onClick={() => visitRow(item)}>{item.key.task_instance_id}</button>
                            </td>
                            <td>{item.key.as_of_date}</td>
                            <td>
                              <StatusBadge state={item.state} />
                            </td>
                            {data.flow && (
                              <>
                                <td>{item.state_changed_at ? showTime(item.state_changed_at) : '—'}</td>
                                <td>
                                  {item.incident ? (
                                    <span className="isLate">
                                      {item.incident} × {item.occurrences}
                                    </span>
                                  ) : (
                                    '—'
                                  )}
                                </td>
                                <td>{item.first ? showTime(item.first) : '—'}</td>
                                <td>{reasonNames[item.reason || ''] || '—'}</td>
                              </>
                            )}
                            <td>
                              <button
                                aria-label={'依赖 Grid ' + item.key.task_instance_id}
                                onClick={() => visitRow(item, true)}
                              >
                                <Table2 size={14} />
                              </button>
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                    {!data.items.length && (
                      <p className="shiftEmpty">
                        {data.total ? '列表已更新，请返回前一页。' : '所选范围没有符合条件的实例'}
                      </p>
                    )}
                  </div>
                  <footer>
                    <small>
                      {data.total
                        ? Math.min(offset + 1, data.total) +
                          '–' +
                          Math.min(offset + 50, data.total) +
                          ' / ' +
                          data.total
                        : '0 条'}
                    </small>
                    <button
                      aria-label="上一页"
                      disabled={!offset}
                      onClick={() => applyFilter({ offset: String(Math.max(0, offset - 50)) })}
                    >
                      <ChevronLeft size={14} />
                    </button>
                    <button
                      aria-label="下一页"
                      disabled={offset + 50 >= data.total}
                      onClick={() => applyFilter({ offset: String(offset + 50) })}
                    >
                      <ChevronRight size={14} />
                    </button>
                  </footer>
                </>
              )}
            </div>
          </main>
          <OverviewHealth data={data} goToWorker={visitWorker} />
        </fieldset>
      )}
    </div>
  )
}
