import React, { useLayoutEffect, useRef, useState } from 'react'
import {
  openTask,
  readRoute,
  showExecution,
  showTime,
  type ExecutionFact,
  type TaskKey,
  type TaskRecord,
  type RouteState,
} from './desk_client'
import './execution_target.css'

export function sameTask(key: TaskKey | undefined, task: TaskKey) {
  return key?.task_instance_id === task.task_instance_id && key.as_of_date === task.as_of_date
}

// A revision may also change because another task ran. Verify the actual
// assignment and result instead of requiring simultaneous observations.
export function currentAttempt(detail: TaskRecord | undefined, runs: ExecutionFact[] | undefined) {
  const latest = runs?.at(-1)
  if (
    !detail ||
    detail.limited ||
    !latest ||
    latest.execution_id !== detail.latest_id ||
    latest.version !== detail.version ||
    latest.state !== detail.state ||
    (latest.instance_state !== undefined && latest.instance_state !== detail.state) ||
    (latest.corrections && detail.correction_count != null && latest.corrections.length !== detail.correction_count) ||
    (detail.active_id == null
      ? !latest.finished_at
      : detail.active_id !== latest.execution_id || !!latest.finished_at) ||
    (detail.active_id != null &&
      latest.dispatch_priority != null &&
      detail.priority != null &&
      latest.dispatch_priority !== detail.priority)
  )
    return
  return latest
}

export function useRunSelection(
  task: TaskKey,
  source: string,
  route: RouteState,
  back: RouteState,
  viewing: ExecutionFact | undefined,
  latest: number | undefined,
  reload: () => Promise<ExecutionFact | undefined>,
) {
  const [busy, check] = useState(false)
  const [message, explain] = useState('')
  const [previous, remember] = useState<number>()
  const heading = useRef<HTMLHeadingElement>(null)
  const focus = useRef<number>(0)
  const reading = useRef(0)
  useLayoutEffect(() => {
    if (viewing?.execution_id === focus.current) {
      heading.current?.focus({ preventScroll: true })
      focus.current = 0
    }
  }, [viewing?.execution_id])
  useLayoutEffect(() => {
    check(false)
    explain('')
    return () => {
      reading.current++
    }
  }, [route.run, route.runVersion])

  async function select(id: number, receipt = false) {
    if (busy) return
    if (id === viewing?.execution_id) {
      heading.current?.focus({ preventScroll: true })
      return
    }
    const before = viewing?.execution_id
    if (id === latest && !receipt) {
      const token = ++reading.current
      const url = location.hash
      check(true)
      explain('')
      const fresh = await reload()
      if (token !== reading.current) return
      check(false)
      if (location.hash !== url || readRoute().run !== route.run) return
      if (!fresh) {
        explain('数据更新中，请重新核对详情和执行历史。')
        return
      }
      if (fresh.execution_id !== id) {
        explain('已出现 ID ' + fresh.execution_id + '，请重新核对。')
        return
      }
      remember(before)
    } else remember(undefined)
    focus.current = id
    const origin = route.overviewBack
      ? { ...back, overviewBack: route.overviewBack, seenVersion: route.seenVersion || '' }
      : back
    openTask(task, source, origin, id)
  }
  return { busy, message, previous, select, heading }
}
function label(run: ExecutionFact) {
  return 'v' + run.version + ' ' + showExecution(run.execution_number) + ' · ID ' + run.execution_id + ' · ' + run.state
}
export function ExecutionTarget({
  detail,
  viewing,
  target,
  selection,
  ready,
  stale,
}: {
  detail: TaskRecord
  viewing?: ExecutionFact
  target?: ExecutionFact
  selection: ReturnType<typeof useRunSelection>
  ready: boolean
  stale: boolean
}) {
  const { key, latest_id, active_id, retry_at } = detail
  const current = target && viewing?.execution_id === latest_id
  const controls = detail.actions.length > 0 || detail.can_recover
  const mismatch = ready && !target
  return (
    <section className="executionTarget" aria-label="执行定位">
      <span className="targetKey">
        {key.task_instance_id} · {key.as_of_date}
      </span>
      {viewing && !current && (
        <h3 tabIndex={-1} ref={selection.heading} data-execution={viewing.execution_id}>
          正在查看　{label(viewing)}
        </h3>
      )}
      {target && (
        <h3 tabIndex={-1} ref={current ? selection.heading : undefined} data-execution={latest_id}>
          {current ? '正在查看当前执行' : '当前目标'}　{label(target)}
          {active_id == null ? <span>最近执行 · 已结束</span> : retry_at && <span>重试 {showTime(retry_at)}</span>}
        </h3>
      )}
      <div aria-live="polite">
        {mismatch
          ? '数据更新中，详情与执行历史尚未一致。'
          : viewing && !current && target
            ? '已有新执行 ID ' + latest_id + (controls ? '，要操作当前实例，请先转到当前。' : '，当前视图保持不变。')
            : null}
      </div>
      {!mismatch && selection.message && <p role="status">{selection.message}</p>}
      {target && viewing && !current && (
        <button disabled={stale || selection.busy} onClick={() => selection.select(latest_id)}>
          {selection.busy ? '核对中…' : '转到当前'}
        </button>
      )}
      {current && selection.previous && selection.previous !== latest_id && (
        <button className="textButton" onClick={() => selection.select(selection.previous!)}>
          回看 ID {selection.previous}
        </button>
      )}
    </section>
  )
}
