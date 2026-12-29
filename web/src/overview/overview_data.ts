import type { RecoveryPage } from './recovery_list'
import { isDate, localDate, shiftDay } from '../calendar_values'
import type { RouteState, TaskKey } from '../desk_client'

type SeriesCounts = Record<string, number>
export type OverviewRow = {
  key: TaskKey
  state: string
  version?: number
  state_changed_at?: string | null
  incident?: string
  first?: string
  occurrences?: number
  reason?: string
}
export type ShiftFlow = {
  started: number
  finished: number
  interrupted: number
  replaced: number
  delay_seconds: number | null
  unknown: number
  minutes: { at: string; started: number; finished: number }[]
}
type NodeHealth = {
  name: string
  connected: boolean
  reason?: string
  heartbeat: string
  occupied?: number
  available?: number
  tags?: string[]
  reserved?: number
  blocked_reason?: string
  capacity?: number
}
type EngineHealth = {
  frames: number
  last: [number, string] | null
  samples: number
  since: string
  cycle: string
  decision_ms: number | null
  commit_ms: number | null
  hooks: SeriesCounts
  dispatches: number
  stopping: number
  due: number
  future: number
}
export type OverviewData = {
  recoveries?: RecoveryPage
  source: string
  observed_at: string
  revision: number
  config_at: string
  monitor_at: string
  states: SeriesCounts
  reasons: SeriesCounts
  seeders: SeriesCounts | null
  flow: ShiftFlow | null
  items: OverviewRow[]
  total: number
  pending: number
  outside: number
  workers: NodeHealth[]
  scheduler: EngineHealth | null
  folders: Record<string, string>
}
export const reasonNames: RouteState = {
  retry: '等待重试',
  earliest: '等待最早启动',
  missing: '上游未登记',
  switching: '正在换版',
  stopping: '等待停止确认',
  impossible: '依赖无法满足',
  dependency: '等待上游',
  accepted: '已受理',
  dispatch: '派发在途',
  tags: '标签不符',
  capacity: '无可用容量',
  offline: '匹配节点离线',
  storage_blocked: '存储故障停接',
  reconciling: '节点对账中',
  available: '等待调度',
  mixed: '匹配节点受不同限制',
  unknown: '待核实',
}
export const seriesNames: RouteState = {
  active: '等待接续',
  waiting: '登记中',
  paused: '已暂停',
  broken: '断链',
  disabled: '已停用',
  none: '未建立',
}
export function resolveDates(route: RouteState, today = localDate()) {
  if (isDate(route.start) && isDate(route.end) && route.start <= route.end)
    return { start: route.start, end: route.end }
  return { start: shiftDay(today, -7), end: shiftDay(today, 7) }
}
export function getItemId(row: OverviewRow) {
  return row.key.as_of_date + '/' + row.key.task_instance_id
}
export function showClock(at: string) {
  return at ? new Date(at).toLocaleTimeString('zh-CN', { hour12: false }) : '—'
}
