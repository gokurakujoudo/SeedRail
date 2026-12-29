import React from 'react'
import { showTime, type ExecutionFact } from './desk_client'
import { ExecutionLog } from './execution_panel'

const reasons: Record<string, string> = {
  expired: '已过最晚启动时间，Worker 未启动命令',
  timeout: '超过运行时限，进程树已停止',
  lost: 'Worker 异常退出或执行进程丢失，已确认进程树停止',
  launch: '命令启动失败',
  logs: '日志写入失败，进程树已停止',
  supersede: '新版本覆盖，原执行已停止',
  interrupt: 'Worker 已确认中断',
  cancel: 'Worker 已确认取消',
}
const actions: Record<string, string> = { mark_as_ready: '人工直接放行', force_rerun: '人工强制重跑' }

export function ExecutionOutcome({ run }: { run: ExecutionFact }) {
  const reason = reasons[run.reason] || (run.state === 'Overdue' ? '已过最晚启动时间' : '')
  return (
    <>
      <p>
        Worker　{run.worker || '—'}　·　退出码 {run.exit_code ?? '—'}
        {run.dispatch_priority != null && '　·　本次优先级 ' + run.dispatch_priority}
        {run.manual_action && '　·　' + actions[run.manual_action]}
      </p>
      {!!run.corrections?.length && (
        <div className="notice">
          <b>
            原始结果 {run.outcome ?? '未执行'} · 当前 {run.state}
          </b>
          {run.corrections.map((item, i) => (
            <p key={i}>
              {showTime(item.at)}　{item.principal}　{item.previous} → {item.state}　{item.reason}
            </p>
          ))}
        </div>
      )}
      {reason && <p title={run.reason || run.state}>{reason}</p>}
    </>
  )
}

export function DispatchSummary({ run }: { run: ExecutionFact }) {
  return (
    <>
      <p>
        开始 {showTime(run.started_at)}　结束 {showTime(run.finished_at)}
      </p>
      {run.assignments.length > 0 && (
        <p>派发记录　{run.assignments.map((a) => a.dispatch_seq + ' / ' + a.worker).join(' → ')}</p>
      )}
      {!run.inputs.length && !run.restricted && (
        <small>
          {!run.assignments.length
            ? '尚未派发'
            : run.manual_action
              ? '人工绕过依赖'
              : run.definition && !run.definition.depends
                ? '无依赖'
                : '未采用依赖'}
        </small>
      )}
    </>
  )
}

export function ExecutionOutput({ run, source }: { run: ExecutionFact; source: string }) {
  if (!run.worker) {
    // Withdrawing a refused assignment clears its binding, but not its dispatch history.
    if (run.assignments.length) return <p className="muted">已派发，未受理 · 暂无命令日志</p>
    return <p className="muted">{run.finished_at ? '未派发，没有命令日志' : '派发后可查看命令日志'}</p>
  }
  return <ExecutionLog key={run.execution_id} id={run.execution_id} source={source} />
}
