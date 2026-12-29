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

const historicalLink = 'page=tasks&id=quotes&date=2026-02-06&source=run-a&run=44'
const priceRun = { ...initialRun, key: fridayKey, execution_id: 44, execution_number: 3, state: 'Success', inputs: [] }
const hiddenInstance = () => Response.json({ code: 'unknown_instance' }, { status: 404 })

it.each(['hidden', 'limited'])('opens a permitted execution when the replacement is %s', async (scope) => {
  const net = showPage(historicalLink)
  net.data['instances/detail'] =
    scope === 'hidden' ? hiddenInstance() : { ...taskRow, key: fridayKey, version: 1, limited: true }
  net.data.executions = { ...observed, items: [priceRun, { ...priceRun, execution_id: 45, execution_number: 4 }] }
  await screen.findByRole('button', { name: '复盘本次派发' })
  expect(screen.getByText(/v0.*#3.*44/)).toBeTruthy()
  expect(screen.getByText('Success', { selector: '.badge' })).toBeTruthy()
  expect(screen.queryByRole('alert')).toBeNull()
  expect(screen.queryByRole('button', { name: '取消执行' })).toBeNull()
  expect(screen.queryByRole('button', { name: '级联重跑' })).toBeNull()
  await screen.findByText('ABC')
  expect(net.handle.mock.calls.filter(([p]) => p.includes('/logs')).every(([p]) => p.includes('/44/'))).toBe(true)
  net.data.executions = { ...observed, items: [] }
  await click('刷新视图')
  await screen.findByText(/找不到指定执行/)
  expect(screen.queryByText('ABC')).toBeNull()
  expect(screen.queryByRole('button', { name: '复盘本次派发' })).toBeNull()
})

it('keeps a version receipt in the permitted folder when the current instance is hidden', async () => {
  const net = showPage(historicalLink.replace('run=44', 'runVersion=0'))
  net.data['instances/detail'] = hiddenInstance()
  net.data.executions = { ...observed, items: [priceRun, { ...priceRun, execution_id: 45, execution_number: 4 }] }
  await screen.findByText(/v0.*#4.*45/)
  location.hash = historicalLink.replace('run=44', 'runVersion=1')
  await screen.findByText(/找不到指定版本 v1/)
  expect(screen.queryByRole('button', { name: '复盘本次派发' })).toBeNull()
})

it.each([
  ['business date', { ...priceRun, key: { ...fridayKey, as_of_date: '2026-02-09' } }],
  ['task name', { ...priceRun, key: { ...fridayKey, task_instance_id: 'other' } }],
  ['execution', { ...priceRun, execution_id: 45 }],
])('rejects a historical link with the wrong %s', async (_, run) => {
  const net = showPage(historicalLink)
  net.data['instances/detail'] = hiddenInstance()
  net.data.executions = { ...observed, items: [run] }
  await screen.findByText(/找不到指定执行/)
  expect(screen.queryByRole('button', { name: '复盘本次派发' })).toBeNull()
  expect(net.handle.mock.calls.some(([p]) => p.includes('/logs'))).toBe(false)
})

it('rejects a recycled execution ID from another runtime', async () => {
  const net = showPage(historicalLink)
  net.data['instances/detail'] = hiddenInstance()
  net.data.executions = { ...observed, source: 'run-b', items: [priceRun] }
  await screen.findByText(/运行库已更换/)
  expect(screen.queryByRole('button', { name: '复盘本次派发' })).toBeNull()
  expect(net.handle.mock.calls.some(([p]) => p.includes('/logs'))).toBe(false)
})

function replaceQuotes(net: ReturnType<typeof makeNetwork>) {
  net.data['instances/detail'] = {
    ...taskRow,
    key: fridayKey,
    version: 1,
    state: 'Failure',
    latest_id: 62,
    active_id: null,
  }
  net.data.executions = {
    ...observed,
    items: [
      { ...initialRun, key: fridayKey, execution_id: 44, execution_number: 3, state: 'Success', inputs: [] },
      { ...initialRun, key: fridayKey, execution_id: 45, execution_number: 4, inputs: [] },
      { ...initialRun, key: fridayKey, execution_id: 62, version: 1, inputs: [] },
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
  expect(screen.getByRole('button', { name: '转到当前' })).toBeTruthy()
  expect(document.querySelector('.executionTarget')?.textContent).toMatch(/v0 #3.*ID 44.*v1 #1.*ID 62/)
  await waitFor(() => expect(net.handle.mock.calls.some(([p]) => p.includes('executions/44/logs'))).toBe(true))
  expect(net.handle.mock.calls.some(([p]) => p.includes('executions/62/logs'))).toBe(false)
  await click(/quotes .*要求/)
  await waitFor(() => expect(location.hash).not.toContain('run=44'))
})

it('never falls back to the latest logs if an old execution or version is unavailable', async () => {
  const net = showPage('page=tasks&id=valuation.A&date=2026-02-09&source=run-a&run=499')
  net.data['instances/detail'] = { ...taskRow, can_recover: true }
  const cascadeDisabled = () => screen.queryByRole('button', { name: '级联重跑' }) === null
  await screen.findByText(/找不到指定执行/)
  expect(cascadeDisabled()).toBe(true)
  expect(net.handle.mock.calls.some(([p]) => p.includes('/logs'))).toBe(false)
  location.hash = 'page=tasks&id=valuation.A&date=2026-02-09&source=run-a&runVersion=9'
  await screen.findByText(/找不到指定版本 v9/)
  expect(cascadeDisabled()).toBe(true)
  expect(net.handle.mock.calls.some(([p]) => p.includes('/logs'))).toBe(false)
  await click(/#2 · v0/)
  await waitFor(() => expect(cascadeDisabled()).toBe(false))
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
