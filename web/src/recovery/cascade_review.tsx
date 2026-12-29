import React, { useState } from 'react'
import { localDate, localOptions } from '../calendar_values'
import { DateControl } from '../date_control'
import { executionTitle, showExecution, showTime, type TaskKey } from '../desk_client'
import { CascadeGraph } from './cascade_graph'
import {
  initialChoice,
  findRequired,
  reviseSelection,
  canSelect,
  labels,
  type CascadePlan,
  type CascadeItem,
  type Choice,
} from './cascade_paths'

export type RecoveryOptions = { items: Choice[]; minutes?: number; target?: string; priority?: number }
function describeTask(row: CascadeItem) {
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

export function CascadeReview({
  plan,
  origin,
  initialDate,
  submit,
  busy,
}: {
  plan: CascadePlan
  origin: TaskKey
  initialDate: string
  submit: (options: RecoveryOptions) => void
  busy: boolean
}) {
  const available = plan.items.filter(canSelect)
  const [selected, select] = useState(
    () =>
      new Set(available.filter((r) => plan.roots.includes(r.id) && r.key.as_of_date === initialDate).map((r) => r.id)),
  )
  const [expanded, expand] = useState(new Set<number>())
  const [choices, change] = useState<Record<number, Partial<Choice>>>({})
  const [mode, setMode] = useState('minutes')
  const [duration, setDuration] = useState('30')
  const [defaultTime] = useState(() => {
    const future = new Date(Date.now() + 3600000)
    return localDate(future) + ' ' + future.toTimeString().slice(0, 8)
  })
  const [target, setTarget] = useState(() => {
    const matches = localOptions(defaultTime)
    return matches.length === 1 ? matches[0].value : 'invalid'
  })
  const [override, setOverride] = useState('')
  const priority = override === '' ? undefined : Number(override)
  const invalidPriority = priority !== undefined && (!/^\d+$/.test(override) || priority > 9999)
  const [confirming, review] = useState(false)
  const required = findRequired(plan, selected)
  const rows = available.filter((t) => selected.has(t.id)).map((row) => ({ ...row, required: required.has(row.id) }))
  const items = rows.map((t) => ({ ...initialChoice(t), ...choices[t.id] }))
  const extend = items.some((t) => t.extend)
  const minutes = Number(duration)
  const invalid =
    extend && (mode === 'minutes' ? !Number.isSafeInteger(minutes) || minutes <= 0 : !target || target === 'invalid')
  const overflow =
    !invalid &&
    mode === 'minutes' &&
    rows.some((row, i) => items[i].extend && Date.parse(row.deadline!) + minutes * 60000 >= Date.UTC(10000, 0, 1))
  const byId = new Map(plan.items.map((row) => [row.id, row]))
  function toggle(id: number) {
    const next = reviseSelection(plan, selected, id)
    const lost = rows.filter((t) => t.id !== id && !next.has(t.id))
    if (lost.length && !confirm('以下任务将失去所有已选路径，同时取消选择？\n' + lost.map(describeTask).join('\n')))
      return
    select(next)
    expand(new Set([...expanded].filter((k) => next.has(k))))
  }
  function changeOption(id: number, next: Partial<Choice>) {
    change({ ...choices, [id]: { ...choices[id], ...next } })
  }
  function newDeadline(row: CascadeItem, choice: Choice) {
    if (!row.deadline) return '无限期'
    if (!choice.extend || invalid || overflow) return showTime(row.deadline)
    const old = Date.parse(row.deadline)
    const next = mode === 'minutes' ? old + minutes * 60000 : Math.max(old, Date.parse(target))
    return showTime(row.deadline) + ' → ' + showTime(String(new Date(next)))
  }
  return (
    <>
      <div className="line cascadeStats">
        <b>已选 {rows.length} 项</b> · 可操作 {available.length} · 范围内 {plan.items.length} 项
        <span>深蓝实线为当前执行采用，浅蓝实线仅历史采用，虚线为候选。点任务选择，点右侧 + 展开一层。</span>
      </div>
      {(plan.missing.length > 0 || available.length < plan.items.length) && (
        <details className="cascadeBoundary">
          <summary>未覆盖或仅供参考 · {plan.missing.length + plan.items.length - available.length} 项</summary>
          {plan.missing.map((msg, i) => (
            <p key={i}>{msg}</p>
          ))}
          {plan.items
            .filter((t) => !canSelect(t))
            .map((t) => (
              <p key={t.id}>
                {describeTask(t)} · {labels[t.action]}　{t.reason}
              </p>
            ))}
        </details>
      )}
      {!confirming && (
        <CascadeGraph
          plan={plan}
          origin={origin}
          selected={selected}
          expanded={expanded}
          toggle={toggle}
          expand={(id) => expand(new Set([...expanded, id]))}
        />
      )}
      <fieldset className="cascadeTimes" disabled={confirming}>
        <b>最晚启动</b>
        <select aria-label="延期方式" value={mode} onChange={(e) => setMode(e.target.value)}>
          <option value="minutes">各自延长</option>
          <option value="target">统一延长至</option>
        </select>
        {mode === 'minutes' && (
          <label>
            <input
              type="number"
              aria-label="延长分钟"
              min={1}
              value={duration}
              onChange={(e) => setDuration(e.target.value)}
            />{' '}
            分钟
          </label>
        )}
        <div hidden={mode !== 'target'}>
          <DateControl title="目标时刻" time value={defaultTime} onChange={setTarget} />
        </div>
        <small>只延长勾选项，不改变超时或无限期任务。</small>
        <label title="只影响本批执行和自动重试，留空沿用各任务优先级">
          统一优先级{' '}
          <input
            aria-label="统一优先级"
            inputMode="numeric"
            placeholder="不变"
            value={override}
            onChange={(e) => setOverride(e.target.value)}
          />
        </label>
        {invalidPriority && <span role="alert">优先级应为 0 到 9999 的整数。</span>}
        {invalid && <span role="alert">请填写正整数分钟或有效的本地时刻。</span>}
        {overflow && <span role="alert">延期超出可用日期范围，请缩短延期时间。</span>}
      </fieldset>
      <div className="cascadeTable">
        <table>
          <thead>
            <tr>
              {[
                '任务 · 业务日期',
                '版本 · 执行',
                '当前状态',
                '动作',
                '初始状态',
                '延期',
                '最晚启动（本机）',
                '优先级',
                '上游与注意事项',
              ].map((t) => (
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
                  <td>{name}</td>
                  <td title={'执行 ID ' + row.id}>
                    v{row.version} · #{row.execution_number}
                  </td>
                  <td>
                    {row.state} {row.worker}
                  </td>
                  <td>{labels[row.action]}</td>
                  <td>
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
                  <td>
                    <input
                      type="checkbox"
                      checked={choice.extend}
                      disabled={confirming || !row.deadline || (released && !choice.paused)}
                      aria-label={'延期 ' + name}
                      onChange={(e) => changeOption(row.id, { extend: e.target.checked })}
                    />
                  </td>
                  <td>{released && !choice.paused ? '已直接放行' : newDeadline(row, choice)}</td>
                  <td>
                    {row.priority ?? '—'}
                    {priority !== undefined && ' → ' + priority}
                  </td>
                  <td>
                    {row.reason}
                    {released && (
                      <small>
                        {choice.paused ? '恢复后重新检查原时间和依赖，使用本次截止' : '仍跳过时间和依赖检查'}
                      </small>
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
      <footer className="line">
        {confirming ? (
          <>
            <span>
              将请求中断 {rows.filter((r) => r.action === 'interrupt').length}{' '}
              项。未选项照常调度，重跑可能重复写入外部数据。
            </span>
            <button disabled={busy} onClick={() => review(false)}>
              返回调整
            </button>
            <button
              disabled={busy}
              className="primary"
              onClick={() =>
                submit({ items, priority, ...(extend ? (mode === 'minutes' ? { minutes } : { target }) : {}) })
              }
            >
              确认级联重跑
            </button>
          </>
        ) : (
          <>
            <span>仅处理已选任务。使用当前已登记版本，未选下游仍可能启动或过期。</span>
            <button
              disabled={!rows.length || invalid || overflow || invalidPriority}
              className="primary"
              onClick={() => review(true)}
            >
              核对 {rows.length} 项
            </button>
          </>
        )}
      </footer>
    </>
  )
}
