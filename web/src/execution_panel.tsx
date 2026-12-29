import React, { useContext, useEffect, useRef, useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import {
  changeView,
  type DeskReceipt,
  type ExecutionFact,
  sendRequest,
  SessionContext,
  showExecution,
  showText,
  type TaskRecord,
} from './desk_client'
import { CascadeLauncher } from './recovery/cascade_workspace'
import { ControlDialog, changed, labels, missingGuard, type Intent } from './control_intent'

const impact: Record<string, string> = {
  mark_as_ready: '跳过本次时间和依赖检查。沿用优先级时，保留执行和剩余重试。',
  force_rerun: '跳过时间和依赖检查。新建执行，失败不自动重试。',
  interrupt: '请求停止进程树，保留原执行，不自动重试。',
  cancel: '取消同版本当前活动执行，包括刚生成的重试。',
  pause: '保留执行和等待时间，暂停派发。',
  resume: '重查时间和依赖，恢复后可能立即过期。',
  skip: '结束本次执行，允许跳过的下游可能启动。',
  mark_as_success: '不启动程序，保留原始结果，成功组下游可能启动。',
  abolish: '改为失败组，保留原始结果和已派发证据。',
}
type Options = {
  task: TaskRecord
  target?: ExecutionFact
  hidden: boolean
  disabled: boolean
  stopping: boolean
  select: (id: number, receipt?: boolean) => void
}
function Result({ receipt, select }: { receipt: DeskReceipt; select: Options['select'] }) {
  return (
    <div className="controlReceipt">
      <div className="receiptFacts" role="status">
        <div>
          <strong>{labels[receipt.action] ?? '操作回执'}</strong>
          <span>{showText(receipt.status)}</span>
        </div>
        {receipt.reason && <span>{receipt.reason}</span>}
        {receipt.status === 'rejected' && receipt.version != null && receipt.state && (
          <div>
            未执行，服务核对时为 v{receipt.version} · {receipt.state}
          </div>
        )}
        {!!receipt.execution_id && (
          <div>
            <b>
              {receipt.version != null && 'v' + receipt.version + ' '}
              {showExecution(receipt.execution_number)} · ID {receipt.execution_id}
            </b>
            <span>{receipt.state}</span>
          </div>
        )}
        {receipt.priority != null && (
          <div>
            <span>优先级 {receipt.priority}</span>
            <span>剩余自动重试 {receipt.remaining_retries == null ? '未提供' : receipt.remaining_retries + ' 次'}</span>
          </div>
        )}
      </div>
      <div className="buttons">
        {receipt.execution_id && (
          <button className="textButton" onClick={() => select(receipt.execution_id, true)}>
            查看本次执行
          </button>
        )}
        <button className="textButton" onClick={() => changeView({ page: 'requests', request: receipt.request_id })}>
          核对回执
        </button>
        <small>请求 ID　{receipt.request_id}</small>
      </div>
    </div>
  )
}

export function ControlPanel({ task, target, hidden, disabled, stopping, select }: Options) {
  const session = useContext(SessionContext)
  const client = useQueryClient()
  const [intent, choose] = useState<Intent>()
  const [receipt, report] = useState<DeskReceipt>()
  const [message, notify] = useState('')
  const [busy, lock] = useState(false)
  const posting = useRef(false)
  const opener = useRef<HTMLButtonElement>(null)
  const stoppingId = receipt?.status === 'stopping' ? receipt.execution_id : undefined
  const awaiting = session.access?.awaiting(task.key)
  const blocked = disabled || busy || !!awaiting || stopping || !!stoppingId || task.reason === 'switching'
  const visible = !hidden && !!target
  const unsafe = !visible || blocked
  const missing = task.actions.some((action) => missingGuard(task, action))

  useEffect(() => {
    if (stoppingId && !stopping && !disabled && target && task.active_id !== stoppingId) {
      report(undefined)
      notify(showText('stop_resolved'))
    }
  }, [task.active_id, stoppingId, stopping, disabled, target])
  function close() {
    choose(undefined)
    opener.current?.focus()
  }
  async function submit(body: object) {
    if (!intent || unsafe || posting.current || changed(intent, task)) return
    posting.current = true
    lock(true)
    report(undefined)
    notify('正在核对请求')
    choose(undefined)
    try {
      const response = await sendRequest<DeskReceipt>('operations', session, body)
      report({ ...response, request_id: intent.request_id })
      notify('')
    } catch (error) {
      notify((error as Error).message)
    } finally {
      await client.invalidateQueries()
      lock(false)
      posting.current = false
    }
  }
  return (
    <>
      <CascadeLauncher
        task={task.key}
        source={task.source}
        disabled={blocked}
        detail={task}
        run={target}
        hidden={!visible || !task.can_recover || !!task.owner || target?.definition?.task_id === 'seeder'}
      />
      <section className="executionControls">
        {visible &&
          (stopping || stoppingId ? (
            <p>等待 Worker 确认停止 ID {stoppingId || task.latest_id}，容量仍保留。</p>
          ) : (
            <div className="runActionList">
              {task.actions.map((action) => (
                <div key={action}>
                  <button
                    disabled={blocked || missingGuard(task, action)}
                    onClick={(e) => {
                      if (!target || blocked) return
                      opener.current = e.currentTarget
                      choose({ action, task, target, request_id: crypto.randomUUID() })
                    }}
                  >
                    {labels[action]}
                  </button>
                  <small>{impact[action]}</small>
                </div>
              ))}
            </div>
          ))}
        {visible && missing && <p role="alert">缺少执行、状态或修正记录，无法核对对应操作。</p>}
        {message && <p role="status">{message}</p>}
        {receipt && <Result receipt={receipt} select={select} />}
        {intent && (
          <ControlDialog
            key={intent.request_id}
            intent={intent}
            live={task}
            blocked={unsafe}
            close={close}
            submit={submit}
          />
        )}
      </section>
    </>
  )
}
export { ExecutionLog } from './execution_log'
