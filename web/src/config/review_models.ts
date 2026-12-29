import { isDate } from '../calendar_values'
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
export type BusinessSample = {
  skip_reason?: string
  title?: string
  expressions?: Record<string, string>
  day: string
  parameters: Record<string, unknown>
}
export type CaseInput = {
  skip_reason?: string
  title: string
  day: string
  values: { key: string; mode: string; value: string }[]
}
export type ReviewSide = {
  enabled?: boolean
  error?: string
  skipped?: boolean
  unavailable?: { template: string; task: string; reason: 'missing' | 'inactive' | 'disabled' | 'restricted' }[]
  groups?: string[]
  calendar_sources?: {
    group: string
    restricted?: boolean
    official?: number
    version?: string
    targets?: { task: string; target: string; day: string }[]
  }[]
  parameter?: string
  parameters?: Record<string, unknown>
  warnings?: { task: string; target: string; day: string }[]
  preview?: { group: string; date: string; parameters: Record<string, unknown>; tasks: Record<string, unknown>[] }
}
export type PairedReport = { sample: Partial<BusinessSample>; before: ReviewSide; after: ReviewSide; trial?: string }
export type ReviewEvent = {
  id: number
  action: string
  created: string
  actor: string
  data: {
    side?: string
    line?: number
    end_line?: number
    comment_id?: number
    context?: string
    message?: string
    trial?: string
    result?: PairedReport
    official?: number
    activate?: boolean
    policy?: FolderPolicy
    approvals?: string[]
  }
}
export type ReviewRound = {
  activate?: number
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
  invalid_expression: 'LCL 表达式或返回类型错误',
  open: '开放',
  merged: '已合并',
  closed: '已关闭',
  pending: '检查中',
  skipped: '含跳过项，批准需说明',
  upstream_unavailable: '上游日历不可用',
  approval_note_required: '请填写批准跳过的理由',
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
  share_trial: '保存共享情景',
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
  return {
    skip_reason: sample.skip_reason,
    title: sample.title ?? '',
    day: sample.day ?? '',
    values: [
      ...Object.entries(sample.parameters ?? {}).map(([key, item]) => ({
        key,
        mode: typeof item === 'string' ? '文本' : '数值或布尔',
        value: String(item),
      })),
      ...Object.entries(sample.expressions ?? {}).map(([key, value]) => ({ key, mode: 'LCL', value })),
    ],
  }
}

export function parseSamples(rows: CaseInput[]): BusinessSample[] {
  return rows.map(({ title, day, values, skip_reason }) => {
    if (!isDate(day)) throw Error('请选择运行日期。')
    const parameters: Record<string, unknown> = Object.create(null)
    const expressions: Record<string, string> = Object.create(null)
    for (const field of values) {
      const key = field.key.trim(),
        value = field.value
      if (!key || key in parameters || key in expressions) throw Error('请填写不重复的参数名。')
      if (field.mode === 'LCL') {
        if (!value.trim()) throw Error('请填写 ' + key + ' 的 LCL 表达式。')
        expressions[key] = value
      } else if (field.mode === '文本') parameters[key] = value
      else {
        const n = Number(value)
        if (value === 'true' || value === 'false') parameters[key] = value === 'true'
        else if (value.trim() && Number.isFinite(n)) {
          // Keep decimal spelling, signed zero and large integer identities intact through JSON.
          if (Number.isSafeInteger(n) && !/[.eE]/.test(value) && !Object.is(n, -0)) parameters[key] = n
          else expressions[key] = value.trim()
        } else throw Error(key + ' 需要数字、true 或 false。')
      }
    }
    return {
      day,
      parameters,
      ...(skip_reason?.trim() ? { skip_reason: skip_reason.trim() } : {}),
      ...(title.trim() ? { title: title.trim() } : {}),
      ...(Object.keys(expressions).length ? { expressions } : {}),
    }
  })
}

export function listScenarios(round: ReviewRound) {
  const formal = round.checks
    .slice()
    .reverse()
    .flatMap((check, attempt) =>
      check.results.map((report, i) => ({
        id: 'formal:' + check.attempt + ':' + i,
        report,
        title: report.sample.title || '情景 ' + (i + 1),
        origin: (attempt ? '历史检查' : '正式检查') + ' #' + check.attempt,
      })),
    )
  const shared = round.events
    .filter((e) => e.data.result)
    .map((e) => ({
      id: e.data.trial!,
      report: e.data.result!,
      title: e.data.result!.sample.title || '共享情景 #' + e.id,
      origin: e.actor,
    }))
  return [...formal, ...shared]
}
export type ReviewScenario = ReturnType<typeof listScenarios>[number]
export type ReviewAction = (action: string, body?: object, done?: () => void) => Promise<void>
