import React, { useContext, useState } from 'react'
import { ChevronLeft, ChevronRight } from 'lucide-react'
import {
  actions,
  canAccess,
  changeView,
  DeskEvent,
  executionTitle,
  showExecution,
  DeskReceipt,
  openTask,
  RouteState,
  sendRequest,
  SessionContext,
  showText,
  showTime,
  useSnapshot,
  ViewPage,
} from './desk_client'
import { StatusBadge } from './desk_labels'

export function RequestList({ route }: { route: RouteState }) {
  const records = useSnapshot<ViewPage<DeskReceipt>>('operations')
  return (
    <section className="card">
      <div className="cardTitle">
        <h2>最近提交与待处理请求</h2>
      </div>
      {route.request && <ReceiptDetail key={route.request} id={route.request} />}
      {records.error && <p role="alert">{records.error.message}</p>}
      {records.data && !records.data.items.length && <p className="empty">尚未提交请求</p>}
      {records.data?.items.map((r) => (
        <button
          className="dataRow"
          key={r.request_id}
          onClick={() => changeView({ page: 'requests', request: r.request_id })}
        >
          <div>
            <strong title={r.key.task_instance_id}>{r.key.task_instance_id}</strong>
            <small title={r.request_id}>
              {r.key.as_of_date}　{r.request_id}
            </small>
          </div>
          {actions[r.action]}
          <StatusBadge state={r.status} />
          <ChevronRight size={16} />
        </button>
      ))}
    </section>
  )
}

export function ReceiptDetail({ id }: { id: string }) {
  const session = useContext(SessionContext)
  const result = useSnapshot<DeskReceipt>('operations/' + encodeURIComponent(id), undefined, 2500)
  const [error, setError] = useState(''),
    [busy, setBusy] = useState(false)
  async function confirmAgain() {
    setBusy(true)
    setError('')
    try {
      await sendRequest('operations/' + encodeURIComponent(id) + '/reconfirm', session, {})
      await result.refetch()
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setBusy(false)
    }
  }
  const r = result.data
  return (
    <article className="notice">
      <strong>请求　{id}</strong>
      {(error || result.error) && <p role="alert">{error || result.error?.message}</p>}
      {r && (
        <>
          <p>
            原回执　
            <StatusBadge state={r.status} />　{r.reason}
          </p>
          {r.priority != null && (
            <p>
              派发优先级　
              {r.previous_priority != null && r.previous_priority !== r.priority && r.previous_priority + ' → '}
              {r.priority}　剩余自动重试 {r.remaining_retries}
            </p>
          )}
          {r.execution && (
            <p title={executionTitle(r.execution_id)}>
              执行 {showExecution(r.execution.execution_number)}　{r.execution.state}
            </p>
          )}
          {r.status === 'confirmation_required' && r.can_reconfirm && !result.error && (
            <button disabled={busy} onClick={confirmAgain}>
              确认重新发送原请求
            </button>
          )}
          {r.key && canAccess(session, 'view') && (
            <button onClick={() => openTask(r.key, r.source, {}, r.execution_id)}>查看实例</button>
          )}
        </>
      )}
    </article>
  )
}

export function AuditTrail({ route }: { route: RouteState }) {
  const params = new URLSearchParams(route)
  params.delete('page')
  const { data, error } = useSnapshot<ViewPage<DeskEvent>>('audit?' + params)
  const filters: RouteState = {
    principal: '用户',
    request_id: '请求 ID',
    task_instance_id: '任务 ID',
    as_of_date: '业务日期',
    execution_number: '执行序号',
  }
  return (
    <section className="card">
      <form
        className="filters"
        key={params.toString()}
        onSubmit={(e) => {
          e.preventDefault()
          changeView({
            page: 'audit',
            ...(Object.fromEntries([...new FormData(e.currentTarget)].filter(([, v]) => v)) as RouteState),
          })
        }}
      >
        {Object.entries(filters).map(([k, t]) => (
          <label key={k}>
            {t}
            <input name={k} type={k === 'as_of_date' ? 'date' : 'text'} defaultValue={route[k]} />
          </label>
        ))}
        <button>筛选</button>
      </form>
      {error && <p role="alert">{error.message}</p>}
      {data?.items.map((r) => (
        <details key={r.seq}>
          <summary>
            {showTime(r.at)}　{r.principal || '未认证'}　{actions[r.operation] || r.operation}　{showText(r.result)}
          </summary>
          <p>
            {r.task_instance_id}　{r.as_of_date}　
            <span title={executionTitle(r.execution_id)}>执行 {showExecution(r.execution_number)}</span>　{r.request_id}
          </p>
          <pre>{r.context}</pre>
        </details>
      ))}
      {data && !data.items.length && <p className="empty">未找到匹配记录</p>}
      <div className="buttons pad">
        {route.before && (
          <button onClick={() => history.back()}>
            <ChevronLeft size={16} />
            上一页
          </button>
        )}
        {data?.items.length === 100 && (
          <button onClick={() => changeView({ ...route, before: String(data.items.at(-1)!.seq) })}>下一页</button>
        )}
      </div>
    </section>
  )
}
