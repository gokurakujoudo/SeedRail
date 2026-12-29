import React, { useState } from 'react'
import { showTime } from '../desk_client'
import { captions, describeCounts, rowLabel, type Entry, type Review } from './history_impact'

function consequence(item: Entry) {
  if (!item.closing) return ''
  if (item.stop) return ' · 等待 Worker 确认停止'
  return ' · 结束旧执行，无在途派发'
}

export function HistoryDecision({
  review,
  busy,
  back,
  finish,
}: {
  review: Review
  busy: boolean
  back: () => void
  finish: () => void
}) {
  const [checked, check] = useState(false)
  const { total, affected } = review
  const retained = review.days
    .filter(({ count }) => count.keep)
    .map(({ info, count }) => info.day + ' 保留 ' + count.keep + ' 项')
  const changing = review.rows
    .filter((row) => row.changing)
    .sort((a, b) => Number(b.stop) - Number(a.stop) || a.row.day.localeCompare(b.row.day))
  return (
    <section className="historyDecision" aria-label="整批影响">
      <div
        className="decisionScroll"
        tabIndex={0}
        ref={React.useCallback((node: HTMLDivElement | null) => node?.focus(), [])}
      >
        <b>整批影响　{describeCounts(total)}</b>
        {!changing.length ? (
          <p>保留原任务，仅记回执</p>
        ) : (
          <>
            {total.stop > 0 && (
              <p className="historyRisk">待停 {total.stop} 项。其他日期的变更也要等所有旧派发结算，才能整批生效。</p>
            )}
            <p>
              将结束旧执行 {total.closing} 项 · 已到启动窗口 {total.eligible} 项（仍需检查依赖和容量） · 预计过期{' '}
              {total.expired} 项 · 可见直接下游 {affected.size} 个任务 ID
            </p>
            <small>
              按 {showTime(new Date(review.now).toISOString())} 估算，实际启动以调度器在新版本生效时的判断为准。
            </small>
            <ul>
              {changing.map((item) => {
                const { row } = item
                return (
                  <li key={row.key} className={item.stop ? 'historyRisk' : ''}>
                    {rowLabel(row)}
                    {row.worker && ' @ ' + row.worker}
                    {item.closing && ' · 执行 ID ' + row.execution}
                    {' · ' + captions[item.action]}
                    {consequence(item)}
                    {item.expired ? ' · 预计过期' : item.eligible ? ' · 已到启动窗口' : ''}
                  </li>
                )
              })}
            </ul>
            {!!affected.size && <p>涉及下游　{Array.from(affected).join('、')}</p>}
            <p>新任务可能立即写入外部系统。已派发的下游保留原证据，不会自动重跑。</p>
          </>
        )}
        {!!retained.length && <small>{retained.join(' · ')}</small>}
      </div>
      <div className="line decisionButtons">
        {!!total.stop && (
          <label>
            <input type="checkbox" disabled={busy} checked={checked} onChange={(e) => check(e.target.checked)} />
            已核对 {total.stop} 条待停执行，整批将等待
          </label>
        )}
        <button disabled={busy} onClick={back}>
          返回选择
        </button>
        <button disabled={busy || (total.stop > 0 && !checked)} className="primary" onClick={finish}>
          确认整批登记
        </button>
      </div>
    </section>
  )
}
