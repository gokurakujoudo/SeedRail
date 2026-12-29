import React from 'react'
import { executionTitle, showExecution, showTime } from '../desk_client'
import { labels, type CascadeItem, type Choice } from './cascade_paths'

export function describeTask(row: CascadeItem) {
  return row.key.task_instance_id + ' · ' + row.key.as_of_date
}

function describeInput(row: CascadeItem, parent: CascadeItem, selected: boolean) {
  const fact = row.inputs?.find((input) => input.parent_id === parent.id)
  const origin = row.current_actual?.includes(parent.id)
    ? '本次采用'
    : fact
      ? '本次采用旧结果'
      : row.actual.includes(parent.id)
        ? '历史曾用'
        : '候选'
  return (
    <small key={parent.id} title={executionTitle(fact?.execution_id)}>
      {origin} · {describeTask(parent)}
      {fact && ` · v${fact.task_instance_version} ${showExecution(fact.execution_number)} ${fact.state}`}
      {!!fact?.correction_count && ' · 第 ' + fact.correction_count + ' 次修正'}
      {!selected && '（未选，按原计划调度）'}
    </small>
  )
}

const headings = [
  '任务 · 业务日期',
  '版本 · 执行',
  '当前状态',
  '动作',
  '初始状态',
  '延期',
  '最晚启动（本机）',
  '优先级',
  '上游与注意事项',
]

type Options = {
  rows: CascadeItem[]
  items: Choice[]
  byId: Map<number, CascadeItem>
  selected: Set<number>
  changeOption: (id: number, next: Partial<Choice>) => void
  confirming: boolean
  priority?: number
  mode: string
  minutes: number
  target: string
  invalid: boolean
  overflow: boolean
}
export function CascadeTable({
  rows,
  items,
  byId,
  selected,
  changeOption,
  confirming,
  priority,
  mode,
  minutes,
  target,
  invalid,
  overflow,
}: Options) {
  function newDeadline(row: CascadeItem, choice: Choice) {
    if (!row.deadline) return '无限期'
    if (!choice.extend || invalid || overflow) return showTime(row.deadline)
    const old = Date.parse(row.deadline)
    const next = mode === 'minutes' ? old + minutes * 60000 : Math.max(old, Date.parse(target))
    return showTime(row.deadline) + ' → ' + showTime(new Date(next).toISOString())
  }
  return (
    <div className="cascadeTable">
      <table>
        <thead>
          <tr>
            {headings.map((t) => (
              <th key={t}>{t}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row, i) => {
            const choice = items[i]
            const name = describeTask(row)
            const released = row.action === 'reuse' && row.bypassed
            const parents = row.parents.map((p) => byId.get(p)!).filter(Boolean)
            return (
              <tr key={row.id}>
                <td data-caption={headings[0]}>{name}</td>
                <td data-caption={headings[1]} title={'执行 ID ' + row.id}>
                  v{row.version} · #{row.execution_number} · ID {row.id}
                </td>
                <td data-caption={headings[2]}>
                  {row.state} {row.worker}
                </td>
                <td data-caption={headings[3]}>{labels[row.action]}</td>
                <td data-caption={headings[4]}>
                  <select
                    disabled={confirming}
                    aria-label={'初态 ' + name}
                    value={choice.paused ? 'paused' : 'wait'}
                    onChange={(e) => {
                      const paused = e.target.value === 'paused'
                      changeOption(row.id, released && !paused ? { paused, extend: false } : { paused })
                    }}
                  >
                    <option value="wait">{released ? '保留直接放行' : '正常等待'}</option>
                    <option value="paused">暂停</option>
                  </select>
                </td>
                <td data-caption={headings[5]}>
                  <input
                    type="checkbox"
                    checked={choice.extend}
                    disabled={confirming || !row.deadline || (released && !choice.paused)}
                    aria-label={'延期 ' + name}
                    onChange={(e) => changeOption(row.id, { extend: e.target.checked })}
                  />
                </td>
                <td data-caption={headings[6]}>
                  {released && !choice.paused ? (
                    <>
                      <span>已直接放行</span>
                      <small>原截止 {newDeadline(row, choice)}，本次跳过，不适用延期</small>
                    </>
                  ) : (
                    newDeadline(row, choice)
                  )}
                </td>
                <td data-caption={headings[7]}>
                  {row.priority ?? '—'}
                  {priority !== undefined && ' → ' + priority}
                </td>
                <td data-caption={headings[8]}>
                  {row.reason}
                  {released && (
                    <small>{choice.paused ? '恢复后重新检查原时间和依赖，使用本次截止' : '仍跳过时间和依赖检查'}</small>
                  )}
                  {!row.required && row.action !== 'reuse' && <small>存在替代路径或依据不足，建议暂停</small>}
                  {parents.map((parent) => describeInput(row, parent, selected.has(parent.id)))}
                </td>
              </tr>
            )
          })}
        </tbody>
      </table>
    </div>
  )
}
