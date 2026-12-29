import React, { useState, useRef, useLayoutEffect } from 'react'
import {
  actions,
  describeRequirement,
  showExecution,
  showTime,
  type ExecutionFact,
  type FeedNode,
  type TaskRecord,
} from './desk_client'

export type Intent = { task: TaskRecord; target: ExecutionFact; action: string; request_id: string }
const warnings: Record<string, string> = {
  mark_as_success: '仅当已在系统外完成业务处理时确认。保留原始结果，不启动命令，允许成功组的下游继续。',
  interrupt: '由 Worker 确认整棵进程树已停止。中断不触发自动重试，未结算的依赖继续等待。',
  pause: '保留等待时间和当前执行。',
  resume: '恢复原始时间检查。若已过截止，可能立即过期。',
  mark_as_ready: '跳过本次时间和依赖检查，仍需匹配节点和空闲容量。若还有自动重试，下一次重新检查条件。',
  force_rerun: '新建一次执行，跳过时间和依赖检查，仍需可用 Worker。失败不自动重试。旧记录保留，业务数据可能已写入。',
  cancel: '作用于本版本当前活动执行，同版新重试也会被取消。已派发的命令需要等待实际停止。',
  skip: '结束本次执行。允许 Skipped 的下游可能立即放行。',
  abolish: '废弃本次成功，命中失败组。原始结果与已派发下游的证据不变。',
}
export const labels = { ...actions, force_rerun: '强制一次' } as Record<string, string>

const adjustable = (action: string) => action === 'mark_as_ready' || action === 'force_rerun'
const correcting = (action: string) => action === 'mark_as_success' || action === 'abolish'
export function missingGuard(task: TaskRecord, action: string) {
  return (
    (adjustable(action) || correcting(action)) &&
    (!Number.isSafeInteger(task.latest_id) ||
      task.latest_id < 1 ||
      !task.state ||
      !Number.isSafeInteger(task.correction_count) ||
      task.correction_count! < 0)
  )
}
function stamp(t: TaskRecord) {
  return JSON.stringify([
    t.source,
    t.key.task_instance_id,
    t.key.as_of_date,
    t.owner,
    t.version,
    t.latest_id,
    t.active_id,
    t.state,
    t.correction_count,
    t.outcome,
    t.priority,
    t.retry_at,
    t.not_before,
    t.deadline,
    t.registered_deadline,
    t.normal_retries,
    t.remaining_retries,
    t.restricted,
    t.dependencies,
    t.release_candidates,
  ])
}
export function changed(intent: Intent, task: TaskRecord) {
  return (
    !task.actions.includes(intent.action) || missingGuard(task, intent.action) || stamp(task) !== stamp(intent.task)
  )
}
function Conditions({ node }: { node: FeedNode }) {
  return node.target ? (
    <li>
      {node.target.task_instance_id} · {node.target.as_of_date} · {describeRequirement(node.required)}
    </li>
  ) : (
    <li>
      {node.rule} {node.n}
      <ul>
        {node.children?.map((child, i) => (
          <Conditions key={i} node={child} />
        ))}
      </ul>
    </li>
  )
}
function Bypass({ task: t }: { task: TaskRecord }) {
  return (
    <section className="bypass">
      <strong>本次跳过的检查</strong>
      <p>
        最早启动 {t.not_before ? showTime(t.not_before) : '无限制'}　最晚启动{' '}
        {t.deadline ? showTime(t.deadline) : '无限期'}
      </p>
      {t.registered_deadline !== undefined && t.registered_deadline !== t.deadline && (
        <p>
          登记时最晚启动 {t.registered_deadline ? showTime(t.registered_deadline) : '无限期'}
          ，上次临时延期只适用于原执行或原轮次。
        </p>
      )}
      {t.retry_at && <p>重试等待至 {showTime(t.retry_at)}</p>}
      {t.state === 'Overdue' && <p>原执行已过最晚启动时间。</p>}
      {t.restricted ? (
        <p>存在受限依赖，本次也将跳过检查。</p>
      ) : t.dependencies ? (
        <ul>
          <Conditions node={t.dependencies} />
        </ul>
      ) : (
        <p>无登记依赖</p>
      )}
      <small>以当前所见的执行、状态与修正次数复核，变化后需重选。仅临时优先级变化时，服务端未必能识别。</small>
    </section>
  )
}
function Projection({ task: t, value, release }: { task: TaskRecord; value: string; release: boolean }) {
  if (t.priority == null) return <p>未提供适用优先级，版本和执行以回执为准。</p>
  const same = !value || Number(value) === t.priority
  const quota = same ? t.remaining_retries : t.normal_retries
  return (
    <>
      {same ? (
        <p>
          沿用 v{t.version} · 优先级 {t.priority} · {release ? '保留执行 ID ' + t.latest_id : '新建执行'}
        </p>
      ) : (
        <>
          <p>
            优先级 {t.priority} → {value} · 预计新建 v{t.version + 1} #1，仅影响本业务日的该实例。
          </p>
          {release && <p>旧执行记为 {t.state === 'Paused' ? 'Error' : 'Abolished'}，不再重试。</p>}
        </>
      )}
      <p>
        {!release
          ? '本次自动重试 0 次'
          : quota == null
            ? '自动重试额度未提供，' + (same ? '沿用剩余额度' : '恢复完整额度')
            : (same ? '最多再自动重试 ' : '最多自动重试 ') + quota + ' 次'}
        。执行 ID 和优先级以回执为准。
      </p>
    </>
  )
}

export function ControlDialog({
  intent,
  live,
  blocked,
  close,
  submit,
}: {
  intent: Intent
  live: TaskRecord
  blocked: boolean
  close: () => void
  submit: (body: object) => void
}) {
  const { task, action, request_id, target } = intent
  const modal = useRef<HTMLDialogElement>(null)
  const [override, change] = useState('')
  const [risk, ack] = useState(false)
  const [expired, expire] = useState(false)
  const stale = expired || blocked || changed(intent, live)
  const force = action === 'force_rerun'
  const adjust = adjustable(action)
  const detailed = adjust || correcting(action)
  const needReason = action === 'mark_as_success'
  const [minimum, maximum] = task.owner ? [1000, 8000] : [0, 9999]
  const invalid = override !== '' && (!/^\d+$/.test(override) || +override < minimum || +override > maximum)
  useLayoutEffect(() => {
    const node = modal.current!
    node.showModal()
    return () => node.close?.()
  }, [])
  useLayoutEffect(() => {
    if (stale) {
      expire(true)
      ack(false)
    }
  }, [stale])
  function confirm(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault()
    const form = e.currentTarget
    const reason = String(new FormData(form).get('reason') ?? '')
    if (
      stale ||
      invalid ||
      (force && !risk) ||
      (needReason && !reason.trim()) ||
      reason.length > 500 ||
      !form.checkValidity()
    )
      return
    submit({
      request_id,
      reason,
      action,
      key: task.key,
      expected_source: task.source,
      expected_version: task.version,
      ...(detailed || action === 'interrupt' ? { expected_execution_id: task.latest_id } : {}),
      ...(detailed ? { expected_state: task.state, expected_correction: task.correction_count } : {}),
      ...(adjust && override !== '' ? { priority: Number(override) } : {}),
    })
  }

  return (
    <dialog className="controlDialog" ref={modal} onCancel={close} aria-label={labels[action]}>
      <form onSubmit={confirm}>
        <header>
          <h2>{labels[action]}</h2>
          <strong>
            {task.key.task_instance_id} · {task.key.as_of_date}
          </strong>
          <p>
            v{task.version} {showExecution(target.execution_number)} · ID {task.latest_id} · {task.state}
          </p>
        </header>
        {stale && (
          <p role="alert">
            {task.version !== live.version ? '版本已变更。' : '目标或可用操作已变化。'}
            当前 v{live.version} · ID {live.latest_id} · {live.state}，请关闭并重新核对。
          </p>
        )}
        <div className="controlFields">
          <p className="notice">{warnings[action]}</p>
          {detailed && (
            <p>
              原始结果 {task.outcome || '暂无可见结果'}　人工修正 {task.correction_count} 次
            </p>
          )}
          {!stale && correcting(action) && !!task.release_candidates?.length && (
            <p>可能放行　{task.release_candidates.map((k) => k.as_of_date + ' ' + k.task_instance_id).join('、')}</p>
          )}
          {adjust && !stale && <Bypass task={task} />}
          {adjust && task.priority != null && (
            <label>
              临时优先级
              <input
                name="priority"
                type="number"
                min={minimum}
                max={maximum}
                placeholder={'留空沿用 ' + task.priority}
                value={override}
                onChange={(e) => {
                  change(e.target.value)
                  ack(false)
                }}
              />
            </label>
          )}
          {adjust &&
            (invalid ? (
              <p role="alert">
                请输入 {minimum}–{maximum} 之间的整数。
              </p>
            ) : (
              <Projection task={task} value={override} release={!force} />
            ))}
          <label>
            操作原因
            <input
              name="reason"
              maxLength={500}
              required={needReason}
              onChange={() => ack(false)}
              pattern={needReason ? '.*\\S.*' : undefined}
              placeholder={needReason ? '必填 · 说明已在系统外完成的处理' : '可选，最多 500 字'}
            />
          </label>
        </div>
        <footer>
          {force && (
            <label>
              <input type="checkbox" required disabled={stale} checked={risk} onChange={(e) => ack(e.target.checked)} />
              已核对重复写入风险
            </label>
          )}
          <div className="buttons">
            <button type="button" onClick={close}>
              返回
            </button>
            <button className="primary" disabled={stale || invalid || (force && !risk)}>
              确认{labels[action]}
            </button>
          </div>
        </footer>
      </form>
    </dialog>
  )
}
