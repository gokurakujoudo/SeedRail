import React from 'react'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { SessionGate } from '../src/session_gate'
import { fridayKey, initialRun, makeNetwork, observed, taskRow } from './monitor_fixture'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

function showPage(hash = 'page=tasks') {
  const net = makeNetwork()
  history.replaceState({}, '', '/#' + hash)
  render(<SessionGate />)
  return net
}

const click = async (name: string | RegExp) => fireEvent.click(await screen.findByRole('button', { name }))

function replaceQuotes(net: ReturnType<typeof makeNetwork>) {
  net.data['instances/detail'] = { ...taskRow, key: fridayKey, version: 1, latest_id: 62, active_id: null }
  net.data.executions = {
    ...observed,
    items: [
      { ...initialRun, execution_id: 44, execution_number: 3, state: 'Success', inputs: [] },
      { ...initialRun, execution_id: 45, execution_number: 4, inputs: [] },
      { ...initialRun, execution_id: 62, version: 1, inputs: [] },
    ],
  }
}

it('opens the exact Friday execution used to release Monday valuation even after a rerun and replacement', async () => {
  const net = showPage()
  await screen.findByText('首次放行证据')
  replaceQuotes(net)
  await click(/quotes .*#3/)
  const prior = await screen.findByRole('button', { name: /#3 · v0/ })
  await waitFor(() => expect(prior.getAttribute('aria-pressed')).toBe('true'))
  expect(screen.getByText(/人工操作.*当前版本 v1/)).toBeTruthy()
  await waitFor(() => expect(net.handle.mock.calls.some(([p]) => p.includes('executions/44/logs'))).toBe(true))
  expect(net.handle.mock.calls.some(([p]) => p.includes('executions/62/logs'))).toBe(false)
  await click(/quotes .*要求/)
  await waitFor(() => expect(location.hash).not.toContain('run=44'))
})

it('never falls back to the latest logs if an old execution or version is unavailable', async () => {
  const net = showPage('page=tasks&id=valuation.A&date=2026-02-09&source=run-a&run=499')
  await screen.findByText(/找不到指定执行/)
  expect(net.handle.mock.calls.some(([p]) => p.includes('/logs'))).toBe(false)
  location.hash = 'page=tasks&id=valuation.A&date=2026-02-09&source=run-a&runVersion=9'
  await screen.findByText(/找不到指定版本 v9/)
  expect(net.handle.mock.calls.some(([p]) => p.includes('/logs'))).toBe(false)
})

it('keeps an operator receipt attached to the attempt it affected', async () => {
  const net = showPage('page=requests&request=retry')
  await click('查看实例')
  await waitFor(() => expect(net.handle.mock.calls.some(([p]) => p.includes('executions/1/logs'))).toBe(true))
  expect(net.handle.mock.calls.some(([p]) => p.includes('executions/2/logs'))).toBe(false)
})

it('opens the last execution of the registered version without switching to a newer definition', async () => {
  const net = showPage()
  net.data.executions = {
    ...observed,
    items: [{ ...initialRun, definition: { task_id: 'seeder', parameters: {}, submission: 'desk.close' } }],
  }
  net.data['seeders/preview'] = {
    ...observed,
    day: fridayKey.as_of_date,
    kind: 'actual',
    status: 'registered',
    origin: 1,
    items: [{ key: fridayKey, status: 'accepted', version: 0 }],
  }
  await click('预览 Seed 目标与任务')
  await screen.findByText('实际登记', { exact: false })
  replaceQuotes(net)
  await click('quotes')
  await waitFor(() => expect(net.handle.mock.calls.some(([p]) => p.includes('executions/45/logs'))).toBe(true))
  expect(net.handle.mock.calls.some(([p]) => p.includes('executions/62/logs'))).toBe(false)
  await click(/#1 · v1/)
  await waitFor(() => expect(net.handle.mock.calls.some(([p]) => p.includes('executions/62/logs'))).toBe(true))
})
