import React, { useContext, useLayoutEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { GitFork } from 'lucide-react'
import { meanings, SessionContext, useSnapshot } from '../desk_client'
import { DispatchGraph } from './dispatch_graph'
import { getVertexId } from './dag_layout'
import { getObservationKey, pageSize, type DecisionPage, type TraceTarget, type TraceVisit } from './dispatch_records'
import './dispatch_review.css'

function startVisit(target: TraceTarget): TraceVisit {
  return { ...target, offset: 0, bookmark: {} }
}

type ReviewProps = {
  initial: TraceTarget
  source: string
  stamp?: string
  cells?: string
  onClose: () => void
  onReturn?: () => void
}

function QueryStatus({ message, onClose, retry }: { message?: string; onClose: () => void; retry?: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null)
  useLayoutEffect(() => {
    const box = dialog.current!
    box.showModal()
    return () => box.close?.()
  }, [])
  return createPortal(
    <dialog ref={dialog} className="decisionStatus" onCancel={onClose} aria-label="查询判定">
      <span role={message ? 'alert' : 'status'}>{message || '正在读取判定条件…'}</span>
      {retry && <button onClick={retry}>重新读取</button>}
      <button onClick={onClose}>关闭</button>
    </dialog>,
    document.body,
  )
}

export function DispatchReview({ initial, source, stamp, cells = '600', onClose, onReturn }: ReviewProps) {
  const [trail, setTrail] = useState<TraceVisit[]>(() => [startVisit(initial)])
  const visit = trail.at(-1)!
  const previous = trail.slice(0, -1)
  const { id, mode, offset, pageStamp } = visit
  const session = useContext(SessionContext)
  const access = useRef(stamp)
  const params = new URLSearchParams({ source, mode, offset: String(offset), limit: String(pageSize), cells })
  const path = 'executions/' + id + '/dispatch?' + params
  const { data, error, refetch } = useSnapshot<DecisionPage>(path, source)
  // Never join rows across permission changes, attempts, or dispatch frames.
  const changed =
    session.lifetime?.aborted ||
    (stamp && stamp !== access.current) ||
    (data && (!data.access_stamp || (access.current && data.access_stamp !== access.current)))
  // Each response replaces the whole page. History is bound to the first dispatch,
  // while live verdicts must all come from the same runtime revision.
  const observedStamp = mode === 'dispatch' ? data?.frame : data?.revision
  const stale =
    data &&
    (data.execution_id !== id ||
      !Number.isInteger(data.revision) ||
      (pageStamp !== undefined && pageStamp !== observedStamp))
  function setPage(offset: number, position?: number) {
    const pinned = offset === visit.offset ? pageStamp : observedStamp
    setTrail([...previous, { ...visit, input: undefined, offset, position, pageStamp: pinned }])
  }
  useLayoutEffect(() => {
    if (!data || changed || error || stale) return
    access.current ??= data.access_stamp
    // Off-center links carry no condition offsets. Resolve them against their own consumer's tree.
    if (!visit.input) return
    const consumer = data.items.find((item) => item.execution_id === id)!
    const index = consumer.parents.find((p) => getVertexId(getObservationKey(p)) === visit.input)?.offset
    if (index != null) setPage(Math.floor(index / pageSize) * pageSize, index)
  }, [visit.input, data, changed, error, stale])
  if (changed) return <QueryStatus message={meanings.grants_changed} onClose={onClose} />
  if (error || !data) return <QueryStatus message={error?.message} onClose={onClose} />
  if (stale)
    return (
      <QueryStatus
        message="查询期间数据已变更"
        onClose={onClose}
        retry={() => {
          setTrail([...previous, startVisit({ id, mode })])
          if (!offset) void refetch()
        }}
      />
    )
  return (
    <DispatchGraph
      data={data}
      visit={visit}
      onClose={onClose}
      goBack={previous.length ? () => setTrail(previous) : onReturn}
      goTo={(target) => setTrail([...trail, startVisit(target)])}
      setPage={setPage}
    />
  )
}

export function DispatchLauncher({ id, source }: { id: number; source: string }) {
  const [open, setOpen] = useState(false)
  return (
    <>
      <button type="button" onClick={() => setOpen(true)}>
        <GitFork size={14} />
        复盘本次派发
      </button>
      {open && <DispatchReview initial={{ id, mode: 'dispatch' }} source={source} onClose={() => setOpen(false)} />}
    </>
  )
}
