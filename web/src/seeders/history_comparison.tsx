import React, { useLayoutEffect, useRef, useState } from 'react'
import { ArrowLeft } from 'lucide-react'
import { HistoryDefinition, type ProposedTask } from './history_definition'
import { HistoryDays, HistoryContext } from './history_days'
import { HistoryRows } from './history_rows'
import { HistoryDecision } from './history_decision'
import {
  captions,
  changes,
  classify,
  comparable,
  describeCounts,
  impactAt,
  matches,
  rowLabel,
  type Filter,
  type HistoryPlan,
} from './history_impact'
import './history_comparison.css'

export type { HistoryPlan } from './history_impact'
type Props = {
  plan: HistoryPlan
  deadline?: string
  range?: boolean
  rechecked?: boolean
  busy: boolean
  submit: (keys: string[]) => void
  back: () => void
}

export function HistoryComparison(props: Props) {
  const { plan, busy, back } = props
  if (!comparable(plan))
    return (
      <section className="historyCheck">
        <p role="alert">预览缺少有效的比较或待停依据。请确认已更新服务后重新预览。</p>
        <button disabled={busy} onClick={back}>
          调整范围
        </button>
      </section>
    )
  const identity = [plan.source, plan.confirmation, plan.reference, plan.observed_at]
  return <PlanReview key={JSON.stringify(identity)} {...props} />
}

function PlanReview({ plan, busy, submit, back, deadline, range, rechecked }: Props) {
  const [choices, choose] = useState(new Map<string, boolean>())
  const [focus, show] = useState<ProposedTask>()
  const [filter, setFilter] = useState<Filter>()
  const [confirming, confirm] = useState(false)
  const [sent, setSent] = useState(false)
  const [advice, announce] = useState('')
  const [start] = useState(() => performance.now())
  const [now, setTime] = useState(() => Date.parse(plan.observed_at))
  const root = useRef<HTMLElement>(null)
  const heading = useRef<HTMLHeadingElement>(null)
  const compareButton = useRef<HTMLButtonElement | null>(null)
  const clearButton = useRef<HTMLButtonElement>(null)
  const reviewButton = useRef<HTMLButtonElement>(null)
  const destination = useRef<'first' | 'review' | 'filter' | 'heading' | null>('heading')
  const review = impactAt(plan, choices, now)
  const { rows, total } = review
  const visible = rows.filter((item) => matches(item, filter))
  const overlaps = rows.filter((item) => item.row.decision === 'choose')
  const elsewhere = overlaps.length - visible.filter((item) => item.row.decision === 'choose').length
  const conflicts = rows.filter((entry) => entry.conflict)
  const hiddenPending = total.pending - visible.filter((item) => item.action === 'pending').length
  const hiddenConflicts = total.conflict - visible.filter((item) => item.conflict).length
  const disabled = busy || sent || confirming

  const observed = Date.parse(plan.observed_at)
  const estimate = React.useCallback(() => {
    setTime(observed + Math.floor(performance.now() - start))
  }, [observed, start])

  // An exact deadline is still valid. Refresh once on entry and one millisecond
  // after the deadline instead of polling or trusting the user's system clock.
  React.useEffect(() => {
    let nearest = Infinity
    for (const { after } of plan.items) {
      if (!after || after.skip_when || after.initial_state === 'Paused') continue
      const startAt = Date.parse(after.not_before ?? '')
      const endAt = Date.parse(after.deadline ?? '') + 1
      if (startAt > now) nearest = Math.min(nearest, startAt)
      if (endAt > now) nearest = Math.min(nearest, endAt)
    }
    if (!Number.isFinite(nearest)) return
    const delay = nearest - observed - Math.floor(performance.now() - start)
    const timer = window.setTimeout(estimate, Math.min(2147483647, Math.max(1, delay)))
    return () => window.clearTimeout(timer)
  }, [plan, observed, now, start, estimate])

  useLayoutEffect(() => {
    const dest = destination.current
    destination.current = null
    if (dest === 'heading') heading.current!.focus()
    if (dest === 'review') reviewButton.current!.focus()
    if (dest === 'filter') clearButton.current!.focus()
    if (dest === 'first') {
      const row = root.current!.querySelector('tbody tr')
      const target = row?.querySelector<HTMLElement>('input,button') ?? (row as HTMLElement)
      target.focus()
    }
  })

  function inspect(row: ProposedTask, button: HTMLButtonElement) {
    compareButton.current = button
    show(focus === row ? undefined : row)
  }
  function select(next?: Filter) {
    const reset = filter && next?.day === filter.day && next.metric === filter.metric
    show(undefined)
    setFilter(reset ? undefined : next)
    announce('')
    if (!next) destination.current = 'heading'
    const table = root.current!.querySelector('.historyTable')!
    table.scrollTop = 0
    table.scrollLeft = 0
  }
  function locate(metric: 'pending' | 'conflict') {
    const blocking = rows.filter((item) => (metric === 'pending' ? item.action === 'pending' : item.conflict))
    const first = blocking.find((item) => !matches(item, filter)) ?? blocking[0]
    setFilter({ metric, day: first.row.day })
    destination.current = 'first'
    show(undefined)
    announce('')
  }
  function pick(row: ProposedTask, yes: boolean) {
    const next = new Map(choices).set(row.key, yes)
    choose(next)
    if (filter?.metric && !matches(classify(row, next, now), filter)) {
      announce(rowLabel(row) + ' 已移出当前筛选。')
      destination.current = 'filter'
      if (row === focus) show(undefined)
    }
  }
  function all(mode: 'keep' | 'change' | 'invert') {
    choose(
      new Map(overlaps.map(({ row }) => [row.key, mode === 'change' || (mode === 'invert' && !choices.get(row.key))])),
    )
    announce('已调整全批 ' + overlaps.length + ' 项重叠任务。')
    show(undefined)
  }
  function finish() {
    if (busy || sent || total.pending || total.conflict) return
    estimate()
    setSent(true)
    submit(overlaps.filter((item) => item.action === 'manual').map((item) => item.row.key))
  }
  return (
    <section className="historyCheck" ref={root} data-panel={confirming ? 'confirm' : focus ? 'compare' : 'choose'}>
      <header className="line">
        <button disabled={disabled} onClick={back}>
          <ArrowLeft size={14} />
          调整范围
        </button>
        <h2 tabIndex={-1} ref={heading}>
          核对补登记
        </h2>
        <span>{review.days.length} 个业务日</span>
        <b>{describeCounts(total)}</b>
      </header>
      <HistoryContext {...{ plan, deadline, range, rechecked }} />
      <HistoryDays {...{ review, filter, select, disabled }} />
      <div className="historyTools">
        <div className="line" aria-live="polite">
          <b>
            须确认 {overlaps.length} 项 · 待决定 {total.pending} 项
          </b>
          <span>
            当前显示 {visible.length} / {rows.length}
          </span>
          {filter && (
            <>
              <strong>
                {filter.day} · {filter.metric ? captions[filter.metric] : '全部'}
              </strong>
              <button ref={clearButton} disabled={disabled} onClick={() => select()}>
                显示全部
              </button>
              {!!elsewhere && <small>筛选外有 {elsewhere} 项重叠任务，也会一起调整。</small>}
            </>
          )}
          {advice && <small>{advice}</small>}
        </div>
        {!!overlaps.length && (
          <div className="line">
            <button disabled={disabled} onClick={() => all('keep')}>
              全部重叠项保留
            </button>
            <button disabled={disabled} onClick={() => all('change')}>
              全部重叠项换版
            </button>
            <button disabled={disabled} onClick={() => all('invert')}>
              反选全部重叠项
            </button>
          </div>
        )}
      </div>
      <HistoryRows entries={visible} {...{ focus, disabled, pick, inspect }} />
      {focus && (
        <HistoryDefinition
          key={focus.key}
          focus={focus}
          official={plan.context.official}
          close={() => {
            show(undefined)
            compareButton.current?.focus()
          }}
        />
      )}
      {confirming ? (
        <HistoryDecision
          review={review}
          busy={busy || sent}
          finish={finish}
          back={() => {
            destination.current = 'review'
            confirm(false)
            estimate()
          }}
        />
      ) : (
        <footer className="line">
          {(hiddenPending > 0 || hiddenConflicts > 0) && (
            <small>
              筛选外仍有 {hiddenPending} 项待决定、{hiddenConflicts} 项时间冲突
            </small>
          )}
          {!!total.conflict && (
            <p className="invalidWindow" role="alert">
              请调整最晚启动或保留冲突项。{conflicts.map((item) => rowLabel(item.row)).join('、')}
            </p>
          )}
          {!!total.pending && (
            <button disabled={disabled} onClick={() => locate('pending')}>
              定位待决定 {total.pending} 项
            </button>
          )}
          {!!total.conflict && (
            <button disabled={disabled} onClick={() => locate('conflict')}>
              定位时间冲突 {total.conflict} 项
            </button>
          )}
          <button
            className="primary"
            ref={reviewButton}
            disabled={disabled || !!total.pending || !!total.conflict}
            onClick={() => {
              estimate()
              show(undefined)
              confirm(true)
            }}
          >
            核对影响 · {changes(total)} 项
          </button>
        </footer>
      )}
    </section>
  )
}
