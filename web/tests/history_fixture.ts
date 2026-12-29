import type { HistoryPlan } from '../src/seeders/history_comparison'

export const observed = '2026-12-14T16:50:00.000Z'
export function historyPlan(
  confirmation: string,
  items: { day: string; [column: string]: unknown }[],
  overrides: Partial<Omit<HistoryPlan, 'days'>> & { days?: object[] } = {},
): HistoryPlan {
  const days = [...new Set(items.map((item) => item.day))].sort().map((day) => ({ day }))
  return {
    source: 'run-a',
    confirmation,
    reference: 'ref-' + confirmation,
    observed_at: observed,
    context: { official: 1, sequence: 1, origin_day: null, origin_official: null },
    changes: null,
    ...overrides,
    items: items.map((item) => ({
      requires_worker_stop: false,
      current_priority: null,
      latest_ever_dispatched: null,
      before: null,
      execution: null,
      downstream: [],
      ...item,
    })),
    days: (overrides.days ?? days).map((entry) => ({
      group: 'pricing("UK")',
      omitted: [],
      warnings: [],
      calendar_sources: [],
      parameter_text: '{}',
      target: '',
      ...entry,
    })),
  } as unknown as HistoryPlan
}
