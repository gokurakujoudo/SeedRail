import { vi } from 'vitest'
import type { Condition, Effect, RuleReport, Side } from '../../src/release/rule_model'

export const locator = { pr: 18, revision: 3, scenario_id: 'formal:2:0' }
export const friday = '2026-12-18'
export const localKey = { task_instance_id: 'fund_nav("UK").check_limits', as_of_date: friday }
export const marketKey = { task_instance_id: 'market_close("UK").validate_prices', as_of_date: friday }
export const check: Effect = {
  key: localKey,
  task_id: 'check_limits',
  index: 0,
  seeder: false,
  skip_when: false,
  initial_state: 'Initialized',
  allowed: ['0'],
  examples: { '0': 'Success', '2': 'Failure', '3': 'Failure', '99': 'Failure' },
  restricted: false,
  conditions: [],
}
export const leaf: Condition = {
  path: [0],
  rule: 'LEAF',
  n: null,
  local: true,
  required: 'SuccessGroup',
  accepts: ['Success', 'ManuallySucceeded'],
  target: localKey,
  verdict: null,
  settled: null,
}
export const group: Condition = { path: [], rule: 'ALL', n: null, verdict: null, settled: null }
export const outer = { ...leaf, path: [1], local: false, target: marketKey }
export const publish: Effect = {
  ...check,
  key: { task_instance_id: 'fund_nav("UK").publish_nav', as_of_date: friday },
  task_id: 'publish_nav',
  index: 1,
  conditions: [group, leaf, outer],
}
export function side(...tasks: Effect[]): Side {
  return { available: true, reason: null, verdict: null, settled: null, tasks }
}

export const changed: Effect = {
  ...check,
  allowed: null,
  examples: { '0': 'Success', '2': 'Success', '3': 'Success', '99': 'Success' },
}

export const report: RuleReport = {
  ...locator,
  interpreter: '0.0.15',
  format_version: 1,
  task_id: null,
  before: side(check, publish),
  after: side(changed, {
    ...publish,
    conditions: [group, { ...leaf, required: null, accepts: [...leaf.accepts!, 'Skipped'] }, outer],
  }),
}

export const raw = {
  sample: { day: friday },
  before: {
    enabled: true,
    preview: {
      group: 'fund_nav("UK")',
      date: friday,
      parameters: {},
      tasks: [{ task_id: check.task_id, argv: ['check.exe'], expected_exit_codes: [0] }, { task_id: publish.task_id }],
    },
  },
  after: {
    enabled: true,
    preview: {
      group: 'fund_nav("UK")',
      date: friday,
      parameters: {},
      tasks: [{ task_id: check.task_id, argv: ['check.exe'] }, { task_id: publish.task_id }],
    },
  },
}

export function serveRules(data: RuleReport = report) {
  const handle = vi.fn(async (path: string, opts: RequestInit) => {
    if (path !== '/v1/config/explain_release') throw Error('Unexpected call to ' + path)
    const query = JSON.parse(String(opts.body))
    if (!query.task_id) return Response.json({ ...data, ...query })
    const [a, b] = [data.before, data.after].map((item, i) => {
      const verdict = i ? 'SATISFIED' : 'IMPOSSIBLE'
      const outcome = i ? 'Success' : 'Failure'
      const tasks = item.tasks.map((task) => ({
        ...task,
        conditions: task.conditions.map((row) =>
          row.rule === 'LEAF' && row.local
            ? { ...row, outcome, effective_state: outcome, verdict, settled: true }
            : row,
        ),
      }))
      return {
        ...item,
        tasks,
        ...(query.inputs.length === 2 ? { verdict, settled: true } : { reason: 'missing_input' }),
      }
    })
    return Response.json({ ...data, ...query, before: a, after: b })
  })
  vi.stubGlobal('fetch', handle)
  return handle
}
