import React, { useContext, useEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { useQueryClient } from '@tanstack/react-query'
import { GitFork, X } from 'lucide-react'
import { DateControl } from '../date_control'
import { DateRange } from '../date_range'
import { changeView, sendRequest, SessionContext, type TaskKey } from '../desk_client'
import { CascadeReview, type RecoveryOptions } from './cascade_review'
import type { CascadePlan } from './cascade_paths'
import './cascade_workspace.css'

type Origin = { task: TaskKey; source: string; disabled: boolean }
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
export function CascadeLauncher(props: Origin) {
  const [open, show] = useState(false)
  return (
    <>
      <button disabled={props.disabled} onClick={() => show(true)}>
        <GitFork size={14} />
        级联重跑
      </button>
      {open && createPortal(<CascadeWorkspace {...props} close={() => show(false)} />, document.body)}
    </>
  )
}

function CascadeWorkspace({ task, source, disabled, close }: Origin & { close: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null)
  const session = useContext(SessionContext)
  const client = useQueryClient()
  const [preview, setPreview] = useState<Review>()
  const [busy, setBusy] = useState(false)
  const [issue, setIssue] = useState('')
  const [ticket, setTicket] = useState('')
  const [sent, setSent] = useState('')
  useEffect(() => {
    const modal = dialog.current!
    modal.showModal()
    return () => modal.close()
  }, [])
  async function inspectPaths(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault()
    const { start, end, until } = Object.fromEntries(new FormData(e.currentTarget)) as Record<string, string>
    if (!start || !end || end < start || (until && until < end)) {
      setIssue('请完整填写起点日期段，追踪截止日不能早于起点结束日。')
      return
    }
    setIssue('')
    setBusy(true)
    try {
      const query = { key: task, start, end, until: until || undefined }
      const plan = await sendRequest<CascadePlan>('cascades/preview', session, query)
      if (plan.source !== source) throw Error('运行库已更换，请重新选择起点。')
      setPreview({ query, plan, id: crypto.randomUUID() })
    } catch (error) {
      const { message, code } = error as Error & { code?: string }
      const text = code ?? message
      setIssue(issues[text] ?? message)
    } finally {
      setBusy(false)
    }
  }
  async function submitSelection(options: RecoveryOptions) {
    const { query, plan, id } = preview!
    setBusy(true)
    setIssue('')
    try {
      const result = await sendRequest<{ status: string; recovery?: string }>('cascades/run', session, {
        ...query,
        ...options,
        token: plan.token,
        request_id: id,
      })
      setTicket(result.recovery ?? '')
      setSent(result.status)
      void client.invalidateQueries()
    } catch (error) {
      const { message, code } = error as Error & { code?: string }
      const text = code ?? message
      setIssue(issues[text] ?? message)
      // A validation rejection precedes admission. A lost reply may hide a live batch.
      if (['deadline_passed', 'invalid_deadline', 'missing_deadline', 'ambiguous_deadline'].includes(text)) {
        setPreview({ query, plan, id: crypto.randomUUID() })
      } else if (Object.hasOwn(issues, text)) setPreview(undefined)
      else setSent('unknown')
    } finally {
      setBusy(false)
    }
  }
  return (
    <dialog
      className="cascadeDesk"
      aria-label="级联重跑"
      ref={dialog}
      onCancel={(e) => (busy ? e.preventDefault() : close())}
    >
      <header className="line">
        <h2>级联重跑</h2>
        <b>{task.task_instance_id}</b>
        <button disabled={busy} aria-label="关闭级联重跑" onClick={close}>
          <X size={16} />
        </button>
      </header>
      <form onSubmit={inspectPaths} hidden={!!sent}>
        <fieldset disabled={busy || !!preview || disabled}>
          起点业务日
          <DateRange start={task.as_of_date} end={task.as_of_date} startLabel="起点开始日" endLabel="起点结束日" />
          <DateControl title="追踪截止日" name="until" />
          {!preview && <button className="primary">预览影响</button>}
        </fieldset>
        {preview && (
          <button
            type="button"
            disabled={busy}
            onClick={() => {
              setPreview(undefined)
              setIssue('')
            }}
          >
            调整范围
          </button>
        )}
      </form>
      {disabled && <p role="alert">任务数据已过期，请刷新后重试。</p>}
      {issue && <p role="alert">{issue}</p>}
      {!preview && <p>起点为日期段内已登记的同名任务。追踪截止日留空将检查所有已登记下游，不会生成缺失的任务。</p>}
      {preview && !sent && !disabled && (
        <CascadeReview
          plan={preview.plan}
          origin={task}
          initialDate={preview.query.start === preview.query.end ? preview.query.start : task.as_of_date}
          busy={busy}
          submit={submitSelection}
        />
      )}
      {preview && sent && (
        <section className="notice">
          <p>
            {sent === 'applied'
              ? '已生效，请查看本批次的执行进展。'
              : sent === 'waiting'
                ? '等待原执行停止，全部确认后再生效。'
                : sent === 'refresh'
                  ? '目标已变化。请检查中断结果，再重新预览。'
                  : '未取得确认，请先核对原请求，避免重复操作。'}
          </p>
          <p>请求 ID　{preview.id}</p>
          {sent !== 'unknown' && (
            <button
              onClick={() => {
                close()
                changeView({ page: 'overview', tab: 'recoveries', recovery: ticket })
              }}
            >
              总览查看批次
            </button>
          )}
          <button
            onClick={() => {
              close()
              changeView({ page: 'requests', request: preview.id, kind: 'cascade' })
            }}
          >
            查看请求
          </button>
        </section>
      )}
    </dialog>
  )
}
