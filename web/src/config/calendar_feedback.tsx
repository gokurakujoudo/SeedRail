import React from 'react'
import type { ReviewSide } from './review_models'

const reasons = {
  missing: '上游模板不存在',
  inactive: '上游模板未激活',
  disabled: '上游模板已停用',
  restricted: '来源受限',
}

export function CalendarFeedback({ report }: { report: Pick<ReviewSide, 'calendar_sources' | 'unavailable'> }) {
  return (
    <>
      {report.unavailable?.map(({ task, template, reason }, i) => (
        <p key={i}>
          {task} → {template} · {reasons[reason]}，无法核实依赖日期
        </p>
      ))}
      {report.calendar_sources?.map((entry) => (
        <div key={entry.group}>
          <p>
            上游日历 · {entry.group} · {entry.restricted ? '来源受限' : 'main v' + entry.official}
          </p>
          {entry.targets?.map(({ task, target, day }, i) => (
            <p key={i}>
              {task} → {target} · {day}
            </p>
          ))}
        </div>
      ))}
    </>
  )
}
