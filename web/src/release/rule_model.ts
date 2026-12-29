import type { TaskKey } from '../desk_client'

export type RuleLocation = { pr: number; revision: number; scenario_id: string }
export type Input = TaskKey & { exit_code?: string; exception?: string; state?: string }
export type RuleQuery = RuleLocation & { task_id?: string; downstream?: TaskKey; inputs?: Input[] }
type Verdict = 'WAITING' | 'SATISFIED' | 'IMPOSSIBLE' | null
type Decision = { verdict: Verdict; settled: boolean | null }
export type Condition = Decision & {
  path: number[]
  rule: 'ALL' | 'ANY' | 'AT_LEAST_N' | 'EXACTLY_N' | 'LEAF'
  n: number | null
  target?: TaskKey
  local?: boolean
  accepts?: string[]
  required?: string | string[] | null
  outcome?: string | null
  effective_state?: string | null
}
export type Effect = {
  task_id: string
  index: number
  key: TaskKey
  allowed: string[] | null
  examples: Record<string, string>
  seeder: boolean
  initial_state: string
  skip_when: boolean
  restricted: boolean
  conditions: Condition[]
}
export type Side = Decision & {
  available: boolean
  reason: string | null
  tasks: Effect[]
  interpreter?: string
  format_version?: number
}
export type RulePair = { before?: Side; after?: Side }
export type RuleReport = RuleLocation & {
  format_version: number
  interpreter: string
  task_id: string | null
  downstream?: TaskKey | null
  before: Side
  after: Side
}

const states: Record<string, string> = {
  Success: '自然成功',
  ManuallySucceeded: '人工成功',
  Skipped: '跳过',
  Failure: '失败',
  Error: '运行异常',
  Overdue: '过期',
  Abolished: '废弃',
  Cancelled: '已取消',
  Interrupted: '已中断',
  Unsettled: '尚未结算',
}
export const stateName = (state: string) => states[state] ?? state
export const identity = (key: TaskKey) => JSON.stringify([key.task_instance_id, key.as_of_date])
export const keyName = (key: TaskKey) => key.task_instance_id + ' · ' + key.as_of_date
export const pathName = (path: number[]) => (path.length ? path.map((index) => index + 1).join('.') : '根')
const reasons: Record<string, string> = {
  disabled: '组已禁用',
  skipped: '情景获准跳过，未计算任务',
  identifier_only: '本次仅检查组标识',
  incomplete_snapshot: '原快照缺少依据',
  too_large: '解释结果过大，仍可查看原始定义',
  missing_input: '缺少输入，无法试算',
  missing_task: '此侧没有该任务',
  restricted: '依赖受限',
  no_dependencies: '无依赖要求',
  preview_timeout: '模拟超时',
  invalid_expression: '表达式或返回类型错误',
  upstream_unavailable: '上游日历不可用',
}
export function explainReason(reason: string | null) {
  return reason ? (reasons[reason] ?? '求值未通过 · ' + reason) : '缺少判定依据'
}

export function verdictName(verdict: Verdict) {
  return verdict === 'SATISFIED'
    ? '满足'
    : verdict === 'IMPOSSIBLE'
      ? '不满足'
      : verdict === 'WAITING'
        ? '仍等待'
        : '未判定'
}
export function combination({ rule, n }: Condition) {
  return {
    ALL: '全部满足',
    ANY: '任一满足',
    AT_LEAST_N: '至少 ' + n + ' 项',
    EXACTLY_N: '恰好 ' + n + ' 项，等待全部叶条件结算',
    LEAF: '',
  }[rule]
}

export function collectTargets(tasks: Effect[]) {
  const inputs = new Map<string, { target: TaskKey; local: boolean }>()
  for (const task of tasks) {
    for (const row of task.conditions) {
      if (!row.target) continue
      const key = identity(row.target)
      inputs.set(key, { target: row.target, local: !!row.local && inputs.get(key)?.local !== false })
    }
  }
  return [...inputs.values()]
}

export function exitChanges(before: string[] | null, after: string[] | null) {
  if (!after) return before ? ['放宽为不限退出码'] : []
  if (!before) return ['改为仅接受 ' + after.join('、')]
  const prior = new Set(before)
  const next = new Set(after)
  const added = after.filter((x) => !prior.has(x))
  const removed = before.filter((x) => !next.has(x))
  return [
    ...(added.length ? ['新增接受 ' + added.join('、')] : []),
    ...(removed.length ? ['不再接受 ' + removed.join('、')] : []),
  ]
}

function changedCondition(a?: Condition, b?: Condition) {
  if (!a) return ['新增条件']
  if (!b) return ['移除条件']
  if (a.rule !== b.rule || a.n !== b.n) return ['组合要求变化']
  if (!a.target || !b.target) return []
  if (identity(a.target) !== identity(b.target)) return ['目标已更换']
  return [
    ...b.accepts!.filter((s) => !a.accepts!.includes(s)).map((s) => '新增接受' + stateName(s)),
    ...a.accepts!.filter((s) => !b.accepts!.includes(s)).map((s) => '不再接受' + stateName(s)),
  ]
}

export function pairTasks({ before, after }: RulePair) {
  const complete = before?.available && after?.available
  const index = (side?: Side) => new Map(side?.tasks.map((task) => [identity(task.key), task]))
  const left = index(before)
  const right = index(after)
  const tasks = [...new Set([...left.keys(), ...right.keys()])].map((id) => {
    const first = left.get(id)
    const second = right.get(id)
    const item = (first ?? second)!
    const codes = first && second ? exitChanges(first.allowed, second.allowed) : []
    const restricted = !!(first?.restricted || second?.restricted)
    const changed = new Map<string, string[]>()
    if (first && second && !restricted) {
      const paths = (task: Effect) => new Map(task.conditions.map((row) => [pathName(row.path), row]))
      const a = paths(first)
      const b = paths(second)
      for (const path of new Set([...a.keys(), ...b.keys()])) {
        const messages = changedCondition(a.get(path), b.get(path))
        if (messages.length) changed.set(path, messages)
      }
    }
    const exclusive = !!complete && (!first || !second)
    return {
      id,
      first,
      second,
      item,
      codes,
      changed,
      restricted,
      exclusive,
      modified: !!(exclusive || codes.length || changed.size),
    }
  })
  return tasks.sort((a, b) => Number(b.modified) - Number(a.modified))
}
export type TaskPair = ReturnType<typeof pairTasks>[number]
