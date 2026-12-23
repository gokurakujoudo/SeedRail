export type ReviewSummary = {
  pr: number
  revision: number
  template: string
  branch: string
  owner: string
  title: string
  reason: string
  version: string
  merged: string | null
  state: string
  pending_update: number
  official: number
  checks: string
  head: string
  draft_stamp: string
}
export type FolderPolicy = {
  path: string
  stamp: string
  folder_id: string
  minimum: number
  blocking: boolean
  minimum_from: string
  blocking_from: string
  local_minimum: number | null
  local_blocking: boolean | null
  impact: { template: string; reviews: number[] }[]
}
export type BusinessSample = { day: string; parameters: Record<string, unknown> }
export type CaseInput = { day: string; text: string; selected: boolean }
export type ReviewSide = {
  enabled?: boolean
  error?: string
  parameters?: Record<string, unknown>
  warnings?: { task: string; target: string; day: string }[]
  preview?: { group: string; date: string; parameters: Record<string, unknown>; tasks: Record<string, unknown>[] }
}
export type PairedReport = { sample: Partial<BusinessSample>; before: ReviewSide; after: ReviewSide; trial?: string }
type ReviewEvent = {
  id: number
  action: string
  created: string
  actor: string
  data: {
    side?: string
    line?: number
    context?: string
    message?: string
    trial?: string
    result?: PairedReport
    official?: number
    policy?: FolderPolicy
    approvals?: string[]
  }
}
export type ReviewRound = {
  revision: number
  official: number
  source: string
  before: string
  cause: string
  samples: BusinessSample[]
  events: ReviewEvent[]
  checks: { attempt: number; finished: string; checker: string; status: string; results: PairedReport[] }[]
}
export type ReviewDetail = ReviewSummary & {
  rounds: ReviewRound[]
  blockers: string[]
  approvals: string[]
  requests: string[]
  policy: FolderPolicy
  latest: { official: number; source: string }
}
export type SaveReview = (action: string, body?: object) => Promise<void>
const messages: Record<string, string> = {
  open: '开放',
  merged: '已合并',
  closed: '已关闭',
  pending: '检查中',
  passed: '检查通过',
  failed: '检查失败',
  partial: '部分失败，合并需备注',
  pending_update: '待作者更新',
  changes_requested: '有人要求修改',
  needs_votes: '等待批准',
  invalid_group_preview: '无法求值，请检查模板、参数和日历',
  dependency_cycle: '依赖成环',
  duplicate_instance_key: '实例键重复',
  date_required: '启用组需要业务日',
  preview_unavailable: '模拟环境不可用',
  preview_timeout: '模拟超时',
  seeder_unavailable: 'Seeder 不可用',
  sensitive_configuration: '检测到疑似敏感内容',
  preview_too_large: '模拟结果过大',
  approve: '批准',
  request_changes: '要求修改',
  withdraw: '撤回决定',
  comment: '评论',
  share_trial: '分享模拟',
  close_review: '关闭 PR',
  merge_review: '合并',
  delete_branch: '关闭并删除支线',
  retry_checks: '重试检查',
  main_changed: '主线前进，旧批准失效',
  resubmit: '作者重新提交',
}
export function describeStatus(code: string) {
  return messages[code] || code
}
export function copySample(sample: Partial<BusinessSample> = {}): CaseInput {
  return { day: sample.day ?? '', text: JSON.stringify(sample.parameters ?? {}), selected: true }
}
export function parseSamples(rows: CaseInput[]) {
  return rows.map(({ day, text }) => {
    let parameters
    try {
      parameters = JSON.parse(text)
    } catch {
      throw Error('请用 JSON 对象填写参数，如 {"portfolio":"A"}。')
    }
    if (!day || !parameters || typeof parameters !== 'object' || Array.isArray(parameters))
      throw Error('请填写业务日和参数对象。')
    return { day, parameters }
  })
}
