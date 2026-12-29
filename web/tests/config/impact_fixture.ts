import { vi } from 'vitest'
import type { ConfigDesk } from '../../src/config/use_config_desk'

export const proposal = 'tasks.close.argv: ["publish"]'
export const day = '2026-12-04'
export const key = { task_instance_id: 'nav().value', as_of_date: day }
const target = { task_instance_id: 'prices().publish', as_of_date: day }
export const row = { template: 'nav', version: 'nav2', stamp: 'saved', official: 2, task: 'publish', line: 2 }
const feed = { key, target, execution: 12, version: 0 }
export const parent = { key, group: 'nav()', day, version: 0 }
export const before = {
  enabled: true,
  parameters: { book: { type: 'str' } },
  identity_parameters: ['book'],
  task_names: ['publish'],
}
export const report = {
  before,
  after: { enabled: true, task_names: ['close'] },
  official: 2,
  observation: 'current',
  restricted: true,
  references: [row, { ...row, template: 'quotes', pr: 1, task: '' }],
  runtime: {
    source: 'market',
    observed_at: '2026-12-04T08:00:00Z',
    future: [
      { ...parent, conflict: 'confirmed' },
      { ...parent, paused: true, conflict: 'possible' },
      { ...parent, problem: 'missing_source' },
      { ...parent, after: 'nav("UK")' },
      { ...parent, targets: [{ task: 'fix', target: 'nav().fix', day }] },
    ],
    candidates: [{ ...feed, condition: 'ANY' }],
    evidence: [{ ...feed, state: 'Success', number: 1, target_version: 0, target_number: 2 }],
  },
}
export function createDesk() {
  const catalog = { files: [{ template: 'nav', published: 'nav2' }], versions: [row] }
  return {
    catalog,
    text: proposal,
    template: 'prices',
    leaveEditor: () => true,
    callConfig: vi.fn(async (action: string) => (action === 'status' ? catalog : report)),
    readVersion: vi.fn(async () => ({ ...row, source: 'tasks.value.argv: ["publish"]' })),
  } as unknown as ConfigDesk
}
