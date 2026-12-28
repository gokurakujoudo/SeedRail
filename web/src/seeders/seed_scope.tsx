import React from 'react'
import './seed_scope.css'

export type CalendarSource = {
  template: string
  group: string
  restricted?: boolean
  version?: string
  official?: number
  sequence?: number
  targets: { task: string; target: string; day: string }[]
}
export type DayPreview = {
  day: string
  group: string
  target: string
  omitted: string[]
  calendar_sources: CalendarSource[]
  warnings: { task: string; target: string; day: string }[]
}

type ScopeProps = {
  names: string[]
  selected: string[]
  choose: (selection: string[]) => void
}

export function SeedScope({ names, selected, choose }: ScopeProps) {
  const picked = new Set(selected)
  return (
    <section className="seedScope" aria-label="登记任务">
      <header className="line">
        <h3>登记任务</h3>
        <strong>
          已选 {selected.length} / {names.length}
        </strong>
        <button type="button" onClick={() => choose(names)}>
          全选
        </button>
        <button type="button" onClick={() => choose(names.filter((n) => !picked.has(n)))}>
          反选
        </button>
        <button type="button" onClick={() => choose([])}>
          清空
        </button>
        <small>未选的任务保持原状。选择下游不会自动勾选上游。</small>
      </header>
      <div>
        {names.map((n) => (
          <label key={n}>
            <input
              type="checkbox"
              aria-label={'选择任务 ' + n}
              checked={picked.has(n)}
              onChange={() => choose(names.filter((v) => (v === n) !== picked.has(v)))}
            />
            {n === 'seeder' ? 'Seeder · 接续下一业务日' : n}
          </label>
        ))}
      </div>
    </section>
  )
}

export function CalendarRefs({ references }: { references: CalendarSource[] }) {
  return references.map((entry) => (
    <div
      key={entry.group}
      title={entry.restricted ? undefined : entry.template + ' · ' + entry.version + ' · 激活序号 ' + entry.sequence}
    >
      <span>
        上游日历 · {entry.group} · {entry.restricted ? '来源受限' : 'main v' + entry.official}
      </span>
      {entry.targets.map((item, i) => (
        <small key={i}>
          {item.task} ← {item.target} · {item.day}
        </small>
      ))}
    </div>
  ))
}

export function DailyChecks({ days }: { days: DayPreview[] }) {
  const warnings = days.reduce((count, day) => count + day.warnings.length, 0)
  return (
    <section className="dailyChecks" aria-label="每日登记范围">
      {warnings > 0 && (
        <strong>有 {warnings} 项依赖不在当日选择中。若上游尚未登记，必需依赖将等待，ANY 仍可由其他候选满足。</strong>
      )}
      {days.map((day) => (
        <div key={day.day}>
          <b>
            {day.day} · {day.group}
          </b>
          {day.target && !day.omitted.includes('seeder') && <span>接续至 {day.target}</span>}
          {!!day.omitted.length && <span>未选 · {day.omitted.join('、')}</span>}
          <CalendarRefs references={day.calendar_sources} />
          {day.warnings.map((w, i) => (
            <strong key={i}>
              {w.task} ← {w.target} · {w.day} 需另行核对
            </strong>
          ))}
        </div>
      ))}
    </section>
  )
}
