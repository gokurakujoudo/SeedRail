import { DateControl } from './date_control'
import React, { useContext, useState } from 'react'
import { ChevronLeft, ChevronRight } from 'lucide-react'
import {
  actions,
  canAccess,
  changeView,
  DeskEvent,
  executionTitle,
  showExecution,
  showOutcome,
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
      {r && !result.error && (
        <>
          <p>
            原回执　
            <StatusBadge state={r.status} />　{r.reason}
          </p>
          {r.processed_at && (
            <p>
              处理于 {showTime(r.processed_at)}　
              {r.expected_version != null && r.version !== r.expected_version && 'v' + r.expected_version + ' → '}
              {r.version != null && 'v' + r.version}　{r.previous_state && r.previous_state + ' → '}
              {r.state}
            </p>
          )}
          {r.priority != null && (
            <p>
              派发优先级　
              {r.previous_priority != null && r.previous_priority !== r.priority && r.previous_priority + ' → '}
              {r.priority}　剩余自动重试 {r.remaining_retries}
            </p>
          )}
          {r.execution && (
            <p title={executionTitle(r.execution_id)}>
              执行 {showExecution(r.execution.execution_number)}　{showOutcome(r.execution)}　{r.execution.worker}　
              {r.execution.reason}
            </p>
          )}
          {r.status === 'confirmation_required' && r.can_reconfirm && !result.error && (
            <button disabled={busy} onClick={confirmAgain}>
              确认重新发送原请求
            </button>
          )}
          {r.key && r.execution_id && canAccess(session, 'view') && (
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
        {Object.entries(filters).map(([k, t]) =>
          k === 'as_of_date' ? (
            <DateControl key={k} name={k} value={route[k]} title={t} />
          ) : (
            <label key={k}>
              {t}
              <input name={k} type="text" defaultValue={route[k]} />
            </label>
          ),
        )}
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
