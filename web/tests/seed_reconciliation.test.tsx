import { screen } from '@testing-library/react'
import { expect, it } from 'vitest'
import { openDesk, click, friday, market } from './seeding_fixture'
import { historyPlan } from './history_fixture'
import { proofHeaders } from '../src/seeders/seed_reference'

it('never attaches the comparison reference to a write or another endpoint', () => {
  const proof = { historyReference: 'one-use' }
  expect(proofHeaders('seeders/history', { confirmation: 'approved' }, proof)).toEqual({})
  expect(proofHeaders('seeders/graph', {}, proof)).toEqual({})
  expect(proofHeaders('seeders/history', undefined, proof)).toEqual({})
})

const batch = 'uk-december'
const key = 'pricing("UK").publish'
const latest = {
  task: key,
  version: 3,
  target: 4,
  choice: 'replaced',
  execution: 87,
  current_priority: 8000,
  requires_worker_stop: false,
  latest_ever_dispatched: true,
  sequence: 2,
  worker: null,
}
const day = { ...friday, batch, actions: [latest], include: false, status: 'registered' }

it('opens the registered version, preserving a withdrawn dispatch and its previous priority', async () => {
  openDesk(undefined, [{ ...market, history: [day], link: day }])
  await screen.findByText(/执行 ID 87.*曾派发.*派发序号 2/)
  await screen.findByText(/执行优先级 8000/)
  expect(screen.queryByText(/需要 Worker 停止确认/)).toBeNull()
  await click('查看登记实例 ' + key)
  const route = new URLSearchParams(location.hash.slice(1))
  expect(Object.fromEntries(route)).toMatchObject({
    id: key,
    date: day.day,
    source: 'run-a',
    page: 'tasks',
    runVersion: '4',
  })
})

it('keeps the original estimate distinct from the current waiting status', async () => {
  const record = {
    ...day,
    status: 'waiting',
    actions: [
      { ...latest, worker: 'ldn', requires_worker_stop: true },
      { ...latest, task: 'UK.fx', execution: 82, latest_ever_dispatched: false, sequence: 0 },
    ],
  }
  openDesk(undefined, [{ ...market, history: [record], link: record }])
  await screen.findByText(/确认时预计.*1.*需要 Worker 停止确认/)
  await screen.findByText(/执行 ID 87 · ldn/)
  await screen.findByText(/执行 ID 82.*从未派发/)
  expect(screen.queryByRole('button', { name: /查看登记实例/ })).toBeNull()
  expect(screen.queryByText(/已经停止/)).toBeNull()
})

it('distinguishes source version seven from activated version eight and inactive head nine', async () => {
  const prior = { ...friday, official: 7, version: 'seventh' }
  const net = openDesk(undefined, [{ ...market, history: [prior], link: prior }])
  Object.assign(net.data.seeders as object, {
    templates: [
      {
        template: 'pricing',
        head: 'ninth',
        version: 'eighth',
        official: 9,
        published: 8,
        sequence: 19,
        can_run: true,
        can_read: false,
      },
    ],
  })
  await click('指定日期重跑')
  expect(await screen.findByText(/参数取自 2026-02-06 登记 · 主线 v7/)).toBeTruthy()
  expect(screen.getByText(/本次求值用激活主线 v8.*激活序号 19/)).toBeTruthy()
  expect(screen.queryByText(/主线 v9/)).toBeNull()
  net.data['seeders/history'] = historyPlan('last', [], {
    context: { official: 8, sequence: 19, origin_day: friday.day, origin_official: 7 },
  })
  await screen.findByLabelText('选择任务 seeder')
  await click('预览补登记')
  await screen.findByRole('heading', { name: '核对补登记' })
  const [, options] = net.handle.mock.calls.find(([url]) => url === '/v1/seeders/history')!
  const body = JSON.parse(String(options.body))
  expect(body).toMatchObject({ series: 'uk', origin: 'friday', version: 'eighth' })
  expect(body.expressions).toBeUndefined()
  expect(body.parameters).toBeUndefined()
})

it.each([
  ['identity_changed', /身份参数.*分别登记/],
  ['history_upgrade_required', /待停影响未知.*更新/],
  ['empty_window', /没有该组的业务日/],
  ['invalid_range', /起止业务日/],
  ['inverted_window', /早于最早启动/],
] as const)('keeps valid inputs available when %s blocks registration', async (code, message) => {
  const net = openDesk()
  net.data['seeders/history'] = Response.json({ code }, { status: 422 })
  await click('指定日期重跑')
  await screen.findByText('已选 3 / 3')
  await click('预览补登记')
  expect((await screen.findByRole('alert')).textContent).toMatch(message)
  expect(screen.queryByRole('button', { name: /核对影响/ })).toBeNull()
  expect(screen.getByLabelText<HTMLInputElement>('运行日期').value).toBe(friday.day)
})

it('tracks a conflicting request ID without resubmission', async () => {
  const net = openDesk()
  net.data['seeders/history'] = historyPlan('save', [])
  await click('指定日期重跑')
  await screen.findByText('已选 3 / 3')
  await click('预览补登记')
  await click(/核对影响/)
  net.data['seeders/history'] = Response.json({ code: 'request_changed' }, { status: 409 })
  await click('确认整批登记')
  await screen.findByText(/原请求号.*不同内容/)
  expect(screen.queryByText('确认整批登记')).toBeNull()
  const calls = net.handle.mock.calls.filter(([url]) => url === '/v1/seeders/history')
  expect(calls).toHaveLength(2)
  await click('核对登记请求')
  expect(location.hash).toContain('request=' + JSON.parse(String(calls[0][1].body)).request_id)
  expect(location.hash).toContain('kind=seed')
})
