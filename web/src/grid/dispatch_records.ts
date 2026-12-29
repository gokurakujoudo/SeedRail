import type { FeedNode, TaskKey } from '../desk_client'
import type { DiagramBookmark } from './interactive_dag'

export type Observation = {
  key: TaskKey
  execution_id: number | null
}
export type DecisionNode = Observation & {
  version: number | null
  execution_number: number | null
  dispatched_at: string | null
  state: string | null
  group: string | null
  switching?: boolean
  varied?: boolean
  conditions_restricted?: boolean
  masked: boolean
  expandable: boolean
  parents: (Observation & {
    used: boolean
    offset: number | null
    observed_state?: string | null
    switching?: boolean
  })[]
}
type Condition = {
  path: number[]
  matched: boolean
  used: boolean
}
export type Candidate = Condition &
  Observation & {
    required: FeedNode['required']
    state: string | null
    version: number | null
    execution_number: number | null
    correction_count: number | null
    corrected_at?: string | null
    corrected_state?: string | null
    reason: 'matched' | 'unmatched' | 'pending' | 'missing' | 'switching'
  }
export type ConditionGroup = Condition & {
  rule: string
  n: number
  matched_count: number
  waiting: number
  settled: boolean
  verdict: 'WAITING' | 'IMPOSSIBLE' | 'SATISFIED'
}
export type DecisionPage = {
  source: string
  revision: number
  access_stamp: string
  observed_at: string
  key: TaskKey
  version: number
  execution_id: number
  execution_number: number
  latest_id: number | null
  dispatched: boolean
  dispatched_at: string | null
  frame: number | null
  bypassed: boolean
  restricted: boolean
  conditions_restricted?: boolean
  truncated: boolean
  total: number
  items: DecisionNode[]
  conditions: (ConditionGroup | Candidate)[]
}
export type TraceTarget = { id: number; mode: 'dispatch' | 'current'; input?: string }
export type TraceVisit = TraceTarget & {
  bookmark: DiagramBookmark
  offset: number
  position?: number
  pageStamp?: number | null
}
export const pageSize = 50
export function getObservationKey({ key, execution_id }: Observation) {
  return { ...key, execution_id }
}
