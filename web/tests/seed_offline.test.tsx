import { fireEvent, screen, waitFor } from '@testing-library/react'
import { expect, it } from 'vitest'
import { openDesk, click, fill } from './seeding_fixture'
import { historyPlan } from './history_fixture'

it('closes a replay when the graph confirms that its original registration is gone', async () => {
  const net = openDesk()
  net.data['seeders/graph'] = Response.json({ code: 'series_changed' }, { status: 409 })
  await click('指定日期重跑')
  await screen.findByText('已选 3 / 3')
  await screen.findByText(/来源记录或原参数已变化/, {}, { timeout: 3500 })
  expect(screen.queryByText('预览补登记')).toBeNull()
})

it('rechecks the active publication without dropping an unsubmitted market selection', async () => {
  const net = openDesk()
  const owner = net.data.session
  await click('指定日期重跑')
  await screen.findByText('已选 3 / 3')
  fireEvent.click(screen.getByLabelText('选择任务 publish'))
  await fill('运行日期', '2026-02-03')
  const reads = () => net.handle.mock.calls.filter(([url]) => url === '/v1/seeders').length
  const before = reads()
  net.data.session = new Error('offline')
  window.dispatchEvent(new Event('online'))
  await screen.findByText(/暂时无法核实连接/)
  expect(screen.getByRole<HTMLButtonElement>('button', { name: '预览补登记' }).disabled).toBe(true)
  net.data.session = owner
  await click('重新核对并刷新')
  await waitFor(() => expect(reads()).toBeGreaterThan(before))
  await screen.findByText('已选 2 / 3')
  expect(screen.getByLabelText<HTMLInputElement>('运行日期').value).toBe('2026-02-03')
  expect(screen.getByLabelText<HTMLInputElement>('选择任务 publish').checked).toBe(false)
  await waitFor(() =>
    expect(screen.getByRole<HTMLButtonElement>('button', { name: '预览补登记' }).disabled).toBe(false),
  )
})

it.each([{}, null, { status: 'registered', series: 'uk' }, { status: 'bad', series: 'uk', batch: 'other' }])(
  'keeps a confirmed batch under its original number after an incomplete response %j',
  async (reply) => {
    const net = openDesk()
    net.data['seeders/history'] = historyPlan('save', [])
    await click('指定日期重跑')
    await screen.findByText('已选 3 / 3')
    await click('预览补登记')
    await click(/核对影响/)
    net.data['seeders/history'] = Response.json(reply)
    await click('确认整批登记')
    await screen.findByText(/登记结果待核实/)
    expect(screen.queryByText('确认整批登记')).toBeNull()
    const calls = net.handle.mock.calls.filter(([url]) => url === '/v1/seeders/history')
    expect(calls).toHaveLength(2)
    const first = JSON.parse(String(calls[0][1].body))
    await click('核对登记请求')
    expect(new URLSearchParams(location.hash.slice(1)).get('request')).toBe(first.request_id)
  },
)
