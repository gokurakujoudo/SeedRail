import { definitionJSON } from '../exit_code_json'
import React from 'react'
import type { CalendarSource } from './seed_scope'

export type SeedTemplate = {
  template: string
  head: string
  official: number
  can_run: boolean
  can_read: boolean
  published: number | null
  version: string | null
}
export type SeederInstance = { state: string; version: number; execution: number; current: boolean }
export type SeedRun = {
  origin: string
  runtime_source: string
  parameter_literals: Record<string, string>
  parameters: Record<string, unknown>
  omitted: string[]
  calendar_sources: CalendarSource[]
  version: string
  day: string
  group: string
  official: number
  created: string
  actor: string | null
  target: string
  include: boolean
  reason: string
  count: number
  status: string
  batch?: string
  deadline?: string
  rejection?: string
  actions?: {
    task: string
    version: number | null
    choice: string
    target: number
    execution: number | null
    worker: string | null
  }[]
  instance: SeederInstance | null
  seeder: Record<string, unknown>
}
export type SeedSeries = {
  group: string
  series: string
  template: string
  parameters: Record<string, unknown>
  link: SeedRun | null
  status: string
  history: SeedRun[]
}
export type SeedSchema = {
  enabled: boolean
  task_names: string[]
  identity_parameters: string[]
  parameters: Record<string, { type: string; display_title: string; default: unknown; default_literal?: string }>
}
export type LockedOrigin = Pick<SeedSeries, 'series' | 'template' | 'group' | 'parameters'> & {
  origin: string
  day: string
}
export function displayBindings(run: SeedRun) {
  return Object.fromEntries(
    Object.entries(run.parameters).map(([key, value]) => [
      key,
      typeof value === 'string' ? value : (run.parameter_literals?.[key] ?? value),
    ]),
  )
}
export function ValueGrid({ values }: { values: Record<string, unknown> }) {
  return (
    <dl className="seedValues">
      {Object.entries(values).map(([key, value]) => (
        <div key={key}>
          <dt>{key}</dt>
          <dd>{typeof value === 'string' ? value : definitionJSON(value)}</dd>
        </div>
      ))}
    </dl>
  )
}
