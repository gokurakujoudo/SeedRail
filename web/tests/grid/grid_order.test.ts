import { fridayKey, initialRun } from '../monitor_fixture'
import { showEvidence } from '../../src/desk_client'
import { showGridState } from '../../src/grid/grid_status'
import { expect, it } from 'vitest'
import { orderRows, showStart, GridCell } from '../../src/grid/grid_order'
const day = '2026-02-06'
const key = (id: string, date = day) => ({ task_instance_id: id, as_of_date: date })
function priceRow(id: string, hour: number, offset: number, parents: string[] = []): GridCell {
  return {
    key: key(id),
    parents: parents.map((p) => key(p)),
    candidate_parents: parents.map((p) => key(p)),
    evidence_parents: [],
    not_before: new Date(2026, 1, 9, hour).toISOString(),
    offset,
    state: 'Success',
    group: 'quotes',
    holiday: false,
    restricted: false,
    version: 1,
    inputs: [],
    switching: false,
    more: false,
  }
}
it('orders eligible rows by group workday and time, honoring same-day dependencies first', () => {
  const quote = priceRow('quotes', 10, 1),
    nav = priceRow('nav', 8, 1, ['quotes']),
    load = { ...priceRow('load', 8, 1), not_before: null }
  const previous = priceRow('yesterday', 10, -1)
  const early = priceRow('asia', 15, 0),
    closed = { ...priceRow('closed', 12, 0), holiday: true }
  const after = priceRow('tax', 8, 2)
  const input = [nav, after, quote, closed, early, previous, load]
  expect(orderRows(input, day)).toEqual([load, previous, early, closed, quote, nav, after])
  expect(showStart(quote)).toBe('T+1 10:00')
  expect(showStart(previous)).toBe('T-1 10:00')
  expect(showStart(early)).toBe('T 15:00')
  expect(showStart(load)).toBe('不限')
  const weekend = { ...closed, not_before: new Date(2026, 1, 7, 23).toISOString() }
  const last = priceRow('late', 23, 0)
  expect(orderRows([weekend, quote, last], day)).toEqual([last, weekend, quote])
  expect(showStart(closed)).toContain('休市')
  expect(showStart({ ...quote, offset: null })).toContain('未映射')
})
it('keeps a different direction on Monday and a prior-day self edge out of the Friday order', () => {
  const a = priceRow('A', 8, 1),
    b = priceRow('B', 10, 1, ['A']),
    mon = '2026-02-09'
  const nextA = {
      ...a,
      key: key('A', mon),
      parents: [key('B', mon), a.key],
      candidate_parents: [key('B', mon), a.key],
    },
    nextB = { ...b, key: key('B', mon), parents: [nextA.key], candidate_parents: [], evidence_parents: [nextA.key] }
  const input = [nextA, b, a, nextB]
  expect(orderRows(input, day)).toEqual([a, b])
  expect(orderRows(input, mon)).toEqual([nextB, nextA])
  expect(orderRows([a, { ...nextA, offset: null }], mon)[0].offset).toBeNull()
})
it('identifies matching inputs and counts a failed feed separately', () => {
  const missing = { key: fridayKey, state: null!, execution_id: 0 }
  const failed = { ...initialRun.inputs[0], state: 'Failure', task_instance_version: 0 }
  expect(showEvidence(missing)).toContain('未登记')
  expect(showEvidence(failed)).toBe('参与计数 Failure v0 #3')
  expect(showEvidence({ ...failed, required: 'Failure' })).toBe('命中 Failure v0 #3')
  const external = { ...failed, required: 'Success', state: 'ManuallySucceeded' }
  expect(showEvidence(external, showGridState(external.state))).toBe('参与计数 Success v0 #3')
  expect(showEvidence(external)).toBe('参与计数 ManuallySucceeded v0 #3')
})
