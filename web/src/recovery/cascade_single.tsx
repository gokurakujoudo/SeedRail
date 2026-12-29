import React from 'react'
import { showTime, type TaskRecord } from '../desk_client'
import type { CascadeItem, Choice } from './cascade_paths'

function retries(count: number | null | undefined) {
  if (count == null) return '自动重试额度未提供'
  return count === 0 ? '不再自动重试' : '最多再自动重试 ' + count + ' 次'
}

export function SingleImpact({ task, row, choice }: { task: TaskRecord; row: CascadeItem; choice: Choice }) {
  const retained = row.action === 'reuse'
  const bypass = retained && row.bypassed && !choice.paused
  return (
    <section className="singleImpact" aria-label="本项处理结果">
      <strong>已选 1 项 · 仅本业务日</strong>
      {retained ? (
        <p>
          沿用 ID {row.id}，保留已用重试次数。
          {task.retry_at && !bypass && '重试时刻 ' + showTime(task.retry_at) + '。'}
          之后{retries(task.remaining_retries)}。
        </p>
      ) : (
        <p>
          {row.action === 'interrupt' && '先请求中断，确认中断前仍占用原槽位。'}
          新建执行，沿用 v{row.version} 的登记定义。
          {task.normal_retries == null ? '自动重试额度未提供' : '本轮最多自动重试 ' + task.normal_retries + ' 次'}。
          执行 ID 以回执为准。
        </p>
      )}
      <p>
        {choice.paused
          ? '先暂停。恢复时检查时间和依赖，届时可能已过期。'
          : bypass
            ? '继续保留人工放行。'
            : retained
              ? '沿用现有调度进度。'
              : '重新检查启动时间和依赖。'}
        {!bypass && row.deadline && (retained ? '延期只影响这次执行。' : '本轮自动重试也使用本轮的截止。')}
        {retained && '修改将记录为人工干预。'}
        未选下游仍可能启动或过期。
      </p>
    </section>
  )
}
