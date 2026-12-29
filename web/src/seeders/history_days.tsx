import React, { useState } from 'react'
import { ChevronDown, ChevronRight } from 'lucide-react'
import { showTime } from '../desk_client'
import { DailyChecks } from './seed_scope'
import { captions, changes, rowLabel, type Filter, type HistoryPlan, type Metric, type Review } from './history_impact'
import './history_days.css'

export function HistoryContext({
  plan,
  deadline,
  range,
  rechecked,
}: {
  plan: HistoryPlan
  deadline?: string
  range?: boolean
  rechecked?: boolean
}) {
  const { context, changes } = plan
  const previous = new Map(changes?.days.map((item) => [item.day, item.parameters]))
  const added = new Set(changes?.stops_added)
  const removed = new Set(changes?.stops_removed)
  const include = plan.items.some((row) => row.after?.task_id === 'seeder')
  return (
    <div className="historyContext">
      <div className="line">
        <strong>
          {context.origin_day
            ? '参数取自 ' +
              context.origin_day +
              ' · ' +
              (context.origin_official == null ? '主线未记录' : '主线 v' + context.origin_official)
            : '手工输入 · 按日求值'}
        </strong>
        <b>
          本次求值用激活主线 v{context.official} · 激活序号 {context.sequence}
        </b>
        <span>{deadline ? '统一最晚启动 ' + showTime(deadline) : '最晚启动按拟登记定义'}</span>
        <span>{range ? '日期段不改接续' : include ? '含下一业务日接续' : '不改接续'}</span>
      </div>
      {changes ? (
        <div aria-live="polite" className="historyChanges">
          <b>
            重新预览 · 主线 v{changes.official} → v{context.official} · 激活序号 {changes.sequence} → {context.sequence}
          </b>
          {plan.days.map(({ day }) => {
            const value = previous.get(day)
            return (
              value && (
                <span key={day}>
                  {day} · 实参{{ same: '相同', changed: '变化', unknown: '无法核对' }[value]}
                </span>
              )
            )
          })}
          {plan.items.map((row) => (
            <React.Fragment key={row.key}>
              {added.has(row.key) && removed.has(row.key) ? (
                <strong>
                  待停执行已变化 · {rowLabel(row)} · 当前执行 ID {row.execution}
                </strong>
              ) : added.has(row.key) ? (
                <strong>新增待停风险 · {rowLabel(row)}</strong>
              ) : (
                removed.has(row.key) && <span>解除待停风险 · {rowLabel(row)}</span>
              )}
            </React.Fragment>
          ))}
        </div>
      ) : (
        rechecked && <p aria-live="polite">无法对照上次预览。请按当前内容重新核对。</p>
      )}
    </div>
  )
}

const metrics = Object.keys(captions) as Metric[]
type Props = {
  review: Review
  filter?: Filter
  select: (filter: Filter) => void
  disabled: boolean
}

export function HistoryDays({ review, filter, select, disabled }: Props) {
  const initial = review.days.length === 1 && review.days[0].info.warnings.length ? review.days[0].info.day : ''
  const [expanded, expand] = useState(initial)
  const [opened, open] = useState(initial)
  return (
    <section
      className="historyDays"
      aria-label="按业务日核对"
      onKeyDown={(event) => {
        if (event.key !== 'End' && event.key !== 'Home') return
        const buttons = event.currentTarget.querySelectorAll<HTMLButtonElement>('.historyDay > button:first-child')
        event.preventDefault()
        buttons[event.key === 'End' ? buttons.length - 1 : 0]?.focus()
      }}
    >
      <div aria-hidden="true" className="historyDayHead">
        <b>业务日</b>
        {metrics.map((key) => (
          <b key={key}>{captions[key]}</b>
        ))}
        <b>实参与范围</b>
      </div>
      {review.days.map(({ info, count }) => {
        const day = info.day
        const size = changes(count) + count.keep + count.pending
        const marked = filter?.day === day
        const details = expanded === day
        const compact = opened === day
        return (
          <div key={day} className="historyDay" data-open={compact} data-selected={marked}>
            <button
              aria-label={day + ' 全部 ' + size + ' 项'}
              aria-pressed={marked && !filter.metric}
              disabled={disabled}
              onClick={() => select({ day })}
            >
              {day}
            </button>
            <button
              className="dayToggle"
              aria-label={day + ' 按分类筛选'}
              aria-expanded={compact}
              onClick={() => open(compact ? '' : day)}
              disabled={disabled}
            >
              变更 {changes(count)} · 待决定 {count.pending} · 待停 {count.stop}
              {compact ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
            </button>
            {metrics.map((metric) => {
              const active = marked && filter.metric === metric
              const total = count[metric]
              return total || active ? (
                <button
                  key={metric}
                  className="dayMetric"
                  data-risk={['pending', 'stop', 'expired', 'conflict'].includes(metric)}
                  aria-label={day + ' ' + captions[metric] + ' ' + total + ' 项'}
                  aria-pressed={active}
                  disabled={disabled}
                  onClick={() => select({ day, metric })}
                >
                  <span>{captions[metric]}</span>
                  {total}
                </button>
              ) : (
                <span key={metric} className="dayEmpty">
                  <span>{captions[metric]} </span>0
                </span>
              )
            })}
            <button
              className="dayDetail"
              aria-label={day + ' 实参与范围'}
              aria-expanded={details}
              disabled={disabled}
              onClick={() => expand(details ? '' : day)}
            >
              {details ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
              {details ? '收起' : '查看'}
              {info.warnings.length > 0 ? ' · ' + info.warnings.length + ' 条提示' : ''}
            </button>
            {details && (
              <div className="dayInputs">
                <div>
                  当日实参　<code>{info.parameter_text ?? '未记录'}</code>
                </div>
                <DailyChecks days={[info]} />
              </div>
            )}
          </div>
        )
      })}
    </section>
  )
}
