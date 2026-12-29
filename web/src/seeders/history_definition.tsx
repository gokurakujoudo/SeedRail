import React from 'react'
import { DefinitionDiff } from '../version_comparison'
import { ReleaseTable } from '../release/release_table'
import { definitionJSON } from '../exit_code_json'
import type { RulePair } from '../release/rule_model'
import { showTime } from '../desk_client'

export type Definition = Record<string, unknown> & {
  task_id: string
  deadline?: string
  not_before?: string
  skip_when: boolean
  initial_state: string
  argv?: string[] | null
  priority?: number
  parameter_text?: string
}
export type ProposedTask = {
  rule_effects?: RulePair
  day: string
  task: string
  key: string
  version: number | null
  state: string
  updated: string
  execution: number | null
  worker: string | null
  same: boolean
  decision: 'choose' | 'replace' | 'keep' | 'add'
  reason: string
  execution_number?: number
  outcome?: string
  latest_execution_id?: number
  deadline_override?: string | null
  invalid_window?: boolean
  requires_worker_stop: boolean
  current_priority: number | null
  latest_ever_dispatched: boolean | null
  before: Definition | null
  after: Definition | null
  downstream: string[]
}

function visible(value: Definition | null, restricted: boolean) {
  if (!value) return {}
  const fields: Record<string, unknown> = {}
  for (const key of [
    'task_id',
    'group',
    'template',
    'depends',
    'tags',
    'initial_state',
    'skip_when',
    'retries',
    'retry_delay',
    'timeout',
    'deadline',
    'not_before',
    'expected_exit_codes',
  ]) {
    if (Object.hasOwn(value, key)) fields[key] = value[key]
  }
  if (restricted) {
    delete fields.depends
    fields.restricted = true
  }
  if (value.task_id !== 'seeder') fields.argv = value.argv
  if (value.priority != null) fields.registered_priority = value.priority
  fields.parameters = value.parameter_text ? { 完整实参: value.parameter_text } : value.parameters
  return fields
}

function ArgChanges({ left, right }: { left: string[]; right: string[] }) {
  const positions = Array.from({ length: Math.max(left.length, right.length) }, (_, i) => i).filter(
    (i) => left[i] !== right[i],
  )
  if (!positions.length) return null
  return (
    <ul className="historyArgs">
      {positions.map((i) => {
        const change =
          i >= left.length
            ? '新增 ' + JSON.stringify(right[i])
            : i >= right.length
              ? '移除 ' + JSON.stringify(left[i])
              : JSON.stringify(left[i]) + ' → ' + JSON.stringify(right[i])
        return (
          <li key={i}>
            {i ? '参数 ' + i : '可执行文件'} · {change}
          </li>
        )
      })}
    </ul>
  )
}

export function HistoryDefinition({
  focus,
  official,
  close,
}: {
  focus: ProposedTask
  official?: number
  close: () => void
}) {
  const current = '当前实例 v' + focus.version
  const proposed = (focus.before ? '拟登记版本' : '拟登记 v0') + (official ? ' · 激活主线 v' + official : '')
  const restricted = !!(focus.before?.restricted || focus.after?.restricted)
  const before = visible(focus.before, restricted)
  const after = visible(focus.after, restricted)
  const both = !!focus.before && !!focus.after
  const hidden = both && !focus.same && definitionJSON(before) === definitionJSON(after)
  return (
    <section
      className="historyDelta"
      aria-label="登记定义"
      onKeyDown={(event) => {
        if (event.key === 'Escape') {
          event.stopPropagation()
          close()
        }
      }}
    >
      <header className="line">
        <b>
          {focus.day} · {focus.task}
        </b>
        <button autoFocus onClick={close}>
          关闭比较
        </button>
      </header>
      {focus.before && (
        <p>
          优先级 · {focus.execution != null ? '当前执行' : '最近执行'} {focus.current_priority ?? '未知'} · 版本{' '}
          {focus.before.priority ?? '未知'}
          {focus.after && ' · 拟登记 ' + (focus.after.priority ?? '未知')}
        </p>
      )}
      {focus.deadline_override && <p>原执行单独截止 {showTime(focus.deadline_override)}，换版后不继承。</p>}
      {hidden && <p className="invalidWindow">还有不可展示的差异。</p>}
      {focus.rule_effects && (
        <ReleaseTable
          before={focus.before ? focus.rule_effects.before : undefined}
          after={focus.after ? focus.rule_effects.after : undefined}
          labels={[current, proposed]}
        />
      )}
      {Array.isArray(before.argv) && Array.isArray(after.argv) && <ArgChanges left={before.argv} right={after.argv} />}
      <DefinitionDiff
        added={!both}
        before={before}
        after={focus.after ? after : before}
        leftLabel={current}
        rightLabel={focus.after ? proposed : current}
      />
    </section>
  )
}
