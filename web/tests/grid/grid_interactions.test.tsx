import React from 'react'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { SessionGate } from '../../src/session_gate'
import { makeNetwork, taskKey, fridayKey, observed } from '../monitor_fixture'

const base = {
  key: taskKey,
  group: 'prices.A',
  version: 0,
  state: 'Success',
  parents: [],
  candidate_parents: [],
  evidence_parents: [],
  inputs: [],
}
const friday = { ...base, key: fridayKey, group: 'quotes', expandable: ['upstream'] }
const next = {
  ...base,
  key: { task_instance_id: 'publish', as_of_date: taskKey.as_of_date },
  parents: [taskKey],
  candidate_parents: [taskKey],
  expandable: ['downstream'],
}
const center = { ...base, parents: [fridayKey], candidate_parents: [fridayKey], evidence_parents: [fridayKey] }
const getButton = (name: string) => screen.findByRole('button', { name })
const press = async (name: string) => fireEvent.click(await getButton(name))
function loadQuotes(grid = 'anchor') {
  const net = makeNetwork()
  net.data.grid = { ...observed, items: [center, friday, next] }
  history.replaceState({}, '', '/#page=tasks&grid=' + grid + '&target=valuation.A&focus=valuation.A&dayKey=2026-02-09')
  render(<SessionGate />)
  return net
}
beforeEach(() => {
  HTMLDialogElement.prototype.showModal = function () {
    this.open = true
  }
})
afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})
it('replays only explicitly expanded Friday inputs and Monday outputs in click order', async () => {
  const net = loadQuotes()
  await press('quotes 2026-02-06 Success')
  expect(screen.queryByText('收起详情')).toBeNull()
  await press('展开直接上游')
  await waitFor(() => expect(location.hash).toContain('upstream'))
  await press('publish 2026-02-09 Success')
  await press('展开直接下游')
  await waitFor(() => expect(net.handle.mock.calls.some(([path]) => path.includes('downstream'))).toBe(true))
  const q = new URLSearchParams(location.hash.slice(1))
  expect(JSON.parse(q.get('expand')!)).toEqual([
    { key: fridayKey, direction: 'upstream' },
    { key: next.key, direction: 'downstream' },
  ])
  expect(screen.queryByLabelText('深度')).toBeNull()
})
it('opens the cross-group dependency graph of the selected date from the group grid', async () => {
  const net = loadQuotes('group')
  await press('DAG')
  const dialog = await screen.findByRole('dialog', { name: '任务 DAG' })
  expect(dialog.querySelectorAll('.dagNode')).toHaveLength(3)
  const call = net.handle.mock.calls.find(([path]) => path.includes('anchor=valuation.A'))!
  const query = new URL(call[0], 'http://desk').searchParams
  expect([query.get('start'), query.get('end')]).toEqual([taskKey.as_of_date, taskKey.as_of_date])
  expect(query.has('depth')).toBe(false)
  await press('关闭任务 DAG')
  expect(screen.queryByRole('dialog')).toBeNull()
})
it('closes the inspector when the valuation instance is unavailable in the new observation', async () => {
  const net = loadQuotes()
  await getButton('DAG')
  net.data.grid = { ...observed, items: [] }
  await press('DAG')
  await screen.findByText('当前实例不可见')
  await press('关闭')
  expect(screen.queryByText('当前实例不可见')).toBeNull()
})
it('exposes only the name, date and state of another desk’s closing price', async () => {
  const net = loadQuotes()
  net.data.grid = {
    ...observed,
    items: [
      center,
      {
        key: fridayKey,
        masked: true,
        state: 'Failure',
        parents: [],
        candidate_parents: [],
        evidence_parents: [],
        expandable: [],
      },
    ],
  }
  const price = await getButton('quotes 2026-02-06 Failure')
  expect(price.getAttribute('data-masked')).toBe('true')
  fireEvent.mouseEnter(price)
  const text = screen.getByRole('tooltip').textContent
  expect(text).toContain('Failure')
  expect(text).not.toMatch(/启动|版本|次数|时间|v0/)
  fireEvent.keyDown(price, { key: 'Escape' })
  expect(screen.queryByRole('tooltip')).toBeNull()
  fireEvent.click(price)
  fireEvent.doubleClick(price)
  expect(screen.queryByRole('button', { name: '展开直接上游' })).toBeNull()
  expect(location.hash).toContain('focus=valuation.A')
  expect(net.handle.mock.calls.some(([path]) => path.includes('instances/detail'))).toBe(false)
  const nav = await getButton('valuation.A 2026-02-09 Success')
  fireEvent.doubleClick(nav)
  await screen.findByText('收起详情')
})
it('retains the core valuation while filtering for the Friday feed', async () => {
  const net = loadQuotes()
  net.data.grid = { ...observed, items: [{ ...center, state: 'Ready' }, friday, next] }
  const current = await getButton('valuation.A 2026-02-09 Ready')
  const change = (name: string, value: string) => fireEvent.change(screen.getByLabelText(name), { target: { value } })
  await press('26-02-06 (五)')
  await waitFor(() => expect(location.hash).toContain('sort=2026-02-06'))
  change('显示状态', 'Success')
  await waitFor(() => expect(location.hash).toContain('status=Success'))
  expect(current.getAttribute('data-anchor')).toBe('true')
  expect(current.hasAttribute('disabled')).toBe(false)
  change('显示任务组', 'quotes')
  await waitFor(() => expect(location.hash).toContain('family=quotes'))
  change('起始日', '2026-02-09')
  change('截至', '2026-02-10')
  change('上限', '20')
  await press('应用范围')
  await waitFor(() =>
    expect(net.handle.mock.calls.some(([url]) => !url.includes('depth=') && url.includes('end=2026-02-10'))).toBe(true),
  )
  await press('quotes 2026-02-06 Success')
  await waitFor(() => expect(document.querySelector('.matrix footer')?.textContent).toContain('quotes'))
  await press('查看实例详情')
  await press('收起详情')
  await screen.findByText('任务列表')
  expect(document.querySelectorAll('.matrixCanvas path[data-direction=downstream]')).toHaveLength(1)
  await press('任务列表')
  await screen.findByRole('button', { name: '清空筛选' })
})
