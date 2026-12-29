import { screen, fireEvent } from '@testing-library/react'
import { expect, it } from 'vitest'
import { historyPlan } from './history_fixture'
import { profile } from './monitor_fixture'
import { openDesk, click, fill, market, friday } from './seeding_fixture'

it('chooses a linked historical input even when the live continuation has different parameters', async () => {
  const us = { ...friday, group: 'pricing("US")', parameters: { portfolio: 'US', size: 1 } }
  const active = { ...friday, origin: 'next', parameters: { ...market.parameters, size: 3 } }
  const alternate = {
    ...market,
    series: 'secondary',
    parameters: us.parameters,
    group: us.group,
    link: us,
    history: [us],
  }
  const net = openDesk(
    profile.rights,
    [alternate, { ...market, parameters: active.parameters, link: active, history: [active, friday] }],
    '&execution=31&source=run-a&template=pricing&group=pricing("UK")',
  )
  net.data['executions/31'] = {
    source: 'run-a',
    key: { as_of_date: friday.day },
    definition: {
      template: 'pricing',
      version: 'v1',
      group: friday.group,
      parameters: { size: 2, portfolio: 'UK' },
      submission: 'desk.friday',
    },
  }
  await screen.findByText('Seed 历史 · 2')
  const chosen = screen.getByRole('button', { name: /size=3/ })
  expect(chosen.getAttribute('aria-pressed')).toBe('true')
  expect(screen.getByRole('button', { name: /size=1/ }).getAttribute('aria-pressed')).toBe('false')
})
it('links ordinary quotes to their exact Friday registration despite matching Monday parameters', async () => {
  const monday = { ...friday, day: '2026-02-09', origin: 'monday' }
  const net = openDesk(
    profile.rights,
    [{ ...market, link: monday, history: [monday, friday] }],
    '&execution=31&source=run-a&template=pricing&group=pricing("UK")',
  )
  net.data['executions/31'] = {
    source: 'run-a',
    key: { as_of_date: friday.day },
    definition: {
      template: 'pricing',
      group: friday.group,
      version: 'v1',
      parameters: friday.parameters,
      submission: 'desk.friday',
    },
  }
  await screen.findByText('Seeder 参数 · ' + friday.day + ' · main v1')
})
it.each([
  ['retired', friday.day, 'desk.friday'],
  ['run-a', '2026-02-09', 'desk.friday'],
  ['run-a', friday.day, null],
  ['run-a', friday.day, 'desk.unavailable'],
])('does not guess a managed receipt from rounded inputs (%s, %s, %s)', async (runtime, day, submission) => {
  const run = { ...friday, runtime_source: runtime!, parameters: { portfolio: 'UK', size: 9007199254740992 } }
  const net = openDesk(
    profile.rights,
    [{ ...market, link: run, history: [run] }],
    '&execution=31&source=run-a&template=pricing&group=pricing("UK")',
  )
  net.data['executions/31'] = {
    source: 'run-a',
    key: { as_of_date: day },
    definition: { template: 'pricing', version: 'v1', group: friday.group, parameters: run.parameters, submission },
  }
  await screen.findByText(/没有对应的可见编排/)
  expect(screen.queryByText(/Seed 历史/)).toBeNull()
  expect(screen.queryByText('预览补登记')).toBeNull()
})
it('shows live dates, effective inputs and automatic preservation to a read-only operator', async () => {
  openDesk(['audit'])
  await click(/portfolio=UK/)
  expect(screen.queryByRole('button', { name: '手工 Seed' })).toBeNull()
  await click('2026-02-05')
  expect(screen.getAllByText('已保留同日 Seeder')).toHaveLength(2)
  await click('2026-02-06')
  await click('查看任务实例')
  expect(decodeURIComponent(location.hash)).toContain('pricing("UK").seeder')
})
it('binds a manual date to parameters, then confirms exactly one collision', async () => {
  const net = openDesk(['task_execute'])
  await click('手工 Seed')
  await screen.findByRole('option', { name: 'pricing · v1' })
  await fill(/Task Group Template/, 'pricing')
  await click('添加参数')
  await fill('参数名 1', 'portfolio')
  await fill('值 1', '"UK"')
  await click('预览补登记')
  await screen.findByText('请选择运行日期。')
  await fill('运行日期', '2026-02-06')
  const row = {
    decision: 'choose',
    reason: 'Seeder already present.',
    day: friday.day,
    task: 'pricing("UK").seeder',
    key: 'seeder',
    version: 0,
    execution: null,
    after: { task_id: 'seeder' },
    downstream: [],
  }
  net.data['seeders/history'] = historyPlan('v0', [row])
  await click('预览补登记')
  await screen.findByText('Seeder already present.')
  await click('全部重叠项换版')
  await click(/核对影响/)
  net.data['seeders/history'] = { status: 'registered', series: 'uk', batch: 'confirmed' }
  await click('确认整批登记')
  await screen.findByRole('status')
  const calls = net.handle.mock.calls
    .filter(([path]) => path === '/v1/seeders/history')
    .map(([, o]) => JSON.parse(String(o.body)))
  expect(calls[1]).toEqual({ ...calls[0], selected: ['seeder'], confirmation: 'v0' })
  expect(calls[1].expressions).toEqual({ portfolio: '"UK"' })
})
it('keeps saved parameters fixed on a backfill and permits an explicit continuation', async () => {
  const net = openDesk()
  net.data['config/read'] = { source: 'seeder.argv: seed_next(next_seeder_date)' }
  await click('查看组模板')
  await screen.findByText('seeder.argv: seed_next(next_seeder_date)')
  await click('收起组模板')
  net.data['config/read'] = new Error('offline')
  await click('查看组模板')
  await screen.findByText(/连接中断/)
  net.data['seeders/history'] = historyPlan('frozen', [
    {
      day: '2026-01-30',
      task: 'quotes',
      key: 'quotes',
      decision: 'add',
      version: null,
      updated: '',
      after: {},
      execution: null,
      downstream: [],
    },
  ])
  await click('指定日期重跑')
  await fill('运行日期', '2026-01-30')
  expect(screen.queryByRole('button', { name: '添加参数' })).toBeNull()
  const box = await screen.findByRole<HTMLInputElement>('checkbox', { name: '选择任务 seeder' })
  expect(box.checked).toBe(true)
  fireEvent.click(box)
  fireEvent.click(box)
  await click('预览补登记')
  await click(/核对影响/)
  net.data['seeders/history'] = { status: 'registered', series: 'uk', batch: 'confirmed' }
  await click('确认整批登记')
  await screen.findByRole('status')
  const call = net.handle.mock.calls.filter(([path]) => path === '/v1/seeders/history').at(-1)!
  expect(JSON.parse(String(call[1].body))).toMatchObject({
    confirmation: 'frozen',
    selected: [],
    include: true,
    series: 'uk',
    origin: friday.origin,
  })
  await click('手工 Seed')
  await click('返回')
})
it('looks up the original registration after losing the acknowledgement instead of posting another window', async () => {
  const net = openDesk()
  const row = {
    day: friday.day,
    key: 'close',
    task: 'LSE.close',
    decision: 'replace',
    version: 1,
    execution: 6,
    downstream: [],
    after: { task_id: 'close' },
  }
  const removed = { ...row, key: 'legacy', task: 'LSE.old', decision: 'keep', after: null, downstream: ['NAV.close'] }
  net.data['seeders/history'] = historyPlan('new-feed', [row, removed])
  await click('指定日期重跑')
  await fill('运行日期', friday.day)
  await click('预览补登记')
  expect(await screen.findByText('旧键保留')).toBeTruthy()
  expect(screen.getByText(/仍被引用.*NAV.close/)).toBeTruthy()
  await click('核对影响 · 1 项')
  net.data['seeders/history'] = new Error('Disconnected after acceptance')
  await click('确认整批登记')
  await screen.findByText(/原请求的结果尚未核实/)
  expect(screen.queryByRole('button', { name: '确认整批登记' })).toBeNull()
  fireEvent.click(screen.getByRole('link', { name: 'Worker' }))
  await screen.findByText('Worker 状态')
  const posts = net.handle.mock.calls.filter(([p]) => p === '/v1/seeders/history')
  expect(posts).toHaveLength(2)
  await click(/核对原请求/)
  expect(location.hash).toContain('request=' + JSON.parse(String(posts[1][1].body)).request_id)
  expect(location.hash).toContain('kind=seed')
  await screen.findByText(/尚未核实原运行库的回执/)
  expect(net.handle.mock.calls.filter(([p]) => p === '/v1/seeders/history')).toHaveLength(2)
})
