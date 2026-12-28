import { expect, it } from 'vitest'
import {
  calculateScope,
  findRequired,
  reviseSelection,
  initialChoice,
  type CascadeItem,
  type CascadePlan,
} from '../src/recovery/cascade_paths'

function task(id: number, parents: number[], action: CascadeItem['action'] = 'new', state = 'Success'): CascadeItem {
  return {
    id,
    key: { task_instance_id: 'nav.' + id, as_of_date: '2026-11-06' },
    parents,
    action,
    state,
    version: 0,
    execution_number: 1,
    actual: parents,
    reason: '',
    deadline: null,
    required: true,
  }
}
const plan = {
  roots: [1],
  token: 'abc',
  source: 'db',
  missing: [],
  items: [task(1, []), task(2, [1]), task(3, [1]), task(4, [2, 3]), task(5, [4, 6]), task(6, [], 'context')],
} as CascadePlan
it('removes only downstream selections no longer reachable from a selected price feed', () => {
  const expanded = new Set([1, 2, 3, 4])
  const selection = new Set([1, 2, 3, 4, 5])
  const remaining = reviseSelection(plan, selection, 2)
  expect([...remaining]).toEqual([1, 3, 4, 5])
  expect([...reviseSelection(plan, remaining, 3)]).toEqual([1])
  expect(calculateScope(plan, remaining, expanded).shown.map((t) => t.id)).toEqual([1, 2, 3, 4, 5, 6])
  expect(calculateScope(plan, new Set([1]), expanded).shown.map((t) => t.id)).toEqual([1, 2, 3])
  expect([...reviseSelection(plan, new Set([1]), 2)]).toEqual([1, 2])
})
it('leaves bypassed releases unextended and never resumes paused retries implicitly', () => {
  const node = task(7, [2], 'reuse', 'Paused')
  expect(initialChoice(node)).toEqual({ id: 7, paused: true, extend: false })
  expect(initialChoice({ ...node, state: 'Ready', bypassed: true, deadline: '2026-12-06T09:00:00Z' }).extend).toBe(
    false,
  )
  expect(initialChoice({ ...node, action: 'new', state: 'Failure', required: false }).paused).toBe(true)
})
it('reassesses alternative price paths after deselection without following evidence from old runs', () => {
  const market = {
    ...plan,
    items: [
      task(1, []),
      { ...task(2, [1]), conditions: 1 },
      { ...task(3, [1]), conditions: 1 },
      { ...task(4, [2, 3]), conditions: { n: 1, children: [2, 3] } },
      { ...task(5, [4, 6]), conditions: { n: 2, children: [4, 6, null] } },
      { ...task(7, [4, 6]), conditions: { n: 2, children: [2, 4, 6] } },
      { ...task(8, [1]), conditions: null },
      { ...task(9, [1]), conditions: { n: 2, children: [{ n: 1, children: [3, 4] }, 2] } },
    ],
  }
  const selected = new Set([1, 2, 3, 4, 5, 7, 8, 9])
  expect([...findRequired(market, selected)]).toEqual([1, 2, 3, 4, 7, 9])
  selected.delete(3)
  expect([...findRequired(market, selected)]).toEqual([1, 2, 9])
})
