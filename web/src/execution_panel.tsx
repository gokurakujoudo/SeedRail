import React, { useContext, useEffect, useRef, useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { actions, changeView, DeskReceipt, sendRequest, SessionContext, TaskRecord, showText } from './desk_client'

const warnings: Record<string, string> = {
  mark_as_success: '仅当已在系统外完成业务处理时确认。保留原始结果，不启动命令，允许成功组的下游继续。',
  interrupt: '由 Worker 确认整棵进程树已停止。中断不触发自动重试，未结算的依赖继续等待。',
  pause: '保留等待时间和当前执行。',
  resume: '恢复原始时间检查。若已过截止，可能立即过期。',
  mark_as_ready: '跳过本次时间和依赖检查，仍需要可用 Worker。',
  force_rerun: '跳过本次时间和依赖检查，只运行一次，不自动重试。可能重复写入业务数据。',
  cancel: '作用于同版本当前执行，包括刚创建的重试。已派发的命令需要等待实际停止。',
  skip: '结束本次执行。允许 Skipped 的下游可能立即放行。',
  abolish: '废弃本次成功，命中失败组。原始结果与已派发下游的证据不变。',
}

export function ControlPanel({ task, disabled, stopping }: { task: TaskRecord; disabled: boolean; stopping: boolean }) {
  const [intent, setIntent] = useState<{
    action: string
    version: number
    request_id: string
    task: TaskRecord
  } | null>(null)
  const correction = intent?.action === 'mark_as_success' || intent?.action === 'abolish'
  const bound = correction || intent?.action === 'interrupt'
  const stale =
    intent &&
    (intent.task.source !== task.source ||
      (bound && intent.task.latest_id !== task.latest_id) ||
      (correction && (intent.task.state !== task.state || intent.task.correction_count !== task.correction_count)))
  const [message, setMessage] = useState(''),
    [pending, setPending] = useState('')
  const [stopId, trackStop] = useState<number>()
  useEffect(() => {
    if (stopId && !stopping && !disabled && task.active_id !== stopId) {
      trackStop(undefined)
      setPending('')
      setMessage(showText('stop_resolved'))
    }
  }, [task.active_id, stopId, stopping, disabled])
  const dialog = useRef<HTMLDialogElement>(null)
  const [override, setOverride] = useState('')
  const adjustable = intent?.action === 'mark_as_ready' || intent?.action === 'force_rerun'
  const [minimum, maximum] = task.owner ? [1000, 8000] : [0, 9999]
  const next = override === '' ? task.priority : Number(override)
  const invalid = override !== '' && (!/^\d+$/.test(override) || +override < minimum || +override > maximum)
  const session = useContext(SessionContext),
    client = useQueryClient()
  useEffect(() => {
    if (intent) dialog.current?.showModal()
  }, [intent])
  async function submitControl(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault()
    const reason = new FormData(e.currentTarget).get('reason')
    const { action, version, request_id, task: snapshot } = intent!
    if (stale || (action === 'mark_as_success' && !String(reason).trim())) return
    setPending(request_id)
    setMessage('正在核对请求')
    dialog.current?.close()
    setIntent(null)
    try {
      const r = await sendRequest<DeskReceipt>('operations', session, {
        request_id,
        reason,
        action,
        key: task.key,
        expected_version: version,
        expected_source: snapshot.source,
        ...(bound ? { expected_execution_id: snapshot.latest_id } : {}),
        ...(correction ? { expected_state: snapshot.state, expected_correction: snapshot.correction_count } : {}),
        ...(adjustable && override !== '' ? { priority: next } : {}),
      })
      setMessage(showText(r.status) + ' ' + (r.reason || ''))
      if (r.status === 'stopping') trackStop(r.execution_id)
      if (['accepted', 'rejected'].includes(r.status)) setPending('')
      void client.invalidateQueries()
    } catch (error) {
      setMessage((error as Error).message)
    }
  }
  return (
    <section className="executionControls">
      {stopping ? (
        <p>等待 Worker 确认停止，容量仍保留。</p>
      ) : (
        <div className="buttons">
          {task.actions.map((action) => (
            <button
              key={action}
              disabled={disabled || !!pending}
              onClick={() => {
                setOverride('')
                setIntent({ action, version: task.version, request_id: crypto.randomUUID(), task })
              }}
            >
              {actions[action]}
            </button>
          ))}
        </div>
      )}
      {message && (
        <p role="status">
          {message}{' '}
          {pending && (
            <button className="textButton" onClick={() => changeView({ page: 'requests', request: pending })}>
              核对回执
            </button>
          )}
        </p>
      )}
      <dialog ref={dialog} onCancel={() => setIntent(null)}>
        {intent && (
          <form onSubmit={submitControl}>
            <h2>{actions[intent.action]}</h2>
            <p>
              {task.key.task_instance_id} · {task.key.as_of_date} · v{intent.version}
            </p>
            <p className="notice">{warnings[intent.action]}</p>
            {bound && (
              <p>
                执行 ID {intent.task.latest_id} · {intent.task.state}　原始结果 {intent.task.outcome || '—'}
              </p>
            )}
            {correction && !!intent.task.release_candidates?.length && (
              <p>
                可能放行　
                {intent.task.release_candidates.map((k) => k.as_of_date + ' ' + k.task_instance_id).join('、')}
              </p>
            )}
            {stale && <p role="alert">执行或人工修正记录已变更，请重新核对。</p>}
            {adjustable && task.priority != null && (
              <>
                <label>
                  临时优先级
                  <input
                    name="priority"
                    type="number"
                    min={minimum}
                    max={maximum}
                    placeholder={'留空沿用 ' + task.priority}
                    value={override}
                    onChange={(e) => setOverride(e.target.value)}
                  />
                </label>
                {invalid ? (
                  <p role="alert">
                    请输入 {minimum}–{maximum} 之间的整数。
                  </p>
                ) : next === task.priority ? (
                  <p>
                    沿用 v{task.version} · 优先级 {task.priority} ·{' '}
                    {intent.action === 'mark_as_ready' ? '保留当前执行与剩余重试次数' : '新建执行'}
                  </p>
                ) : (
                  <>
                    <p>
                      优先级 {task.priority} → {next} · 新建 v{task.version + 1}，仅影响本业务日的该实例。
                    </p>
                    {intent.action === 'mark_as_ready' && (
                      <p>旧执行记为 {task.state === 'Paused' ? 'Error' : 'Abolished'}，新执行可使用完整重试次数。</p>
                    )}
                  </>
                )}
              </>
            )}
            <label>
              操作原因
              <input
                name="reason"
                maxLength={500}
                autoFocus
                required={intent.action === 'mark_as_success'}
                pattern={intent.action === 'mark_as_success' ? '.*\\S.*' : undefined}
                placeholder={intent.action === 'mark_as_success' ? '必填 · 说明已在系统外完成的处理' : undefined}
              />
            </label>
            <div className="buttons">
              <button
                type="button"
                onClick={() => {
                  dialog.current?.close()
                  setIntent(null)
                }}
              >
                返回
              </button>
              <button
                disabled={
                  disabled ||
                  invalid ||
                  !!stale ||
                  intent.version !== task.version ||
                  stopping ||
                  !task.actions.includes(intent.action)
                }
                className="primary"
              >
                确认{actions[intent.action]}
              </button>
            </div>
            {intent.version !== task.version && <p role="alert">版本已变更，请关闭并重新选择。</p>}
          </form>
        )}
      </dialog>
    </section>
  )
}

export { ExecutionLog } from './execution_log'
