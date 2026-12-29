import { fireEvent, screen } from '@testing-library/react'
import { historyPlan } from './history_fixture'
import { expect, it } from 'vitest'
import { click, fill, openDesk, friday, market } from './seeding_fixture'

function submitted(net: ReturnType<typeof openDesk>) {
  return net.handle.mock.calls
    .filter(([path]) => path === '/v1/seeders/history')
    .map(([, opts]) => JSON.parse(String(opts.body)))
}

const mon = '2026-02-09'
const calendar = {
  template: 'prices',
  group: 'prices("UK")',
  version: 'm3',
  official: 3,
  sequence: 8,
  targets: [{ task: 'pricing("UK").publish', target: 'prices("UK").overnight', day: friday.day }],
}
const publish = {
  day: mon,
  key: 'publish',
  task: 'pricing("UK").publish',
  decision: 'add',
  version: null,
  downstream: [],
  after: { task_id: 'publish' },
}
const preview = historyPlan('first-request', [publish], {
  days: [
    {
      day: mon,
      group: friday.group,
      target: '2026-02-10',
      omitted: ['prices', 'seeder'],
      calendar_sources: [calendar, { group: 'other()', template: 'other', restricted: true, targets: [] }],
      warnings: [{ task: publish.task, target: 'prices("UK").closing', day: friday.day }],
    },
  ],
})
it('does not round a ledger ID or erase the sign of a floating point input before Seed', async () => {
  const net = openDesk()
  net.data['seeders/history'] = preview
  Object.assign(net.data['seeders/fields'] as object, {
    identity_parameters: ['book', 'spread'],
    parameters: {
      book: { display_title: '账簿', type: 'int', default: 9007199254740992, default_literal: '9007199254740993' },
      spread: { display_title: '点差', type: 'float', default: 0, default_literal: '-0.0' },
    },
  })
  await click('手工 Seed')
  await fill(/Task Group Template/, 'pricing')
  await screen.findByText(/账簿.*默认 9007199254740993/)
  await screen.findByText(/点差.*默认 -0\.0/)
  await fill('运行日期', mon)
  for (const [index, name, value] of [
    ['1', 'book', '9007199254740993'],
    ['2', 'spread', '-0.0'],
  ]) {
    await click('添加参数')
    await fill('参数名 ' + index, name)
    await fill('输入方式 ' + index, '数值或布尔')
    await fill('值 ' + index, value)
  }
  await click('预览补登记')
  await screen.findByText(/ANY/)
  expect(screen.getByText(/来源受限/).textContent).not.toContain('undefined')
  expect(submitted(net)[0].expressions).toEqual({ book: '9007199254740993', spread: '-0.0' })
})
it('distinguishes disabled pricing from an unpublished version while retaining earlier runs', async () => {
  const net = openDesk(undefined, [{ ...market, status: 'disabled' }])
  Object.assign(net.data.seeders as object, {
    templates: [{ template: 'pricing', version: 'v2', published: 2, can_run: false, can_read: false }],
  })
  await screen.findByRole('heading', { name: /pricing.*模板已禁用/ })
  await screen.findByText(/激活版本 v2/)
  expect(screen.queryByRole('button', { name: '指定日期重跑' })).toBeNull()
  await screen.findByRole('button', { name: friday.day })
})
it('selects just publication, reports an unregistered candidate, then rebuilds the date range with no Seeder', async () => {
  const net = openDesk()
  net.data['seeders/history'] = preview
  await click('手工 Seed')
  await fill(/Task Group Template/, 'pricing')
  await fill('运行日期', mon)
  await screen.findByText('已选 3 / 3')
  const check = (name: string) => screen.getByRole('checkbox', { name }) as HTMLInputElement
  expect(check('选择任务 seeder').checked).toBe(true)
  await click('清空')
  expect((screen.getByText('预览补登记') as HTMLButtonElement).disabled).toBe(true)
  fireEvent.click(check('选择任务 publish'))
  await click('预览补登记')
  await screen.findByText(/ANY/)
  expect(screen.getByText(/prices\("UK"\).*main v3/)).toBeTruthy()
  expect(screen.getByText(/prices\("UK"\)\.overnight/).textContent).toContain(friday.day)
  expect(screen.getByText(/prices\("UK"\)\.closing/).textContent).toContain(friday.day)
  expect(submitted(net)[0]).toMatchObject({ task_names: ['publish'], include: false })
  await click('调整范围')
  await click('反选')
  expect(check('选择任务 publish').checked).toBe(false)
  expect(check('选择任务 seeder').checked).toBe(true)
  fireEvent.click(check('选择任务 prices'))
  await click('预览补登记')
  await screen.findByText(/ANY/)
  expect(submitted(net)[1]).toMatchObject({ task_names: ['seeder'], include: true })
  await click('调整范围')
  await click('清空')
  await fill('登记范围', 'range')
  expect(screen.queryByRole('checkbox', { name: '选择任务 seeder' })).toBeNull()
  expect(check('选择任务 prices').checked).toBe(false)
  expect((screen.getByText('预览补登记') as HTMLButtonElement).disabled).toBe(true)
  await click('全选')
  await fill('登记范围', 'day')
  expect(check('选择任务 seeder').checked).toBe(false)
  expect(check('选择任务 prices').checked).toBe(true)
  expect(check('选择任务 publish').checked).toBe(true)
  await fill('登记范围', 'range')
  await fill('截至业务日', '2026-02-10')
  await click('预览补登记')
  await screen.findByText(/ANY/)
  expect(submitted(net)[2]).toMatchObject({ task_names: ['prices', 'publish'], include: false })
  expect(new Set(submitted(net).map((s) => s.request_id)).size).toBe(3)
})
it('locks the historical parameters chosen by the operator, not the later live continuation', async () => {
  const old = {
    ...friday,
    origin: 'old',
    parameters: { portfolio: 'UK', source: 'backup', size: 9007199254740992 },
    day: '2026-01-02',
    parameter_literals: { size: '9007199254740993' },
    calendar_sources: [calendar, { group: 'other()', template: 'other', restricted: true, targets: [] }],
    omitted: ['publish'],
  }
  const net = openDesk(['task_execute'], [{ ...market, history: [friday, old] }])
  net.data['seeders/history'] = preview
  await click(old.day)
  expect(screen.getByText('backup')).toBeTruthy()
  expect(screen.getByText('9007199254740993')).toBeTruthy()
  expect(screen.getByText(/未选.*publish/)).toBeTruthy()
  await click('指定日期重跑')
  await fill('运行日期', mon)
  await screen.findByText(/参数取自 2026-01-02 登记 · 主线 v1/)
  expect(await screen.findByText('9007199254740993')).toBeTruthy()
  expect(screen.queryByLabelText('参数名 1')).toBeNull()
  await click('预览补登记')
  await click(/核对影响/)
  net.data['seeders/history'] = { status: 'waiting', series: 'uk', batch: 'confirmed' }
  await click('确认整批登记')
  const [first, confirmed] = submitted(net)
  expect(first).toMatchObject({
    origin: 'old',
    series: 'uk',
    task_names: ['prices', 'publish', 'seeder'],
    include: true,
  })
  expect(first.parameters).toBeUndefined()
  expect(first.expressions).toBeUndefined()
  expect(confirmed).toMatchObject({ ...first, confirmation: 'first-request' })
})
