import type { VersionSummary } from './config_client'
import type { describeRequirement, TaskKey } from '../desk_client'

type GroupShape = {
  enabled?: boolean
  error?: string
  identity_parameters?: string[]
  task_names?: string[]
  parameters?: Record<string, { type: string }>
}
export type SourceHit = VersionSummary & { active: boolean; pr?: number; line: number; task: string }
export type TaskImpact = {
  key: TaskKey
  version: number
  execution: number
  number?: number
  target: TaskKey
  target_version?: number
  target_number?: number
  state?: string
  required?: Parameters<typeof describeRequirement>[0]
  condition?: string
}
type FutureItem = {
  key: TaskKey
  group: string
  version: number
  day?: string
  after?: string
  paused: boolean
  targets?: { task: string; target: string; day: string }[]
  problem?: string
  conflict?: string
}
export type ImpactReport = {
  before: GroupShape
  after: GroupShape
  official?: number
  restricted: boolean
  truncated: boolean
  references: SourceHit[]
  observation: string
  runtime?: {
    source: string
    observed_at: string
    restricted: boolean
    truncated: boolean
    candidates: TaskImpact[]
    evidence: TaskImpact[]
    future: FutureItem[]
  }
}

export function describeIdentity(group: GroupShape) {
  if (group.error) return '未核实 · ' + group.error
  if (!group.enabled) return '未激活或停用'
  return (
    '(' +
    (group.identity_parameters || []).map((name) => name + ' · ' + group.parameters?.[name]?.type).join(', ') +
    ')'
  )
}
