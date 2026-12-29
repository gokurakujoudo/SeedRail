import { isDate } from '../calendar_values'
import type { TaskKey } from '../desk_client'
import { identity, type Condition, type Effect, type Side } from './rule_model'

type Fields = Record<string, unknown>
const terminal = new Set([
  'Success',
  'ManuallySucceeded',
  'Failure',
  'Error',
  'Overdue',
  'Abolished',
  'Cancelled',
  'Skipped',
])
const states = new Set([
  ...terminal,
  'Initialized',
  'Paused',
  'WaitTime',
  'WaitDependency',
  'Ready',
  'Running',
  'Interrupted',
])
const normal = new Set(['Success', 'Failure', 'Skipped'])
const outcomes = new Set([...normal, 'Error'])

function fields(value: unknown): value is Fields {
  return value !== null && typeof value === 'object' && !Array.isArray(value)
}

function text(value: unknown): value is string {
  return typeof value === 'string' && value.trim().length > 0
}

function position(value: unknown): value is number {
  return typeof value === 'number' && Number.isSafeInteger(value) && value >= 0
}

function key(value: unknown): value is TaskKey {
  return fields(value) && text(value.task_instance_id) && text(value.as_of_date) && isDate(value.as_of_date)
}

function decision({ verdict, settled }: Fields) {
  if (verdict === null) return settled === null
  if (verdict === 'WAITING') return settled === false
  return (verdict === 'SATISFIED' || verdict === 'IMPOSSIBLE') && typeof settled === 'boolean'
}

function terminalList(value: unknown) {
  return Array.isArray(value) && value.length > 0 && value.every((item) => terminal.has(item))
}

function requirement(value: unknown) {
  if (value === null || value === 'SuccessGroup' || value === 'FailureGroup') return true
  return typeof value === 'string' ? terminal.has(value) : terminalList(value)
}

function condition(value: unknown): value is Condition {
  if (!fields(value) || !decision(value) || !Array.isArray(value.path) || !value.path.every(position)) return false
  if ((value.rule === 'LEAF' || value.rule === 'EXACTLY_N') && value.settled === false && value.verdict !== 'WAITING')
    return false
  if (value.rule === 'LEAF') {
    const { target, local, accepts, required, outcome, effective_state: state } = value
    return (
      value.n === null &&
      key(target) &&
      typeof local === 'boolean' &&
      terminalList(accepts) &&
      requirement(required) &&
      (outcome == null || (text(outcome) && outcomes.has(outcome))) &&
      (state == null || (text(state) && states.has(state)))
    )
  }
  const leafFields = ['target', 'local', 'accepts', 'required', 'outcome', 'effective_state']
  if (leafFields.some((name) => name in value)) return false
  if (value.rule === 'ALL' || value.rule === 'ANY') return value.n === null
  return (value.rule === 'AT_LEAST_N' || value.rule === 'EXACTLY_N') && position(value.n)
}

function conditions(value: unknown): value is Condition[] {
  if (!Array.isArray(value) || !value.every(condition)) return false
  const children = new Map<string, number | null>()
  for (const row of value) {
    const path = row.path.join('.')
    if (children.has(path)) return false
    if (value.length > 1 && row.path.length) {
      const parent = row.path.slice(0, -1).join('.')
      const count = children.get(parent)
      if (count == null) return false
      children.set(parent, count + 1)
    }
    children.set(path, row.rule === 'LEAF' ? null : 0)
  }
  return value.every((row) => row.rule === 'LEAF' || (children.get(row.path.join('.')) ?? 0) >= Math.max(1, row.n ?? 0))
}

function exitCodes(value: unknown) {
  return (
    value === null ||
    (Array.isArray(value) && value.length > 0 && value.every((code) => text(code) && /^-?\d+$/.test(code)))
  )
}

function examples(value: unknown) {
  return (
    fields(value) &&
    ['0', '2', '3', '99'].every((code) => Object.hasOwn(value, code)) &&
    Object.values(value).every((result) => text(result) && normal.has(result))
  )
}

function task(value: unknown): value is Effect {
  return (
    fields(value) &&
    text(value.task_id) &&
    position(value.index) &&
    key(value.key) &&
    exitCodes(value.allowed) &&
    examples(value.examples) &&
    (value.initial_state === 'Initialized' || value.initial_state === 'Paused') &&
    typeof value.seeder === 'boolean' &&
    typeof value.skip_when === 'boolean' &&
    typeof value.restricted === 'boolean' &&
    conditions(value.conditions) &&
    (!value.restricted || value.conditions.length === 0)
  )
}

export function isRuleSide(value: unknown): value is Side {
  if (!fields(value) || typeof value.available !== 'boolean' || !decision(value)) return false
  const { tasks, reason, format_version: version, interpreter } = value
  if (version !== undefined && version !== 1) return false
  if (interpreter !== undefined && !text(interpreter)) return false
  if (reason !== null && (!text(reason) || Object.hasOwn(Object.prototype, reason))) return false
  if (!Array.isArray(tasks) || !tasks.every(task)) return false
  if (!value.available) return tasks.length === 0 && reason !== null && value.verdict === null
  const keys = new Set(tasks.map((item) => identity(item.key)))
  const names = new Set(tasks.map((item) => item.task_id))
  return keys.size === tasks.length && names.size === tasks.length
}
