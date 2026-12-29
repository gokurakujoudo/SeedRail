import React, { useState } from 'react'
import { localDate, localOptions } from '../calendar_values'
import { DateControl } from '../date_control'
import { type TaskRecord, type TaskKey } from '../desk_client'
import { CascadeTable, describeTask } from './cascade_table'
import { SingleImpact } from './cascade_single'
import { CascadeGraph } from './cascade_graph'
import {
  initialChoice,
  recoveryReason,
  unchangedWait,
  findRequired,
  reviseSelection,
  canSelect,
  labels,
  type CascadePlan,
  type Choice,
} from './cascade_paths'

export type RecoveryOptions = { items: Choice[]; minutes?: number; target?: string; priority?: number }
export function CascadeReview({
  plan,
  origin,
  initialDate,
  submit,
  busy,
  single,
  close,
  requestId,
}: {
  plan: CascadePlan
  origin: TaskKey
  initialDate: string
  submit: (options: RecoveryOptions) => void
  single?: TaskRecord
  close: () => void
  requestId: string
  busy: boolean
}) {
  const available = plan.items.filter(canSelect)
  const [selected, select] = useState(
    () =>
      new Set(available.filter((r) => plan.roots.includes(r.id) && r.key.as_of_date === initialDate).map((r) => r.id)),
  )
  const [draw, drawGraph] = useState(false)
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
  const [confirmation, review] = useState('')
  const confirming = !!confirmation
  const required = findRequired(plan, selected)
  const rows = available.filter((t) => selected.has(t.id)).map((row) => ({ ...row, required: required.has(row.id) }))
  const items = rows.map((t) => ({ ...initialChoice(t, !!single), ...choices[t.id] }))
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
    if (single) return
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
  const root = byId.get(plan.roots[0])!
  if (single && !canSelect(root))
    return (
      <p role="alert">
        {labels[root.action]}　{recoveryReason(root.reason)}
      </p>
    )
  const unchanged = single && unchangedWait(root, items[0], priority, mode === 'target' ? target : undefined)
  const graph = (
    <CascadeGraph
      plan={plan}
      readOnly={!!single}
      origin={origin}
      selected={selected}
      expanded={expanded}
      toggle={toggle}
      expand={(id) => expand(new Set([...expanded, id]))}
    />
  )
  const extended = rows.filter(
    (row, i) => items[i].extend && (mode === 'minutes' || Date.parse(target) > Date.parse(row.deadline!)),
  ).length
  const ready = !busy && rows.length > 0 && !invalid && !overflow && !invalidPriority && !unchanged
  return (
    <>
      {single ? (
        <SingleImpact task={single} row={root} choice={items[0]} />
      ) : (
        <div className="line cascadeStats">
          <b>已选 {rows.length} 项</b> · 可操作 {available.length} · 范围内 {plan.items.length} 项
          <span>深蓝实线为当前执行采用，浅蓝实线仅历史采用，虚线为候选。点任务选择，点右侧 + 展开一层。</span>
        </div>
      )}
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
                {describeTask(t)} · {labels[t.action]}　{recoveryReason(t.reason)}
              </p>
            ))}
        </details>
      )}
      {!single && !confirming && graph}
      <fieldset className="cascadeTimes" disabled={confirming}>
        <fieldset disabled={!!single && !extend}>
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
        </fieldset>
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
      <CascadeTable
        {...{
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
        }}
      />
      {single && !confirming && (
        <div className="singleGraph">
          <button aria-expanded={draw} onClick={() => drawGraph(!draw)}>
            {draw ? '收起影响图' : '查看影响图 · 只读'}
          </button>
          {draw && (
            <>
              <p>深蓝实线为当前执行采用，浅蓝实线仅历史采用，虚线为候选。图中仅含本次预览可见的任务。</p>
              {graph}
            </>
          )}
        </div>
      )}
      <footer className="line">
        {confirming ? (
          <>
            <span>
              将请求中断 {rows.filter((r) => r.action === 'interrupt').length} 项，暂停{' '}
              {items.filter((i) => i.paused).length} 项， 实际延期 {extended} 项。
              {priority === undefined ? '按表中优先级' : '优先级 ' + priority}。
              未选项照常调度，重跑可能重复写入外部数据。
            </span>
            <button disabled={busy} onClick={() => review('')}>
              返回调整
            </button>
            <button
              disabled={!ready || confirmation !== requestId}
              className="primary"
              onClick={() =>
                submit({ items, priority, ...(extend ? (mode === 'minutes' ? { minutes } : { target }) : {}) })
              }
            >
              确认级联重跑
            </button>
          </>
        ) : unchanged ? (
          <>
            <span>没有实际变更，关闭不会提交请求。</span>
            <button onClick={close}>关闭，继续按原计划等待</button>
          </>
        ) : (
          <>
            {!single && <span>仅处理已选任务。使用当前已登记版本，未选下游仍可能启动或过期。</span>}
            <button disabled={!ready} className="primary" onClick={() => review(requestId)}>
              核对 {rows.length} 项
            </button>
          </>
        )}
      </footer>
    </>
  )
}
