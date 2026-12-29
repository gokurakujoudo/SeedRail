import { vi } from 'vitest'
import { configure } from '@testing-library/react'

// A session and its first query must both resolve before the workspace accepts input.
configure({ asyncUtilTimeout: 4500 })
export const taskKey = { task_instance_id: 'valuation.A', as_of_date: '2026-02-09' }
export const fridayKey = { task_instance_id: 'quotes', as_of_date: '2026-02-06' }
export const logTime = '2026-02-09T09:00:00Z'
export const profile = {
  principal: 'Alice',
  csrf: 's77',
  tab: 'pricing-document',
  channel: 'pricing-account',
  rights: ['task_execute', 'one_off_task_execute', 'audit', 'task_group_config_edit', 'task_group_config_approval'],
  expires_at: Date.now() / 1000 + 3200,
  must_change: false,
}
export const initialRun = {
  key: taskKey,
  execution_id: 1,
  execution_number: 1,
  version: 0,
  worker: 'market',
  state: 'Failure',
  started_at: logTime,
  finished_at: logTime,
  exit_code: 2,
  inputs: [{ key: fridayKey, state: 'Success', execution_id: 44, execution_number: 3 }],
  assignments: [{ worker: 'market', dispatch_seq: 1 }],
}
export const workerRow = {
  name: 'market',
  tags: ['prices'],
  reason: 'full',
  connected: true,
  heartbeat: logTime,
  blocked_reason: '',
  capacity: 1,
  reserved: 1,
  occupied: 1,
  available: 0,
}
export const observed = { source: 'run-a', revision: 23, observed_at: logTime }
export const taskRow = {
  ...observed,
  key: taskKey,
  group: 'prices.A',
  template: 'pricing',
  configurable: true,
  total_attempts: 2,
  state_changed_at: logTime,
  version: 0,
  owner: null,
  active_id: 2,
  correction_count: 0,
  latest_id: 2,
  reason: 'waiting_for_worker',
  state: 'Ready',
  actions: ['cancel', 'skip'],
  not_before: logTime,
  workers: [workerRow],
  dependencies: { rule: 'ANY', children: [{ target: fridayKey }] },
  decision: { verdict: 'WAITING', evidence: initialRun.inputs },
}
export const receipt = {
  ...observed,
  key: taskKey,
  request_id: 'retry',
  action: 'cancel',
  status: 'accepted',
  execution_id: 1,
  execution: initialRun,
}
export function makeNetwork() {
  sessionStorage.clear()
  const data: Record<string, unknown> = {
    'one-off-folders': { '': 'Task Group Root' },
    session: profile,
    'session/accounts': { accounts: [] },
    'session/login': profile,
    'session/activity': profile,
    'session/logout': {},
    'config/explain_release': Response.json({ code: 'unknown_review' }, { status: 404 }),
    'account/password': {},
    instances: { ...observed, total: 33, group_total: 33, items: [taskRow] },
    'instances/detail': taskRow,
    executions: {
      ...observed,
      items: [
        initialRun,
        {
          ...initialRun,
          execution_id: 2,
          execution_number: 2,
          state: 'Ready',
          stop_pending: false,
          finished_at: null,
          started_at: null,
          exit_code: null,
        },
      ],
    },
    workers: { ...observed, items: [workerRow] },
    operations: { items: [receipt] },
    'operations/retry': receipt,
    'operations/retry/reconfirm': receipt,
    audit: {
      items: [
        {
          at: logTime,
          principal: 'alice',
          seq: 1,
          operation: 'cancel',
          result: 'stopping',
          task_instance_id: 'valuation.A',
          as_of_date: '2026-02-09',
          context: 'Waiting for Worker',
          request_id: 'retry',
          execution_id: 2,
        },
      ],
    },
    'temporary-tasks/preview': { preview_id: 'tmp77' },
    'temporary-tasks/previews/tmp77': { status: 'preview', definition: { argv: ['check.exe', 'A'] } },
    'temporary-tasks/previews/tmp77/confirm': receipt,
  }
  const handle = vi.fn(async (path: string, opts: RequestInit) => {
    const addr = new URL(path, 'http://desk'),
      key = addr.pathname.slice(4)
    let row = key === 'session/bind' ? (data[key] ?? data.session) : data[key]
    if (key === 'operations' && opts.method === 'POST') {
      const posted = JSON.parse(String(opts.body))
      row = data.control ?? { ...receipt, request_id: posted.request_id, key: posted.key, action: posted.action }
      if (typeof row === 'function') row = row(addr)
      if (row && typeof row === 'object' && !(row instanceof Error || row instanceof Response)) {
        const reported = row as Partial<typeof receipt>
        if (['pending_lookup', 'confirmation_required'].includes(reported.status ?? '')) {
          row = { request_id: posted.request_id, ...reported }
        } else {
          row = {
            source: observed.source,
            request_id: posted.request_id,
            action: posted.action,
            key: posted.key,
            execution_id:
              reported.status === 'rejected'
                ? null
                : (posted.guarded_binding?.execution_id ?? posted.expected_execution_id ?? 2),
            ...reported,
          }
        }
      }
    }
    if (
      key === 'cascades/run' &&
      row &&
      typeof row === 'object' &&
      !(row instanceof Error || row instanceof Response)
    ) {
      const posted = JSON.parse(String(opts.body))
      const plan = data['cascades/preview'] as { source: string; items: { id: number; key: typeof taskKey }[] }
      const items = posted.items.map(({ id }: { id: number }) => ({
        id,
        key: plan.items.find((item) => item.id === id)?.key,
      }))
      row = { source: plan.source, request_id: posted.request_id, items, ...row }
    }
    if (!row && key.endsWith('/logs'))
      row = {
        ...observed,
        execution_id: Number(key.split('/')[1]),
        stream: addr.searchParams.get('stream'),
        ended: true,
        complete: true,
        next_offset: 3,
        data: btoa('ABC'),
      }
    if (typeof row === 'function') row = row(addr)
    if (row instanceof Error) throw row
    return row instanceof Response ? row.clone() : Response.json(row)
  })
  vi.stubGlobal('fetch', handle)
  return { data, handle }
}
