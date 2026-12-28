import React from 'react'
import {
  changeView,
  executionTitle,
  openTask,
  showExecution,
  showText,
  type ExecutionFact,
  type TaskKey,
} from './desk_client'
import type { RepairObservation } from './task_records'

export type RepairSource = ExecutionFact & { key: TaskKey }

export function RepairWarning({ repair }: { repair: RepairObservation }) {
  const waiting = ['Initialized', 'WaitDependency', 'WaitTime', 'Ready'].includes(repair.state)
  return (
    <aside className="notice">
      原任务 · {repair.state} ·{' '}
      {waiting
        ? '仍可能派发。若在等重试，请先暂停并重新核对，避免重复写入。'
        : repair.state === 'Paused'
          ? '已暂停，恢复后可再次派发。'
          : '当前执行已结束。'}
      临时任务不改变原任务状态，成功后需返回原任务核对业务结果。
    </aside>
  )
}

export function RepairLinks({ run, source, disabled }: { run: ExecutionFact; source: string; disabled: boolean }) {
  const temporary = run.version_origin === 'temporary'
  return (
    <>
      {run.repair && (
        <div className="line">
          <button
            disabled={disabled || run.repair_blocked}
            onClick={() => changeView({ page: 'new', source, repair: String(run.execution_id) })}
          >
            以此创建临时任务
          </button>
          {run.repair_blocked && <small>{showText('repair_in_flight')}</small>}
        </div>
      )}
      {run.repair_links?.map((link) => (
        <button
          className="upstream"
          key={link.execution_id}
          disabled={disabled}
          title={executionTitle(link.execution_id)}
          onClick={() => openTask(link.key, source, {}, link.execution_id)}
        >
          {temporary ? '返回原任务' : '关联临时任务'} · {link.key.task_instance_id} · {link.key.as_of_date} · v
          {link.version} {showExecution(link.execution_number)} · {link.state}
        </button>
      ))}
      {temporary && !!run.repair_links?.length && run.state === 'Success' && (
        <p className="notice">请核对输出和原任务的最新执行。确认已修复后，在原任务填写说明并单独确认成功。</p>
      )}
    </>
  )
}
