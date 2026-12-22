import React, { useContext, useEffect, useRef, useState } from 'react'
import { Terminal, RotateCcw } from 'lucide-react'
import { useQueryClient } from '@tanstack/react-query'
import { actions, changeView, DeskReceipt, sendRequest, SessionContext, TaskRecord, showText, meanings } from './desk_client'

const warnings: Record<string, string> = {
  pause: '保留等待时间和当前执行。',
  resume: '恢复原始时间检查。若已过截止，可能立即过期。',
  mark_as_ready: '跳过本次时间和依赖检查，仍需要可用 Worker。',
  force_rerun: '对当前定义新建一次执行，跳过本次时间和依赖检查，可能重复写入业务数据。',
  cancel: '作用于同版本当前执行，包括刚创建的重试。已派发的命令需要等待实际停止。',
  skip: '结束本次执行。允许 Skipped 的下游可能立即放行。',
  abolish: '废弃当前及更早的成功结果，不改变已派发的下游。',
}

export function ControlPanel({ task, disabled, stopping }: { task: TaskRecord; disabled: boolean; stopping: boolean }) {
  const [intent, setIntent] = useState<{ action: string; version: number; request_id: string } | null>(null)
  const [message, setMessage] = useState(''),
    [pending, setPending] = useState('')
  const dialog = useRef<HTMLDialogElement>(null)
  const session = useContext(SessionContext),
    client = useQueryClient()
  useEffect(() => {
    if (intent) dialog.current?.showModal()
  }, [intent])
  async function submitControl(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault()
    const reason = new FormData(e.currentTarget).get('reason')
    const { action, version, request_id } = intent!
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
        expected_source: task.source,
      })
      setMessage(showText(r.status) + ' ' + (r.reason || ''))
      if (['accepted', 'rejected'].includes(r.status)) setPending('')
      void client.invalidateQueries()
    } catch (error) {
      setMessage((error as Error).message)
    }
  }
  return (
    <section className="controls">
      {stopping ? (
        <p>等待 Worker 确认停止，容量仍保留。</p>
      ) : (
        <div className="buttons">
          {task.actions.map((action) => (
            <button
              key={action}
              disabled={disabled || !!pending}
              onClick={() => setIntent({ action, version: task.version, request_id: crypto.randomUUID() })}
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
            <label>
              操作原因
              <input name="reason" maxLength={500} autoFocus />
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
              <button disabled={disabled || intent.version !== task.version || stopping} className="primary">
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
type LogChunk = {
  source: string
  execution_id: number
  stream: string
  data: string
  next_offset: number
  ended: boolean
  complete: boolean
}

export function ExecutionLog({ id, source }: { id: number; source: string }) {
  const session = useContext(SessionContext)
  const [stream, setStream] = useState('stdout'),
    [reload, setReload] = useState(0)
  const [text, setText] = useState(''),
    [label, setLabel] = useState('')
  useEffect(() => {
    const abort = new AbortController(),
      decoder = new TextDecoder()
    let offset = 0,
      timer: ReturnType<typeof setTimeout>
    setText('')
    setLabel('正在读取')
    async function readChunk() {
      try {
        const r = await sendRequest<LogChunk>(
          'executions/' + id + '/logs?stream=' + stream + '&limit=65536&offset=' + offset,
          session,
          undefined,
          abort.signal,
        )
        if (abort.signal.aborted) return
        if (r.source !== source || r.execution_id !== id || r.stream !== stream) throw Error(meanings.runtime_changed)
        const bytes = Uint8Array.from(atob(r.data), (c) => c.charCodeAt(0))
        const part = decoder.decode(bytes, { stream: !r.ended })
        setText((old) => (old + part).slice(-131072))
        setLabel(r.ended ? (r.complete ? '读取完成' : '已结束 · 日志不完整') : bytes.length ? '读取中' : '暂无新字节')
        offset = r.next_offset
        if (!r.ended) timer = setTimeout(readChunk, bytes.length ? 50 : 2000)
      } catch (e) {
        if (!abort.signal.aborted) {
          const message = (e as Error).message
          setLabel(message)
          if (
            [
              meanings.not_dispatched,
              meanings.awaiting_worker_record,
              meanings.worker_offline,
              meanings.stream_unavailable,
            ].includes(message)
          )
            timer = setTimeout(readChunk, 3000)
          else setText('')
        }
      }
    }
    void readChunk()
    return () => {
      abort.abort()
      clearTimeout(timer)
    }
  }, [stream, reload, id, source, session.csrf])
  return (
    <section className="logs">
      <div className="buttons">
        <Terminal size={17} />
        {['stdout', 'stderr'].map((s) => (
          <button key={s} aria-pressed={stream === s} onClick={() => setStream(s)}>
            {s}
          </button>
        ))}
        <button aria-label="从头重读" onClick={() => setReload((n) => n + 1)}>
          <RotateCcw size={15} />
        </button>
        <small>{label}</small>
      </div>
      <pre>{text}</pre>
    </section>
  )
}
