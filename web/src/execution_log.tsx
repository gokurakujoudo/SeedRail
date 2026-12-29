import React, { useContext, useEffect, useState } from 'react'
import { Terminal, RotateCcw } from 'lucide-react'
import { type ConnectionIssue, isTransient, stopsReading } from './desk_access'
import { meanings, sendRequest, SessionContext } from './desk_client'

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
        const query = new URLSearchParams({ stream, source, limit: '65536', offset: String(offset) })
        const r = await sendRequest<LogChunk>('executions/' + id + '/logs?' + query, session, undefined, abort.signal)
        if (abort.signal.aborted) return
        if (r.source !== source || r.execution_id !== id || r.stream !== stream) throw Error(meanings.runtime_changed)
        const bytes = Uint8Array.from(atob(r.data), (c) => c.charCodeAt(0))
        if (!Number.isSafeInteger(r.next_offset) || r.next_offset !== offset + bytes.length)
          throw Error('日志字节位置不连续，请从头重读。')
        const part = decoder.decode(bytes, { stream: !r.ended })
        setText((old) => (old + part).slice(-131072))
        setLabel(r.ended ? (r.complete ? '读取完成' : '已结束 · 日志不完整') : bytes.length ? '读取中' : '暂无新字节')
        offset = r.next_offset
        if (!r.ended) timer = setTimeout(readChunk, bytes.length ? 50 : 2000)
      } catch (e) {
        if (!abort.signal.aborted) {
          const message = (e as Error).message
          setLabel(message)
          if (stopsReading(e)) {
            setText('')
            return
          }
          const { code, status } = e as ConnectionIssue
          if (
            isTransient(e) ||
            (status === 409 && (code === 'not_dispatched' || code === 'awaiting_worker_record')) ||
            (status === 503 && code === 'worker_offline')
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
