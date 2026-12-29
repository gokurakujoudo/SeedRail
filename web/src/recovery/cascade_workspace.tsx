import React, { useContext, useEffect, useLayoutEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { useQueryClient } from '@tanstack/react-query'
import { GitFork, RotateCcw, X } from 'lucide-react'
import { CascadeRange, CascadeReceipt } from './cascade_panels'
import { type ConnectionIssue, definitelyRefused } from '../desk_access'
import { sendRequest, SessionContext, type TaskKey } from '../desk_client'
import { CascadeReview, type RecoveryOptions } from './cascade_review'
import { matchesSingle, targetSignature, type CascadePlan, type RecoveryTarget } from './cascade_paths'
import './cascade_workspace.css'

type Origin = RecoveryTarget & { disabled: boolean; hidden?: boolean }
type Selection = Origin & { single: boolean; button: HTMLButtonElement }
type Batch = { status: string; recovery?: string; source?: string; request_id?: string }
type Search = { key: TaskKey; start: string; end: string; until?: string }
type Review = { query: Search; plan: CascadePlan; id: string }
const issues: Record<string, string> = {
  no_registered_dates: '所选日期没有已登记的起点，请先 Seed。',
  unavailable_origin: '当前实例不可用，请核对权限和任务类型。',
  stale_recovery: '任务、权限或依赖已变化，请重新预览。',
  deadline_passed: '仍有任务已过最晚启动时刻，请延期或暂停。',
  invalid_range: '请核对起点日期段和追踪截止日。',
  invalid_deadline: '延期超出可用日期范围，请缩短延期时间。',
  missing_deadline: '请填写延期时长或目标时刻。',
  ambiguous_deadline: '只能选择一种延期方式。',
  invalid_selection: '请重新预览并核对选中的执行。',
  unavailable_selection: '所选执行已变化，请重新预览。',
  unselected_parent: '所选任务与起点之间缺少已选路径。',
}

function actionName({ detail }: Origin) {
  return detail?.active_id != null && detail.state !== 'Running' ? '核对本项等待' : '按条件重跑本项'
}

export function CascadeLauncher(props: Origin) {
  const [origin, show] = useState<Selection>()
  const { detail, run, hidden, disabled } = props
  const visible = !hidden && (!detail || detail.can_recover)
  const frozen = disabled || !!run?.stop_pending
  const stale = !visible || frozen || (!!origin && targetSignature(props) !== targetSignature(origin))
  return (
    <>
      {visible && (
        <div className="runActionList cascadeLaunchers">
          {detail && run && (
            <div>
              <button disabled={frozen} onClick={(e) => show({ ...props, single: true, button: e.currentTarget })}>
                <RotateCcw size={14} />
                {actionName(props)}
              </button>
              <small>
                {detail.state === 'Running'
                  ? '先中断原执行，停妥后重查条件。'
                  : detail.active_id == null
                    ? '新开一轮，重新检查时间和依赖。'
                    : run.assignments?.length
                      ? '已有派发记录，请先核对原派发。'
                      : '可沿用时保留执行号和已用重试。'}
              </small>
            </div>
          )}
          <div>
            <button disabled={frozen} onClick={(e) => show({ ...props, single: false, button: e.currentTarget })}>
              <GitFork size={14} />
              级联重跑
            </button>
            <small>按业务日预览影响，再选择起点和下游。</small>
          </div>
        </div>
      )}
      {origin &&
        createPortal(<CascadeWorkspace origin={origin} stale={stale} close={() => show(undefined)} />, document.body)}
    </>
  )
}
type WorkspaceProps = { origin: Selection; stale: boolean; close: () => void }

function CascadeWorkspace({ origin, stale, close }: WorkspaceProps) {
  const { task, source, detail, run } = origin
  const [single, setSingle] = useState(origin.single)
  const dialog = useRef<HTMLDialogElement>(null)
  const session = useContext(SessionContext)
  const client = useQueryClient()
  const [preview, setPreview] = useState<Review>()
  const [busy, setBusy] = useState(false)
  const [issue, setIssue] = useState('')
  const [ticket, setTicket] = useState('')
  const [sent, setSent] = useState('')
  const reading = useRef<AbortController | null>(null)
  const submitted = useRef(false)

  useLayoutEffect(() => {
    const modal = dialog.current!
    modal.showModal()
    return () => {
      reading.current?.abort()
      modal.close()
      if (origin.button.isConnected) origin.button.focus({ preventScroll: true })
    }
  }, [])
  useLayoutEffect(() => {
    if (stale && !sent && !submitted.current) close()
  }, [stale, sent, busy])
  useEffect(() => {
    if (single) void inspect({ key: task, start: task.as_of_date, end: task.as_of_date })
  }, [])

  async function inspect(query: Search) {
    if (stale || reading.current || submitted.current) return
    const controller = new AbortController()
    reading.current = controller
    setIssue('')
    setBusy(true)
    try {
      const plan = await sendRequest<CascadePlan>('cascades/preview', session, query, controller.signal)
      if (plan.source !== source) throw Error('运行库已更换，请重新选择起点。')
      if (single && !matchesSingle(plan, origin)) {
        void client.invalidateQueries()
        throw Error('起点与当前执行不符，请返回详情重新核对。')
      }
      setPreview({ query, plan, id: crypto.randomUUID() })
    } catch (error) {
      const { message, code } = error as Error & { code?: string }
      if (!controller.signal.aborted) setIssue(issues[code ?? message] ?? message)
    } finally {
      reading.current = null
      if (!controller.signal.aborted) setBusy(false)
    }
  }
  function inspectPaths(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault()
    const { start, end, until } = Object.fromEntries(new FormData(e.currentTarget)) as Record<string, string>
    if (!start || !end || end < start || (until && until < end)) {
      setIssue('请完整填写起点日期段，追踪截止日不能早于起点结束日。')
      return
    }
    void inspect({ key: task, start, end, until: until || undefined })
  }
  async function submitSelection(options: RecoveryOptions) {
    if (!preview || stale || submitted.current || busy) return
    const { query, plan, id } = preview
    if (
      single &&
      (!matchesSingle(plan, origin) || options.items.length !== 1 || options.items[0].id !== plan.roots[0])
    ) {
      setPreview(undefined)
      setIssue('仅允许处理原业务日的当前执行，请重新核对。')
      return
    }
    submitted.current = true
    setBusy(true)
    setIssue('')
    try {
      const result = await sendRequest<Batch>('cascades/run', session, {
        ...query,
        ...options,
        token: plan.token,
        request_id: id,
      })
      if (
        (result.source && result.source !== source) ||
        (result.request_id && result.request_id !== id) ||
        !['applied', 'waiting', 'refresh'].includes(result.status)
      ) {
        setSent('unknown')
      } else {
        setTicket(result.recovery ?? '')
        setSent(result.status)
      }
    } catch (error) {
      const { message, code } = error as ConnectionIssue
      const text = code ?? message
      setIssue(issues[text] ?? message)
      if (definitelyRefused(error as ConnectionIssue)) {
        submitted.current = false
        if (['deadline_passed', 'invalid_deadline', 'missing_deadline', 'ambiguous_deadline'].includes(text))
          setPreview({ query, plan, id: crypto.randomUUID() })
        else setPreview(undefined)
      } else setSent('unknown')
    } finally {
      setBusy(false)
      void client.invalidateQueries()
    }
  }
  const title = single ? actionName(origin) : '级联重跑'
  return (
    <dialog
      className={'cascadeDesk' + (single ? ' singleDesk' : '')}
      aria-label={title}
      ref={dialog}
      onCancel={(e) => (submitted.current && busy ? e.preventDefault() : close())}
    >
      <header className="line">
        <h2>{title}</h2>
        <b>{task.task_instance_id}</b>
        {single && run && (
          <strong>
            {task.as_of_date} · v{run.version} #{run.execution_number} · ID {run.execution_id}
          </strong>
        )}
        <button disabled={submitted.current && busy} aria-label={'关闭' + title} onClick={close}>
          <X size={16} />
        </button>
      </header>
      {single && !sent && !submitted.current && (
        <div className="line">
          <span role="status">{busy ? '正在核对当前执行…' : '只处理这一个起点。'}</span>
          {preview && (
            <button
              onClick={() => {
                setSingle(false)
                setPreview(undefined)
                setIssue('')
              }}
            >
              转到级联重跑
            </button>
          )}
          {!preview && !busy && (
            <button onClick={() => void inspect({ key: task, start: task.as_of_date, end: task.as_of_date })}>
              重新预览本项
            </button>
          )}
        </div>
      )}
      {!single && !sent && (
        <CascadeRange
          task={task}
          busy={busy || stale}
          preview={!!preview}
          inspectPaths={inspectPaths}
          adjust={() => {
            setPreview(undefined)
            setIssue('')
          }}
        />
      )}
      {issue && <p role="alert">{issue}</p>}
      {preview && !sent && !stale && (
        <CascadeReview
          plan={preview.plan}
          origin={task}
          initialDate={preview.query.start === preview.query.end ? preview.query.start : task.as_of_date}
          busy={busy}
          submit={submitSelection}
          single={single ? detail : undefined}
          requestId={preview.id}
          close={close}
        />
      )}
      {preview && !sent && submitted.current && stale && <p role="status">已提交，等待原请求 {preview.id} 的回执。</p>}
      {preview && sent && <CascadeReceipt id={preview.id} sent={sent} ticket={ticket} close={close} />}
    </dialog>
  )
}
