import React from 'react'
import { cleanup, render, screen } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { initialRun, makeNetwork, observed, taskRow } from './monitor_fixture'
import { SessionGate } from '../src/session_gate'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

function showAttempt(state: string, reason: string | null, binding: boolean | 'withdrawn', manual_action?: string) {
  const net = makeNetwork()
  const assigned = binding === true
  const run = {
    ...initialRun,
    state,
    reason,
    manual_action,
    worker: assigned ? 'market' : null,
    dispatched_at: assigned ? initialRun.started_at : null,
    started_at: assigned && reason !== 'expired' ? initialRun.started_at : null,
    exit_code: null,
    inputs: [],
    assignments: binding ? initialRun.assignments : [],
  }
  net.data.executions = { ...observed, items: [run] }
  net.data['instances/detail'] = { ...taskRow, state, active_id: null, latest_id: 1 }
  history.replaceState({}, '', '/#page=tasks')
  render(<SessionGate />)
  return net
}

it('explains a missed retry deadline without polling a Worker that never received it', async () => {
  const net = showAttempt('Overdue', null, false)
  await screen.findByText(/已过最晚启动时间/)
  expect(await screen.findByText(/未派发，没有命令日志/)).toBeTruthy()
  expect(net.handle.mock.calls.some(([path]) => path.includes('/logs?'))).toBe(false)
})

it.each([
  ['lost', 'Worker 异常退出'],
  ['timeout', '超过运行时限'],
  ['logs', '日志写入失败'],
  ['launch', '命令启动失败'],
  ['supersede', '新版本覆盖'],
  ['expired', '已过最晚启动时间'],
])('explains a confirmed %s report and retains the available log', async (reason, message) => {
  showAttempt(reason === 'expired' ? 'Overdue' : 'Error', reason, true)
  await screen.findByText(new RegExp(message))
  await screen.findByText('ABC')
})

it('identifies a forced rerun separately from the original automatic attempt', async () => {
  showAttempt('Success', 'exit', true, 'force_rerun')
  await screen.findByText(/人工强制重跑/)
})

it.each(['Overdue', 'Cancelled'])('retains a refused assignment after %s clears the Worker binding', async (state) => {
  const net = showAttempt(state, null, 'withdrawn')
  await screen.findByText(/已派发，未受理/)
  expect(screen.getByText(/派发记录/).textContent).toContain('1 / market')
  expect(screen.queryByText(/尚未派发|未派发，没有命令日志/)).toBeNull()
  expect(net.handle.mock.calls.some(([path]) => path.includes('/logs?'))).toBe(false)
})
