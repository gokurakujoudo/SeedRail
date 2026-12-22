import React, { useContext, useState, useEffect } from 'react'
import { ArrowLeft, ArrowUpRight, History } from 'lucide-react'
import {
  canAccess,
  changeView,
  ExecutionFact,
  FeedNode,
  InputFact,
  openTask,
  RouteState,
  SessionContext,
  showText,
  showTime,
  TaskKey,
  TaskRecord,
  useSnapshot,
  ViewPage,
} from './desk_client'
import { StatusBadge } from './desk_labels'
import { ControlPanel, ExecutionLog } from './execution_panel'

function DependencyList({
  node,
  evidence,
  follow,
}: {
  node: FeedNode
  evidence: InputFact[]
  follow: (k: TaskKey) => void
}) {
  if (node.target) {
    const key = node.target
    const fact = evidence.find((e) => e.key.task_instance_id === key.task_instance_id && e.key.as_of_date === key.as_of_date)
    return (
      <button className="upstream" onClick={() => follow(key)}>
        <ArrowUpRight size={15} />
        {key.task_instance_id} · {key.as_of_date} · 要求 {node.required || 'Success / Skipped'}{' '}
        {fact ? ' · ' + (fact.state || '未登记') : ''}
      </button>
    )
  }
  return (
    <div className="tree">
      {node.rule} {node.n}
      {node.children!.map((n, i) => (
        <DependencyList key={i} node={n} evidence={evidence} follow={follow} />
      ))}
    </div>
  )
}

export function TaskDetail({
  task,
  route,
  source,
  back,
  stale,
}: {
  task: TaskKey
  route: RouteState
  source: string
  back: RouteState
  stale: boolean
}) {
  const session = useContext(SessionContext)
  const args = new URLSearchParams(task)
  const current = useSnapshot<TaskRecord>('instances/detail?' + args, source)
  const historyView = useSnapshot<ViewPage<ExecutionFact>>('executions?' + args, source)
  const t = current.data
  const [pinned, setPinned] = useState(0)
  const runs = historyView.data?.items
  useEffect(() => {
    if (!pinned && runs?.length) setPinned(runs.at(-1)!.execution_id)
  }, [runs, pinned])
  const run = runs?.find((e) => e.execution_id === Number(route.run || pinned))
  const error = current.error || historyView.error
  const missing = t?.decision?.evidence.filter((fact) => !fact.state) || []
  const follow = (key: TaskKey) => openTask(key, source, back)
  return (
    <section className="card detail">
      {route.id && (
        <button className="textButton" onClick={() => changeView(back)}>
          <ArrowLeft size={16} />
          返回列表
        </button>
      )}
      {error && <p role="alert">数据未更新 · {error.message}</p>}
      {t && (
        <>
          <div className="line">
            <h2>{task.task_instance_id}</h2>
            <StatusBadge state={t.state} />
          </div>
          <p className="muted">
            {task.as_of_date}　·　v{t.version}　·　{t.owner ? '临时任务 / ' + t.owner : t.group}
          </p>
          <div className="facts">
            <div>
              活动执行<strong>{t.active_id ? '#' + t.active_id : '—'}</strong>
            </div>
            <div>
              最近执行<strong>#{t.latest_id}</strong>
            </div>
            <div>
              最佳结果
              <strong>
                {t.best_result
                  ? t.best_result.state +
                    ' · v' +
                    t.best_result.task_instance_version +
                    (t.best_result.execution_id ? ' #' + t.best_result.execution_id : '')
                  : '—'}
              </strong>
            </div>
          </div>
          <div className="notice">
            <b>
              {t.state === 'WaitDependency' && missing.length ? '等待上游登记' : showText(t.reason)}
              {t.state === 'WaitDependency' && t.decision && ' · ' + t.decision.verdict}
            </b>
            {t.workers.map((w) => (
              <p key={w.name}>
                {w.name} · {showText(w.reason)} · 可用 {w.available}
              </p>
            ))}
            {(t.not_before || t.retry_at || t.deadline) && (
              <p>
                最早 {showTime(t.not_before)}　重试 {showTime(t.retry_at)}　截止 {showTime(t.deadline)}
              </p>
            )}
            {t.dependencies && (
              <>
                <h3>候选上游</h3>
                <DependencyList node={t.dependencies} evidence={t.decision?.evidence || []} follow={follow} />
              </>
            )}
          </div>
          <ControlPanel task={t} disabled={!!error || stale || !runs} stopping={!!runs?.some((e) => e.stop_pending)} />
          <div className="line">
            <h3>
              <History size={16} /> 执行历史
            </h3>
            {run && run.execution_id !== t.latest_id && <small>已有新执行 #{t.latest_id}，当前视图保持不变</small>}
          </div>
          <div className="buttons runs">
            {runs?.map((e) => (
              <button
                key={e.execution_id}
                aria-pressed={run === e}
                onClick={() =>
                  changeView({
                    ...back,
                    id: task.task_instance_id,
                    date: task.as_of_date,
                    source,
                    run: String(e.execution_id),
                  })
                }
              >
                #{e.execution_id} · v{e.version}　{e.state}
              </button>
            ))}
          </div>
          {run && (
            <>
              <p>
                Worker　{run.worker || '—'}　·　退出码 {run.exit_code ?? '—'}　{run.reason}
              </p>
              <p>
                开始 {showTime(run.started_at)}　结束 {showTime(run.finished_at)}
              </p>
              {run.assignments.length > 0 && (
                <p>派发记录　{run.assignments.map((a) => a.dispatch_seq + ' / ' + a.worker).join(' → ')}</p>
              )}
              {run.inputs.length > 0 && (
                <>
                  <h3>首次放行证据</h3>
                  {run.inputs.map((e, i) => (
                    <button key={i} className="upstream" onClick={() => follow(e.key)}>
                      {e.key.task_instance_id} · {e.key.as_of_date} · {e.state} {e.execution_id ? '#' + e.execution_id : ''}
                    </button>
                  ))}
                </>
              )}
              {canAccess(session, 'logs') && !error && !stale ? (
                <ExecutionLog key={run.execution_id} id={run.execution_id} source={source} />
              ) : (
                <small>日志不可用或未授权</small>
              )}
            </>
          )}
        </>
      )}
    </section>
  )
}
