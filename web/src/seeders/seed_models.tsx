import { definitionJSON } from '../exit_code_json'
import React from 'react'
import type { CalendarSource } from './seed_scope'

export type SeedTemplate = {
  template: string
  head: string
  sequence?: number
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
    requires_worker_stop?: boolean
    latest_ever_dispatched?: boolean | null
    sequence?: number | null
    current_priority?: number | null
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
export type LockedOrigin = Pick<SeedSeries, 'series' | 'template' | 'group' | 'parameters'> &
  Pick<SeedRun, 'origin' | 'day' | 'official' | 'version' | 'runtime_source'>
export function displayBindings(run: SeedRun) {
  return Object.fromEntries(
    Object.entries(run.parameters).map(([key, value]) => [
      key,
      typeof value === 'string' ? value : (run.parameter_literals?.[key] ?? value),
    ]),
  )
}
export function currentBindings(group: SeedSeries) {
  const row = group.link || group.history[0]
  return row ? displayBindings(row) : group.parameters
}

export function showValues(parameters: Record<string, unknown>) {
  return (
    Object.entries(parameters)
      .map(([key, value]) => key + '=' + String(value))
      .join(' · ') || '无参数'
  )
}

export function matchesOrigin(origin: LockedOrigin | undefined, selected: SeedSeries | undefined, source: string) {
  if (
    !origin ||
    !selected ||
    origin.runtime_source !== source ||
    selected.series !== origin.series ||
    selected.template !== origin.template
  )
    return false
  const run = selected.history.find((row) => row.origin === origin.origin)
  if (
    !run ||
    run.day !== origin.day ||
    run.runtime_source !== source ||
    run.version !== origin.version ||
    run.official !== origin.official ||
    run.group !== origin.group
  )
    return false
  const current = displayBindings(run)
  return (
    Object.keys(current).length === Object.keys(origin.parameters).length &&
    Object.entries(origin.parameters).every(
      ([key, value]) => Object.hasOwn(current, key) && Object.is(value, current[key]),
    )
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
