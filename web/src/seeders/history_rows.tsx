import React from 'react'
import { GitCompareArrows } from 'lucide-react'
import { showTime } from '../desk_client'
import { StatusBadge } from '../desk_labels'
import { captions, rowLabel, type Entry } from './history_impact'
import type { ProposedTask } from './history_definition'
import './history_cards.css'

const reasons = new Map([
  ['This business date has no registration for the task.', '该日尚未登记'],
  ['A continuation already exists for this group and date.', '该组当日已有接续'],
  ['The existing task belongs to a different group or folder.', '原任务属于其他组或目录'],
  ['The current execution is paused.', '当前执行已暂停'],
  ['An operator has intervened on this task.', '已有人工操作'],
  ['This task has a previous attempt or dispatch.', '曾尝试执行或派发'],
  ['An earlier version has a recorded result.', '旧版本已有结果'],
  ['The waiting definition is unchanged.', '等待中的定义未变'],
  ['The first wait has no dispatch or operator intervention.', '首次等待，无派发或人工操作'],
  ['The proposed deadline precedes the earliest allowed start.', '拟登记窗口无效'],
])
function why(row: ProposedTask) {
  if (!row.after) return '模板已移除该任务'
  if (row.reason?.startsWith('The latest execution closed as ')) return '最近执行已结束'
  return reasons.get(row.reason) ?? row.reason
}
function phase(row: ProposedTask) {
  if (row.version == null) return ''
  if (row.requires_worker_stop) return '仍有在途派发'
  if (row.latest_ever_dispatched == null) return '派发记录未知'
  return row.latest_ever_dispatched ? '曾派发，当前无在途派发' : '未派发'
}
type Props = {
  entries: Entry[]
  focus?: ProposedTask
  disabled: boolean
  pick: (row: ProposedTask, chosen: boolean) => void
  inspect: (row: ProposedTask, button: HTMLButtonElement) => void
}

export function HistoryRows({ entries, focus, disabled, pick, inspect }: Props) {
  return (
    <div className="historyTable" tabIndex={0} role="region" aria-label="任务处理明细">
      <table>
        <thead>
          <tr>
            <th>本次处理</th>
            <th>任务实例</th>
            <th>业务日</th>
            <th>定义</th>
            <th>当前版本</th>
            <th>当前状态</th>
            <th>最新执行 · 原始结果</th>
            <th>处理原因</th>
            <th>拟登记最晚启动</th>
            <th>状态更新时间</th>
          </tr>
        </thead>
        <tbody>
          {entries.map(({ row, action, stop, expired }) => (
            <tr key={row.key} data-key={row.key} aria-selected={focus === row} tabIndex={-1}>
              <td>
                {row.decision !== 'choose' ? (
                  <b>{captions[action]}</b>
                ) : (
                  <div className="line">
                    <label>
                      <input
                        type="checkbox"
                        aria-label={'换版 ' + rowLabel(row)}
                        checked={action === 'manual'}
                        disabled={disabled}
                        onChange={(e) => pick(row, e.target.checked)}
                      />
                      {action === 'manual' ? '换版重跑' : captions[action]}
                    </label>
                    {action === 'pending' && (
                      <button disabled={disabled} onClick={() => pick(row, false)}>
                        保留
                      </button>
                    )}
                  </div>
                )}
                {stop && <small className="historyRisk">待停止确认</small>}
                {expired && <small className="historyRisk">预计过期</small>}
              </td>
              <td>{row.task}</td>
              <td>{row.day}</td>
              <td>
                {!row.after && <span>旧键保留</span>}
                {(row.after || row.before) && (
                  <button
                    className="textButton"
                    disabled={disabled}
                    aria-expanded={focus === row}
                    onClick={(event) => inspect(row, event.currentTarget)}
                  >
                    <GitCompareArrows size={14} />
                    {!row.after
                      ? '查看原登记'
                      : !row.before
                        ? '查看拟登记 v0'
                        : row.before.restricted || row.after.restricted
                          ? '比较可见项'
                          : row.same
                            ? '相同'
                            : '比较版本'}
                  </button>
                )}
                {!row.after && row.downstream.length > 0 && <small>仍被引用 · {row.downstream.join('、')}</small>}
              </td>
              <td data-title="当前版本">{row.version == null ? '—' : 'v' + row.version}</td>
              <td data-title="当前状态">{row.state ? <StatusBadge state={row.state} /> : '未登记'}</td>
              <td data-title="最近执行与结果">
                {row.latest_execution_id != null
                  ? 'ID ' + row.latest_execution_id + ' · #' + row.execution_number + ' · ' + (row.outcome || '—')
                  : '—'}
                <small>{phase(row)}</small>
              </td>
              <td data-title="处理原因">{why(row)}</td>
              <td data-title="拟登记最晚启动">
                {showTime(row.after?.deadline ?? '')}
                {row.deadline_override && <small>当前执行截止 {showTime(row.deadline_override)}</small>}
                {row.invalid_window && (
                  <small className="invalidWindow">截止早于最早启动 {showTime(row.after?.not_before ?? '')}</small>
                )}
              </td>
              <td data-title="状态更新时间">{showTime(row.updated)}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {!entries.length && <p>当前筛选下没有任务。可显示全部或改选其他日期。</p>}
    </div>
  )
}
