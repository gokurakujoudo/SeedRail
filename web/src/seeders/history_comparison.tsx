import React, { useState } from 'react'
import { ArrowLeft, GitCompareArrows } from 'lucide-react'
import { showTime } from '../desk_client'
import { DefinitionDiff } from '../version_comparison'
import { StatusBadge } from '../desk_labels'
import { DailyChecks, type DayPreview } from './seed_scope'
import './history_comparison.css'

type Definition = Record<string, unknown> & {
  task_id: string
  deadline?: string
  not_before?: string
  skip_when: boolean
  initial_state: string
}
type ProposedTask = {
  day: string
  task: string
  key: string
  version: number | null
  state: string
  updated: string
  execution: number | null
  worker: string | null
  same: boolean
  decision: 'choose' | 'replace' | 'keep' | 'add'
  reason: string
  execution_number?: number
  outcome?: string
  latest_execution_id?: number
  deadline_override?: string | null
  invalid_window?: boolean
  before: Definition | null
  after: Definition
  downstream: string[]
}
export type HistoryPlan = { confirmation: string; items: ProposedTask[]; days?: DayPreview[] }

export function HistoryComparison({
  plan,
  busy,
  submit,
  back,
}: {
  plan: HistoryPlan
  busy: boolean
  submit: (keys: string[]) => void
  back: () => void
}) {
  const [selected, choose] = useState<string[]>([])
  const [focus, show] = useState<ProposedTask>()
  const [confirming, confirm] = useState(false)
  const [sent, setSent] = useState(false)
  const [decided, mark] = useState(new Set<string>())
  const overlaps = plan.items.filter((r) => r.decision === 'choose')
  const keys = overlaps.map((r) => r.key)
  const pending = keys.length - decided.size
  const auto = plan.items.filter((r) => r.decision === 'replace').length
  const added = plan.items.filter((r) => r.decision === 'add').length
  function chooseAll(selection: string[]) {
    choose(selection)
    mark(new Set(keys))
  }
  const targets = plan.items.filter((r) => ['add', 'replace'].includes(r.decision) || selected.includes(r.key))
  const conflicts = targets.filter((r) => r.invalid_window)
  const stopping = targets.filter((r) => r.execution !== null)
  const overdue = targets.filter(
    (r) =>
      r.after.deadline &&
      Date.parse(r.after.deadline) < Date.now() &&
      !r.after.skip_when &&
      r.after.initial_state !== 'Paused',
  )
  const eligible = targets.filter(
    ({ after: t }) =>
      !t.skip_when &&
      t.initial_state !== 'Paused' &&
      (!t.not_before || Date.parse(t.not_before) <= Date.now()) &&
      (!t.deadline || Date.parse(t.deadline) >= Date.now()),
  )
  const affected = new Set(targets.flatMap((r) => r.downstream))
  const disabled = busy || confirming
  const summary =
    '新增 ' +
    added +
    ' · 自动换版 ' +
    auto +
    ' · 手选换版 ' +
    selected.length +
    ' · 保留 ' +
    (plan.items.length - targets.length - pending) +
    ' · 待决定 ' +
    pending
  return (
    <section className="historyCheck">
      <header className="line">
        <button disabled={busy} onClick={back}>
          <ArrowLeft size={14} />
          调整范围
        </button>
        <h2>核对补登记</h2>
        <span>{plan.days?.length ?? new Set(plan.items.map((t) => t.day)).size} 个业务日</span>
        <b>{summary}</b>
      </header>
      {!!plan.days?.length && <DailyChecks days={plan.days} />}
      <div className="line">
        <b>须确认 {overlaps.length} 项</b>
        <button disabled={disabled || !overlaps.length} onClick={() => chooseAll([])}>
          全部保留
        </button>
        <button disabled={disabled || !overlaps.length} onClick={() => chooseAll(keys)}>
          全选
        </button>
        <button
          disabled={disabled || !overlaps.length}
          onClick={() => chooseAll(overlaps.filter((r) => !selected.includes(r.key)).map((r) => r.key))}
        >
          反选
        </button>
        <small>勾选换版会终止旧执行。单独废弃成功结果请前往任务详情。</small>
      </div>
      <div className="historyTable">
        <table>
          <thead>
            <tr>
              <th>本次处理</th>
              <th>业务日</th>
              <th>任务实例</th>
              <th>处理原因</th>
              <th>当前状态</th>
              <th>最新执行 · 原始结果</th>
              <th>版本</th>
              <th>状态更新时间</th>
              <th>拟登记最晚启动</th>
              <th>定义</th>
            </tr>
          </thead>
          <tbody>
            {plan.items.map((row) => (
              <tr key={row.key} aria-selected={focus === row}>
                <td>
                  {row.decision !== 'choose' ? (
                    <b>{{ add: '新增', replace: '自动换版', keep: '保留' }[row.decision]}</b>
                  ) : (
                    <div className="line">
                      <label>
                        <input
                          type="checkbox"
                          aria-label={'换版 ' + row.day + ' ' + row.task}
                          checked={selected.includes(row.key)}
                          disabled={disabled}
                          onChange={(e) => {
                            mark(new Set([...decided, row.key]))
                            choose(e.target.checked ? [...selected, row.key] : selected.filter((k) => k !== row.key))
                          }}
                        />
                        {selected.includes(row.key) ? '换版重跑' : decided.has(row.key) ? '保留' : '待决定'}
                      </label>
                      {!decided.has(row.key) && (
                        <button disabled={disabled} onClick={() => mark(new Set([...decided, row.key]))}>
                          保留
                        </button>
                      )}
                    </div>
                  )}
                </td>
                <td>{row.day}</td>
                <td>{row.task}</td>
                <td>{row.reason}</td>
                <td>{row.state ? <StatusBadge state={row.state} /> : '未登记'}</td>
                <td title={'执行 ID ' + row.latest_execution_id}>
                  {row.execution_number ? '#' + row.execution_number : '—'} · {row.outcome || '—'}
                </td>
                <td>{row.version === null ? '—' : 'v' + row.version}</td>
                <td>{showTime(row.updated)}</td>
                <td>
                  {showTime(row.after?.deadline ?? '')}
                  {row.deadline_override && (
                    <div>
                      <small>当前执行截止 {showTime(row.deadline_override)}</small>
                    </div>
                  )}
                  {row.invalid_window && (
                    <small className="invalidWindow">截止早于最早启动 {showTime(row.after.not_before!)}</small>
                  )}
                </td>
                <td>
                  {row.before && row.after ? (
                    <button className="textButton" onClick={() => show(focus === row ? undefined : row)}>
                      <GitCompareArrows size={14} />
                      {row.same ? '相同' : '比较版本'}
                    </button>
                  ) : row.after ? (
                    'v0'
                  ) : (
                    <>
                      <span>旧键保留</span>
                      {row.downstream.length > 0 && <small>仍被引用 · {row.downstream.join('、')}</small>}
                    </>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {focus?.before && (
        <div className="historyDelta">
          <header className="line">
            <b>
              {focus.day} · {focus.task}
            </b>
            <button onClick={() => show(undefined)}>关闭比较</button>
          </header>
          <DefinitionDiff
            before={focus.before}
            after={focus.after}
            leftLabel={'当前 v' + focus.version}
            rightLabel="拟登记版本"
          />
        </div>
      )}
      {!!conflicts.length && (
        <p role="alert" className="invalidWindow">
          请调整最晚启动时间或取消勾选冲突项。受影响任务　{conflicts.map((r) => r.day + ' ' + r.task).join('、')}
        </p>
      )}
      {confirming ? (
        <div className="historyDecision">
          <b>{summary}</b>
          <p>
            已到启动窗口 {eligible.length} 项（仍需检查依赖） · 预计过期 {overdue.length} 项 · 可见直接下游{' '}
            {affected.size} 个任务 ID · 已派发下游保留原证据。
          </p>
          {!!stopping.length && (
            <p>
              将结束原执行，全部停止后整批激活。
              {stopping.map((r) => r.day + ' ' + r.task + (r.worker ? ' @ ' + r.worker : '')).join('、')}
            </p>
          )}
          {!!affected.size && <p>涉及下游　{Array.from(affected).join('、')}</p>}
          <p>新实例可能立即运行并写入外部系统。不会替你重新执行已经派发的下游。</p>
          <div className="line">
            <button disabled={busy || sent} onClick={() => confirm(false)}>
              返回选择
            </button>
            <button
              disabled={busy || sent}
              className="primary"
              onClick={() => {
                setSent(true)
                submit(selected)
              }}
            >
              确认整批登记
            </button>
          </div>
        </div>
      ) : (
        <footer className="line">
          <button
            className="primary"
            disabled={busy || !!pending || !!conflicts.length}
            onClick={() => {
              show(undefined)
              confirm(true)
            }}
          >
            核对影响 · {targets.length} 项
          </button>
        </footer>
      )}
    </section>
  )
}
