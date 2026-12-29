import React from 'react'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { vi } from 'vitest'
import { SessionGate } from '../../src/session_gate'
import { makeNetwork, observed, taskKey, fridayKey } from '../monitor_fixture'

export const first = {
  key: taskKey,
  version: 0,
  execution_id: 1,
  execution_number: 1,
  dispatched_at: '2026-02-09T09:05:00Z',
  state: 'Failure',
  group: 'valuation',
  parents: [],
}
export const primary = {
  ...first,
  key: fridayKey,
  group: 'market',
  state: 'Success',
  execution_id: 44,
  dispatched_at: '2026-02-06T16:00:00Z',
  corrected_at: '2026-02-09T10:00:00Z',
  corrected_state: 'Abolished',
  expandable: true,
}
export const standby = {
  ...primary,
  corrected_at: null,
  key: { ...fridayKey, task_instance_id: 'market.backup' },
  execution_id: 45,
  state: 'Running',
}
export const match = {
  ...primary,
  path: [0],
  matched: true,
  used: true,
  reason: 'matched',
  correction_count: 0,
  required: 'SuccessGroup',
}
export const group = {
  path: [],
  rule: 'ANY',
  n: 1,
  matched_count: 1,
  waiting: 1,
  settled: false,
  verdict: 'SATISFIED',
  matched: true,
  used: true,
}
export const summary = {
  ...observed,
  ...first,
  access_stamp: 'scope',
  latest_id: 2,
  frame: 37,
  revision: 37,
  dispatched: true,
  total: 3,
  items: [
    {
      ...first,
      parents: [
        { key: fridayKey, execution_id: 44, used: true, offset: 1 },
        { key: standby.key, execution_id: 45, used: false, offset: 2 },
      ],
    },
    primary,
    standby,
  ],
  conditions: [group, match, { ...standby, path: [1], matched: false, used: false, reason: 'pending' }],
}
export const active = {
  ...summary,
  execution_id: 2,
  execution_number: 2,
  dispatched_at: null,
  frame: null,
  dispatched: false,
  conditions: [],
  total: 0,
  items: [{ ...first, execution_id: 2, dispatched_at: null, state: 'Ready', execution_number: 2 }],
}
export const cell = {
  key: taskKey,
  group: 'prices.A',
  version: 0,
  latest_id: 2,
  state: 'Ready',
  parents: [],
  candidate_parents: [],
  evidence_parents: [],
  inputs: [],
}
export const getButton = (name: string | RegExp) => screen.findByRole('button', { name })
export const press = async (name: string | RegExp) => fireEvent.click(await getButton(name))
export function startReview(grid = false) {
  HTMLDialogElement.prototype.showModal = function () {
    this.open = true
  }
  const net = makeNetwork()
  net.data['executions/1/dispatch'] = summary
  net.data['executions/2/dispatch'] = active
  net.data['executions/44/dispatch'] = {
    ...summary,
    ...primary,
    latest_id: 44,
    items: [primary],
    conditions: [],
    total: 0,
  }
  net.data.grid = { ...observed, access_stamp: 'scope', items: [cell] }
  history.replaceState(
    {},
    '',
    '/#page=tasks&source=run-a&' +
      (grid
        ? 'grid=group&target=prices.A&focus=valuation.A&dayKey=2026-02-09'
        : 'id=valuation.A&date=2026-02-09&run=1'),
  )
  render(<SessionGate />)
  return net
}
export function endReview() {
  cleanup()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
}
