import React, { useContext, useEffect, useRef, useState } from 'react'
import { ArrowLeft, ArrowUpRight, Server, Square } from 'lucide-react'
import { StatusBadge } from './desk_labels'
import {
  type DeskReceipt,
  type TaskKey,
  type ViewPage,
  type WorkerRecord,
  SessionContext,
  changeView,
  readRoute,
  sendRequest,
  openTask,
  showOutcome,
  showTime,
  useSnapshot,
} from './desk_client'
import './worker_activity.css'

type DispatchRow = {
  key: TaskKey
  execution_id?: number
  execution_number?: number
  version: number
  dispatch_seq: number
  state: string
  can_open: boolean
  can_stop: boolean
  stopping: boolean
  dispatched_at: string
  started_at: string
  finished_at: string
}
type Activity = ViewPage<WorkerRecord> & { limited: boolean; current: DispatchRow[]; history: DispatchRow[] }

function stopMessage(reply: DeskReceipt) {
  if (reply.status === 'stopping') return '已请求停止，等待 Worker 确认进程树结束。'
  if (reply.status === 'accepted') return '已受理停止请求。'
  if (reply.status !== 'rejected') return '结果待核实，请在我的请求中查询。'
  const reason = reply.reason
  if (reason.includes('reassigned')) return '未执行，原派发已改派。'
  if (reason.includes('ended')) return '未执行，原执行已结束。'
  if (reason.includes('version')) return '未执行，任务正在换版或已经换版。'
  if (reason.includes('already stopping')) return '未执行，已在等待停止。'
  return '未执行，' + reason
}

function StopProgress({ receipt }: { receipt: DeskReceipt }) {
  const [done, finish] = useState(false)
  const { data, error } = useSnapshot<DeskReceipt>(
    'operations/' + encodeURIComponent(receipt.request_id),
    receipt.source,
    4000,
    !done,
  )
  const execution = data?.execution
  const ended = execution?.execution_id === receipt.execution_id && !!execution?.finished_at
  useEffect(() => {
    if (ended) finish(true)
  }, [ended])
  if (error) return <p role="alert">{error.message}</p>
  return <p role="status">{ended ? '原执行已结束 · ' + showOutcome(execution!) : stopMessage(receipt)}</p>
}

export function WorkerList() {
  const session = useContext(SessionContext)
  const [origin] = useState(readRoute)
  const back = new URLSearchParams(origin.overviewBack)
  const [name, select] = useState(() => origin.host || ''),
    [offset, page] = useState(0)
  const [notice, report] = useState<string | DeskReceipt>(''),
    [busy, lock] = useState(false)
  const submitting = useRef(false)
  const [request, identify] = useState('')
  const stoppingId = typeof notice === 'object' ? notice.execution_id : undefined
  const path = name ? 'workers?' + new URLSearchParams({ name, offset: String(offset) }) : 'workers'
  const { data, error, refetch } = useSnapshot<Activity>(path, origin.source)
  const selected = data?.items.find((node) => node.name === name)
  function openNode(value: string) {
    select(value)
    page(0)
    report('')
    identify('')
  }
  async function stopTask(row: DispatchRow, source: string) {
    if (
      busy ||
      submitting.current ||
      !row.execution_id ||
      row.execution_id === stoppingId ||
      !row.can_stop ||
      row.stopping ||
      session.access?.awaiting(row.key)
    )
      return
    if (
      !confirm(
        '停止 ' +
          name +
          ' 上的 ' +
          row.key.task_instance_id +
          ' · ' +
          row.key.as_of_date +
          ' · v' +
          row.version +
          ' #' +
          row.execution_number +
          ' · ID ' +
          row.execution_id +
          ' · 派发序号 ' +
          row.dispatch_seq +
          ' 及其所有子进程？',
      )
    )
      return
    submitting.current = true
    lock(true)
    const id = crypto.randomUUID()
    identify(id)
    try {
      const result = await sendRequest<DeskReceipt>('operations', session, {
        key: row.key,
        expected_source: source,
        expected_version: row.version,
        action: 'cancel',
        request_id: id,
        guarded_binding: { worker: name, execution_id: row.execution_id, dispatch_seq: row.dispatch_seq },
      })
      report(result.status === 'stopping' && result.request_id ? result : stopMessage(result))
    } catch (e) {
      report((e as Error).message)
    } finally {
      await refetch()
      submitting.current = false
      lock(false)
    }
  }
  function table(rows: DispatchRow[], source: string, live: boolean) {
    return (
      <table className="workerRows">
        <thead>
          <tr>
            <th>任务实例</th>
            <th>业务日</th>
            <th>版本 / 执行</th>
            <th>状态</th>
            <th>派发</th>
            <th>开始</th>
            {!live && <th>结束</th>}
            <th>操作</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((row, i) => (
            <tr key={row.execution_id ? JSON.stringify([source, name, row.execution_id, row.dispatch_seq]) : i}>
              <td>{row.key.task_instance_id}</td>
              <td>{row.key.as_of_date}</td>
              <td>
                v{row.version} {row.execution_number && ' · #' + row.execution_number}
              </td>
              <td>
                {row.state === 'reassigned' ? (
                  '未受理，已改派'
                ) : row.state === 'unaccepted' ? (
                  '未受理'
                ) : row.stopping ? (
                  '等待停止确认'
                ) : (
                  <StatusBadge state={row.state} />
                )}
              </td>
              <td>{showTime(row.dispatched_at)}</td>
              <td>{showTime(row.started_at)}</td>
              {!live && <td>{showTime(row.finished_at)}</td>}
              <td>
                {row.can_open && (
                  <button
                    className="textButton"
                    aria-label={
                      '查看 ' + row.key.task_instance_id + (row.execution_number ? ' #' + row.execution_number : '')
                    }
                    onClick={() => openTask(row.key, source, {}, row.execution_id)}
                  >
                    <ArrowUpRight size={14} />
                    {row.state === 'reassigned' ? '改派后执行' : '详情'}
                  </button>
                )}
                {live && row.can_stop && (
                  <button
                    disabled={
                      busy ||
                      row.stopping ||
                      !row.execution_id ||
                      row.execution_id === stoppingId ||
                      !!session.access?.awaiting(row.key)
                    }
                    onClick={() => stopTask(row, source)}
                  >
                    <Square size={12} />
                    停止执行
                  </button>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    )
  }
  return (
    <section className="card nodeActivity">
      <div className="cardTitle">
        {back.get('page') === 'overview' && (
          <button disabled={busy} onClick={() => changeView(Object.fromEntries(back))}>
            返回总览
          </button>
        )}
        {name && (
          <button disabled={busy} onClick={() => openNode('')}>
            <ArrowLeft size={14} />
            返回节点
          </button>
        )}
        <h2>{name || '执行节点'}</h2>
        <small>最近观测　{showTime(data?.observed_at || '')}　·　每 4 秒同步</small>
      </div>
      {error && <p role="alert">{error.message}</p>}
      {notice &&
        (typeof notice === 'string' ? (
          <p role="status">{notice}</p>
        ) : (
          !error && notice.source === data?.source && <StopProgress key={notice.request_id} receipt={notice} />
        ))}
      {request && !busy && !error && (
        <button className="textButton" onClick={() => changeView({ page: 'requests', request })}>
          核对回执 · {request}
        </button>
      )}
      {data && (!error || error.message.startsWith('连接中断')) && (
        <>
          {!data.items.length && <p className="empty">{data.limited ? '暂无可见节点' : '尚未配置 Worker'}</p>}
          {(name ? (selected ? [selected] : []) : data.items).map((w) => (
            <article className="worker" key={w.name}>
              <div>
                <h3>
                  {!name && (
                    <button className="textButton" aria-label={'查看 ' + w.name} onClick={() => openNode(w.name)}>
                      <Server size={15} />
                      {w.name}
                    </button>
                  )}{' '}
                  {!data.limited && <StatusBadge state={w.reason} />}
                </h3>
                <p>
                  {w.connected ? '已连接' : '已断开'}　{!data.limited && (w.tags.join(' · ') || '无标签')}
                </p>
                <p>心跳　{showTime(w.heartbeat)}</p>
                {w.blocked_reason && <p role="alert">{w.blocked_reason}</p>}
              </div>
              {!data.limited && (
                <div className="numbers">
                  {['总容量', '实际占用', '已预约', '可新派'].map((t, i) => (
                    <div key={t}>
                      {t}
                      <strong>{[w.capacity, w.occupied, w.reserved, w.available][i] ?? '—'}</strong>
                    </div>
                  ))}
                </div>
              )}
            </article>
          ))}
          {!error && name && selected && (
            <>
              <h3>当前派发 · {data.current.length}</h3>
              {data.current.length ? table(data.current, data.source, true) : <p>当前没有可见执行</p>}
              <div className="line">
                <h3>派发历史 · {data.total}</h3>
                <button disabled={!offset} onClick={() => page(offset - 50)}>
                  上一页
                </button>
                <button disabled={offset + 50 >= data.total} onClick={() => page(offset + 50)}>
                  下一页
                </button>
              </div>
              {table(data.history, data.source, false)}
            </>
          )}
        </>
      )}
    </section>
  )
}
