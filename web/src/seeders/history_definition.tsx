import React from 'react'
import { DefinitionDiff } from '../version_comparison'
import { ReleaseTable } from '../release/release_table'
import type { RulePair } from '../release/rule_model'

export type Definition = Record<string, unknown> & {
  task_id: string
  deadline?: string
  not_before?: string
  skip_when: boolean
  initial_state: string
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
  before: Definition | null
  after: Definition | null
  downstream: string[]
}

export function HistoryDefinition({ focus, close }: { focus: ProposedTask; close: () => void }) {
  const current = '当前 v' + focus.version
  return (
    <div className="historyDelta">
      <header className="line">
        <b>
          {focus.day} · {focus.task}
        </b>
        <button autoFocus onClick={close}>
          关闭比较
        </button>
      </header>
      {focus.rule_effects && (
        <ReleaseTable
          before={focus.before ? focus.rule_effects.before : undefined}
          after={focus.after ? focus.rule_effects.after : undefined}
          labels={[current, '拟登记版本']}
        />
      )}
      <DefinitionDiff
        added={!focus.before || !focus.after}
        before={focus.before ?? {}}
        after={focus.after ?? focus.before!}
        leftLabel={current}
        rightLabel={focus.after ? '拟登记版本' : current}
      />
    </div>
  )
}
