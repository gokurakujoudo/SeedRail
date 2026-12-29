import type { FeedNode, InputFact, TaskKey } from './desk_client'

export type TaskRecord = {
  key: TaskKey
  source: string
  version: number
  priority?: number | null
  limited?: boolean
  restricted?: boolean
  owner?: string
  group: string
  active_id: number | null
  normal_retries?: number
  remaining_retries?: number | null
  registered_deadline?: string | null
  latest_id: number
  can_recover?: boolean
  state: string
  reason: string
  actions: string[]
  not_before: string
  retry_at: string
  deadline: string
  workers: WorkerRecord[]
  dependencies?: FeedNode
  decision?: { verdict: string; evidence: InputFact[] }
  correction_count?: number
  outcome?: string
  release_candidates?: TaskKey[]
  state_changed_at?: string
}
export type RepairObservation = {
  source: string
  execution_id: number
  latest_id: number
  state: string
  correction_count: number
}
export type ExecutionFact = {
  dispatch_seq?: number
  instance_state?: string | null
  dispatch_priority?: number
  repair?: RepairObservation
  repair_timeout?: number | null
  repair_blocked?: boolean
  repair_links?: { key: TaskKey; execution_id: number; execution_number: number; version: number; state: string }[]

  version_created_at?: string
  version_origin?: string
  priority_summary?: Record<string, number>
  definition?: {
    depends?: FeedNode
    expected_exit_codes?: (number | bigint)[] | null
    parameters: Record<string, unknown>
    task_id: string
    argv: string[] | null
    template: string
    group: string
    version: string
    not_before: string
    deadline: string
    scope: string[]
    tags?: string[]
    submission?: string
  }
  outcome?: string | null
  corrections?: { principal: string; at: string; reason: string; previous: string; state: string }[]
  manual_action?: string
  dispatched_at?: string
  restricted?: boolean
  execution_id: number
  execution_number?: number
  version: number
  worker: string
  state: string
  started_at: string
  finished_at: string
  exit_code: number
  stop_pending: boolean
  inputs: InputFact[]
  reason: string
  assignments: { worker: string; dispatch_seq: number }[]
}
export type WorkerRecord = {
  name: string
  tags: string[]
  connected: boolean
  reason: string
  blocked_reason: string
  heartbeat: string
  capacity: number
  reserved: number
  occupied: number
  available: number
}
export type ViewPage<T> = { total: number; items: T[]; revision: number; observed_at: string; source: string }
export type DeskReceipt = {
  repair?: RepairObservation
  previous_state?: string
  state?: string
  processed_at?: string
  expected_version?: number
  version?: number
  can_reconfirm?: boolean
  priority?: number
  previous_priority?: number
  remaining_retries?: number
  key: TaskKey
  request_id: string
  status: string
  reason: string
  source: string
  action: string
  execution_id: number
  execution_number?: number
  execution?: ExecutionFact
  definition?: Record<string, unknown>
  preview_id?: string
}
export type DeskEvent = {
  principal: string
  operation: string
  at: string
  result: string
  seq: number
  request_id: string
  execution_id: number
  execution_number?: number
  task_instance_id: string
  as_of_date: string
  context: string
}
