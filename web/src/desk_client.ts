import { useQuery } from '@tanstack/react-query'
import { createContext, useContext } from 'react'
export type TaskKey = { task_instance_id: string; as_of_date: string }
export type DeskSession = {
  principal: string
  csrf: string
  rights: string[]
  folders?: Record<string, string[]>
  expires_at: number
  must_change: boolean
}
export type FeedNode = { target?: TaskKey; required?: string; rule?: string; n?: number; children?: FeedNode[] }
export type InputFact = {
  key: TaskKey
  state: string
  execution_id: number
  execution_number?: number
  required?: string
  task_instance_version?: number
}
export function showExecution(number?: number) {
  return number ? '#' + number : '—'
}
export function executionTitle(id?: number) {
  return id ? '全局执行 ID：' + id : undefined
}
export function showEvidence(fact: InputFact) {
  const hit = fact.required ? fact.required === fact.state : ['Success', 'Skipped'].includes(fact.state)
  return [
    hit ? '命中' : '参与计数',
    fact.state ?? '未登记',
    fact.task_instance_version != null ? 'v' + fact.task_instance_version : '',
    fact.execution_id ? showExecution(fact.execution_number) : '',
  ]
    .filter(Boolean)
    .join(' ')
}
export type TaskRecord = {
  key: TaskKey
  source: string
  version: number
  priority?: number | null
  limited?: boolean
  restricted?: boolean
  owner?: string
  group: string
  active_id: number
  latest_id: number
  state: string
  reason: string
  actions: string[]
  not_before: string
  retry_at: string
  deadline: string
  workers: WorkerRecord[]
  dependencies?: FeedNode
  decision?: { verdict: string; evidence: InputFact[] }
  best_result?: { state: string; execution_id: number; task_instance_version: number }
}
export type ExecutionFact = {
  version_created_at?: string
  version_origin?: string
  priority_summary?: Record<string, number>
  definition?: {
    depends?: FeedNode
    expected_exit_codes?: number[] | null
    parameters: Record<string, unknown>
    task_id: string
    argv: string[] | null
    template: string
    group: string
    version: string
    not_before: string
    deadline: string
    scope: string[]
    submission?: string
  }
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
export type RouteState = Record<string, string>
export const SessionContext = createContext<DeskSession>(null!)
export const actions: RouteState = {
  pause: '暂停',
  resume: '恢复',
  cancel: '取消执行',
  skip: '跳过',
  mark_as_ready: '直接放行',
  force_rerun: '强制重跑',
  abolish: '废弃成功结果',
  temporary: '新建临时任务',
}
export const meanings: RouteState = {
  history_changed: '原任务或派发已变化，请返回重新预览',
  version_pending: '选中的业务日正在换版，请等待完成后重试',
  empty_window: '日期段内没有该组的业务日',
  inverted_window: '所选任务最晚启动早于最早启动，请调整截止时间或换版范围',
  scheduler_unavailable: '无法连接 Scheduler，请稍后核对登记回执',
  invalid_range: '请核对起止业务日，日期段内不能生成接续 Seeder',
  request_changed: '请求内容已改变，请重新预览',
  folder_conflict: '任务与其他目录存在权限冲突，请核对登记范围',
  invalid_deadline: '请填写带时区的最晚启动时间',
  invalid_selection: '请核对要换版的任务',
  unknown_worker: '节点不可见，请返回列表',
  series_changed: '当前模板会改变已保存参数。如需新建编排，请使用手工 Seed。',
  inactive_group: '任务组未激活或已禁用，不能执行 Seed',
  seeder_changed: 'Seeder 已变化，请刷新后重新确认',
  invalid_group_preview: '请核对模板、运行参数及业务日期',
  main_changed: '主线版本已变化，请刷新后重新选择',
  session_expired: '会话已过期，请重新登录',
  invalid_csrf: '会话已变更，请重新登录',
  login_changed: '密码已更新，请重新登录',
  grants_changed: '权限已变更，请刷新视图',
  login_required: '请重新登录',
  invalid_login: '用户名或密码不正确',
  login_throttled: '尝试次数过多，请稍后再登录',
  password_length: '密码长度须为 12 至 256 个字符',
  unchanged_password: '新密码必须与原密码不同',
  invalid_input: '请检查填写的内容',
  permission_denied: '没有执行此操作的权限',
  temporary_owner_required: '临时任务仅允许创建者或管理员操作',
  runtime_changed: '运行库已更换，请返回列表重新选择',
  unknown_instance: '上游实例尚未登记',
  unknown_operation: '未找到请求，请先核对历史',
  preview_unavailable: '无法访问此预览',
  worker_offline: '原 Worker 已离线',
  not_dispatched: '尚未派发',
  stream_unavailable: '日志文件不存在',
  awaiting_worker_record: '正在等待 Worker 建档',
  worker_record_missing: '执行已结束，Worker 没有对应的日志记录',
  log_offset_beyond_end: '日志已截断，请从头重读',
  scheduler_unreachable: '无法连接 Scheduler',
  offline: '离线',
  available: '可接单',
  full: '满载',
  storage_blocked: '存储故障，已停接',
  reconciling: '对账中',
  tag_mismatch: '标签不匹配',
  waiting_for_worker: '等待可用 Worker',
  dispatched: '已派发，等待受理',
  accepted: '已受理',
  switching: '正在换版',
  not_before: '等待最早启动时刻',
  retry_at: '等待重试时刻',
  pending_lookup: '待核对',
  confirmation_required: '未受理，等待人工确认',
  stopping: '等待停止确认',
  stop_resolved: '已确认执行结束',
  rejected: '已拒绝',
}
export function showText(value: string) {
  return meanings[value] || value
}
export function showTime(value: string) {
  return value ? new Date(value).toLocaleString('zh-CN', { hour12: false }) : '—'
}
export function canAccess(s: DeskSession, right: string) {
  const grants = [...s.rights, ...Object.values(s.folders ?? {}).flat()]
  const read = ['audit', 'task_execute', 'task_view', 'one_off_task_execute']
  if (right === 'accounts') return s.principal === 'admin' || s.rights.includes('audit')
  if (right === 'workers' || right === 'view') return grants.some((r) => read.includes(r))
  if (right === 'config_view') return grants.some((r) => r.startsWith('task_group_config_') || r === 'audit')
  if (right === 'seeders') return grants.some((r) => r === 'task_execute' || r === 'audit')
  return grants.includes(right === 'temporary' ? 'one_off_task_execute' : right)
}
export function changeView(route: RouteState) {
  location.hash = new URLSearchParams(route).toString()
}
export function openTask(key: TaskKey, source: string, params: RouteState = {}, execution?: number, version?: number) {
  changeView({
    ...params,
    page: 'tasks',
    id: key.task_instance_id,
    date: key.as_of_date,
    source,
    run: execution ? String(execution) : '',
    runVersion: !execution && version != null ? String(version) : '',
  })
}
export function readRoute(): RouteState {
  return Object.fromEntries(new URLSearchParams(location.hash.slice(1)))
}
export function notifyTabs(kind: string) {
  if (typeof BroadcastChannel != 'undefined') {
    const channel = new BroadcastChannel('seedrail')
    channel.postMessage(kind)
    channel.close()
  }
}
export async function sendRequest<T>(
  path: string,
  session?: DeskSession,
  body?: unknown,
  signal?: AbortSignal,
): Promise<T> {
  let reply: Response
  try {
    reply = await fetch('/v1/' + path, {
      method: body === undefined ? 'GET' : 'POST',
      body: JSON.stringify(body),
      headers: { 'Content-Type': 'application/json', ...(session ? { 'X-SeedRail-CSRF': session.csrf } : {}) },
      cache: 'no-store',
      signal,
    })
  } catch {
    throw Error('连接中断，请核对请求记录')
  }
  const data = await reply.json()
  if (!reply.ok) {
    if (session && !path.startsWith('session') && [401, 403].includes(reply.status))
      window.dispatchEvent(new Event('verify-session'))
    const fields = data.fields?.map((x: string[]) => x.join('.')).join('、')
    throw Error((showText(data.code) || '服务请求失败') + (fields ? ' · ' + fields : ''))
  }
  return data
}
export function useSnapshot<T>(path: string, source?: string, interval = 4000, enabled = true) {
  const session = useContext(SessionContext)
  return useQuery({
    enabled,
    queryKey: [path, source, session.principal, session.rights, session.folders],
    queryFn: async ({ signal }) => {
      const data = await sendRequest<T>(path, session, undefined, signal)
      if (source && (data as ViewPage<unknown>).source !== source) throw Error(meanings.runtime_changed)
      return data
    },
    retry: false,
    refetchInterval: interval,
    gcTime: 0,
  })
}
