import React from 'react'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { makeNetwork, profile, logTime } from './monitor_fixture'
import { SessionGate } from '../src/session_gate'

const template = { template: 'pricing', head: 'v2', version: 'v1', published: 1, official: 2 }
const friday = {
  version: 'v1',
  group: 'pricing.UK',
  created: logTime,
  actor: 'Alice',
  target: '2026-02-09',
  day: '2026-02-06',
  official: 1,
  include: true,
  count: 9,
  status: 'registered',
  instance: { state: 'WaitTime', current: true, version: 0 },
  seeder: { argv: ['advance'], priority: 1, not_before: logTime, deadline: null, env: [] },
}
const market = {
  series: 'uk',
  template: 'pricing',
  status: 'active',
  parameters: { portfolio: 'UK', size: 2 },
  link: friday,
  history: [
    friday,
    {
      ...friday,
      created: '2026-02-05T08:00:00Z',
      day: '2026-02-05',
      actor: null,
      include: false,
      instance: null,
      reason: 'existing_seeder',
    },
  ],
}
function openDesk(rights = profile.rights, groups = [market], link = '') {
  const net = makeNetwork()
  net.data.session = { ...profile, rights }
  net.data.seeders = {
    source: 'run-a',
    templates: [
      { ...template, can_read: rights.includes('task_group_config_edit'), can_run: rights.includes('task_execute') },
      { template: 'nav', head: 'nav1', version: null, official: 1 },
    ],
    groups,
  }
  net.data['seeders/fields'] = {
    enabled: true,
    parameters: {
      portfolio: { display_title: '组合', type: 'str' },
      source: { display_title: '行情源', type: 'str', default: 'exchange' },
    },
  }
  history.replaceState({}, '', '/#page=seeders' + link)
  render(<SessionGate />)
  return net
}
afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})
const click = async (name: string | RegExp) => fireEvent.click(await screen.findByRole('button', { name }))
const fill = async (name: string | RegExp, value: string) =>
  fireEvent.change(await screen.findByLabelText(name), { target: { value } })
it('chooses the parameter series behind a linked execution even when two feeds share a rendered group ID', async () => {
  const alternate = { ...market, series: 'secondary', parameters: { ...market.parameters, size: 1 } }
  const net = openDesk(
    profile.rights,
    [alternate, market],
    '&execution=31&source=run-a&template=pricing&group=pricing.UK',
  )
  net.data['executions/31'] = {
    source: 'run-a',
    definition: { template: 'pricing', group: 'pricing.UK', parameters: { size: 2, portfolio: 'UK' } },
  }
  await screen.findByText('Seed 历史 · 2')
  const chosen = screen.getByRole('button', { name: /size=2/ })
  expect(chosen.getAttribute('aria-pressed')).toBe('true')
  expect(screen.getByRole('button', { name: /size=1/ }).getAttribute('aria-pressed')).toBe('false')
})
it('shows live dates, effective inputs and automatic preservation to a read-only operator', async () => {
  openDesk(['audit'])
  await click(/portfolio=UK/)
  expect(screen.queryByRole('button', { name: '手工 Seed' })).toBeNull()
  await click('2026-02-05')
  expect(screen.getAllByText('已保留同日 Seeder')).toHaveLength(2)
  await click('2026-02-06')
  await click('查看任务实例')
  expect(location.hash).toContain('seeder.pricing.UK')
})
it('binds a manual date to parameters, then confirms exactly one collision', async () => {
  const net = openDesk(['task_execute'])
  await click('手工 Seed')
  await screen.findByRole('option', { name: 'pricing · v1' })
  await fill(/Task Group Template/, 'pricing')
  await click('添加参数')
  await fill('参数名 1', 'portfolio')
  await fill('值 1', '"UK"')
  await click('执行 Seed')
  await screen.findByText('请选择运行日期。')
  await fill('运行日期', '2026-02-06')
  const collision = {
    status: 'confirm',
    group: 'pricing.UK',
    day: '2026-02-06',
    existing: friday.instance,
    confirmation: 'v0',
  }
  const replies = [collision, collision, collision, collision, { status: 'registered', series: 'uk' }]
  net.data['seeders/run'] = () => replies.shift()
  const confirm = vi.fn().mockReturnValueOnce(false).mockReturnValue(true)
  vi.stubGlobal('confirm', confirm)
  await click('执行 Seed')
  await waitFor(() => expect(confirm).toHaveBeenCalledOnce())
  await click('执行 Seed')
  await screen.findByText('同日实例已变化，请刷新后重新确认。')
  await click('执行 Seed')
  await screen.findByRole('status')
  const calls = net.handle.mock.calls
    .filter(([path]) => path === '/v1/seeders/run')
    .map(([, o]) => JSON.parse(String(o.body)))
  expect(calls[4]).toEqual({ ...calls[3], confirmation: 'v0' })
  expect(calls[4].expressions).toEqual({ portfolio: '"UK"' })
})
it('keeps saved parameters fixed on a backfill and permits an explicit continuation', async () => {
  const net = openDesk()
  net.data['config/read'] = { source: 'seeder.argv: seed_next(next_seeder_date)' }
  await click('查看组模板')
  await screen.findByText('seeder.argv: seed_next(next_seeder_date)')
  await click('收起组模板')
  net.data['seeders/run'] = { status: 'registered', series: 'uk' }
  await click('指定日期重跑')
  await fill('运行日期', '2026-01-30')
  expect(screen.queryByRole('button', { name: '添加参数' })).toBeNull()
  const box = screen.getByRole('checkbox') as HTMLInputElement
  expect(box.checked).toBe(false)
  fireEvent.click(box)
  await click('执行 Seed')
  await screen.findByRole('status')
  const call = net.handle.mock.calls.find(([path]) => path === '/v1/seeders/run')!
  expect(JSON.parse(String(call[1].body))).toMatchObject({ include: true, series: 'uk', parameters: market.parameters })
  await click('手工 Seed')
  await click('返回')
})
