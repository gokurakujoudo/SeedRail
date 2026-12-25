import React from 'react'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { makeNetwork, observed, taskKey, workerRow } from './monitor_fixture'
import { showTime } from '../src/desk_client'
import { SessionGate } from '../src/session_gate'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

it('distinguishes a withdrawn reservation from a confirmed second dispatch', async () => {
  const net = makeNetwork()
  const row = {
    key: taskKey,
    version: 2,
    execution_id: 18,
    execution_number: 1,
    can_stop: false,
    can_open: true,
    dispatched_at: '2026-02-09T08:59:00Z',
    started_at: null,
    finished_at: null,
  }
  net.data.workers = {
    ...observed,
    items: [workerRow],
    current: [],
    history: [
      { ...row, state: 'unaccepted', dispatch_seq: 2 },
      { ...row, state: 'reassigned', dispatch_seq: 1, dispatched_at: '2026-02-09T08:30:00Z' },
    ],
    total: 2,
  }
  history.replaceState({}, '', '/#page=workers')
  render(<SessionGate />)
  fireEvent.click(await screen.findByRole('button', { name: '查看 market' }))
  const withdrawn = await screen.findByText('未受理')
  expect(withdrawn.closest('tr')?.textContent).toContain(showTime(row.dispatched_at))
  const reassigned = screen.getByText('未受理，已改派')
  expect(reassigned.closest('tr')?.textContent).toContain(showTime('2026-02-09T08:30:00Z'))
  expect(screen.queryByText('停止执行')).toBeNull()
  fireEvent.click(screen.getByText('改派后执行'))
  expect(location.hash).toContain('run=18')
})
