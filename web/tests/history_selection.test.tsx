import { screen, fireEvent } from '@testing-library/react'
import { expect, it } from 'vitest'
import { historyPlan } from './history_fixture'
import { logTime } from './monitor_fixture'
import { openDesk, click, fill, market, friday } from './seeding_fixture'
import { showTime } from '../src/desk_client'

it('shows when replacing a delayed quote will discard an extension granted by an earlier recovery', async () => {
  const net = openDesk()
  const definition = { task_id: 'quotes', deadline: '2026-02-06T07:00:00Z' }
  const row = {
    day: friday.day,
    key: 'fri',
    task: 'pricing("UK").quotes',
    version: 1,
    decision: 'choose',
    state: 'WaitDependency',
    before: definition,
    after: definition,
    same: true,
    deadline_override: '2026-02-09T18:00:00Z',
    execution: 6,
    downstream: [],
  }
  net.data['seeders/history'] = historyPlan('prices', [row])
  await click('指定日期重跑')
  await fill('运行日期', row.day)
  await click('预览补登记')
  await screen.findByRole('heading', { name: '核对补登记' })
  await click('全部重叠项换版')
  await click(/核对影响/)
  expect(screen.getByText('当前执行截止 ' + showTime(row.deadline_override))).toBeTruthy()
  expect(screen.getByText(showTime(definition.deadline))).toBeTruthy()
  expect(screen.getByText(/预计过期 1 项/)).toBeTruthy()
})

it(
  'checks the selected dates and compares overlapping versions before an all-or-nothing batch',
  { timeout: 15000 },
  async () => {
    const net = openDesk()
    const definition = { task_id: 'prices', priority: 3000, initial_state: 'Initialized', skip_when: false }
    const row = {
      day: '2026-02-06',
      task: 'quotes',
      key: 'fri',
      decision: 'choose',
      version: 0,
      state: 'Running',
      execution: 7,
      worker: 'uk',
      downstream: ['nav'],
      before: definition,
      after: { ...definition, priority: 4200 },
      updated: '2026-02-06T12:00:00Z',
    }
    net.data['seeders/history'] = historyPlan('observed', [
      { ...row, requires_worker_stop: true, latest_ever_dispatched: true },
      { ...row, day: '2026-02-09', key: 'mon', same: true, execution: null, after: definition },
    ])
    await click('指定日期重跑')
    await fill('运行日期', '2026-02-06')
    await fill('登记范围', 'range')
    await click('预览补登记')
    await screen.findByText(/请选择不早于/)
    await fill('截至业务日', '2026-02-09')
    await fill(/统一最晚启动/, '2026-02-12T18:00')
    await click('预览补登记')
    await click('调整范围')
    await click('预览补登记')
    await click('比较版本')
    await screen.findByText(/拟登记版本.*激活主线 v1/)
    await click('比较版本')
    await click('相同')
    await click('关闭比较')
    await click('全部重叠项换版')
    await click('反选全部重叠项')
    const box = screen.getByLabelText('换版 2026-02-06 quotes') as HTMLInputElement
    expect(box.checked).toBe(false)
    fireEvent.click(box)
    fireEvent.click(box)
    expect(box.checked).toBe(false)
    fireEvent.click(box)
    await click(/核对影响 · 1 项/)
    await screen.findByText(/2026-02-06 quotes @ uk/)
    await click('返回选择')
    await click(/核对影响/)
    fireEvent.click(screen.getByLabelText('已核对 1 条待停执行，整批将等待'))
    net.data['seeders/history'] = { status: 'waiting', series: 'uk', batch: 'confirmed' }
    await click('确认整批登记')
    await screen.findByRole('status')
    const call = net.handle.mock.calls.filter(([path]) => path === '/v1/seeders/history').at(-1)!
    expect(JSON.parse(String(call[1].body))).toMatchObject({
      confirmation: 'observed',
      selected: ['fri'],
      include: false,
      end: '2026-02-09',
      deadline: new Date('2026-02-12T18:00').toISOString(),
    })
  },
)

it('blocks an impossible deadline for additions and replacements, never for retained prices', async () => {
  const net = openDesk()
  const row = {
    day: '2026-02-09',
    task: 'closing',
    key: 'mon',
    decision: 'choose',
    version: 1,
    invalid_window: true,
    execution: null,
    after: { not_before: '2026-02-09T18:00:00Z', deadline: '2026-02-09T17:00:00Z' },
    downstream: [],
  }
  const opening = {
    ...row,
    task: 'opening',
    key: 'open',
    decision: 'add',
    version: null,
    invalid_window: false,
    after: {},
  }
  net.data['seeders/history'] = historyPlan('quotes', [opening, row])
  await click('指定日期重跑')
  await fill('运行日期', '2026-02-09')
  await fill(/统一最晚启动/, '2026-02-09T17:00')
  await click('预览补登记')
  await screen.findByText(/截止早于最早启动/)
  const next = () => screen.getByRole('button', { name: /核对影响/ }) as HTMLButtonElement
  expect(next().disabled).toBe(true)
  await click('全部重叠项换版')
  expect(next().disabled).toBe(true)
  expect(screen.getByRole('alert').textContent).toContain('2026-02-09 closing')
  await click('反选全部重叠项')
  expect(next().disabled).toBe(false)
  await click('调整范围')
  net.data['seeders/history'] = historyPlan('new', [{ ...row, decision: 'add', version: null }])
  await click('预览补登记')
  await screen.findByRole('alert')
  expect(next().disabled).toBe(true)
})

it(
  'tracks a batch across different daily inputs, equal timestamps and a later active continuation',
  { timeout: 15000 },
  async () => {
    const net = openDesk()
    const row = {
      day: '2026-02-02',
      task: 'prices',
      key: 'mon',
      decision: 'choose',
      version: 1,
      after: {},
      execution: 84,
      downstream: [],
    }
    net.data['seeders/history'] = historyPlan('observed', [row])
    await click('指定日期重跑')
    await fill('运行日期', row.day)
    await click('预览补登记')
    await screen.findByRole('heading', { name: '核对补登记' })
    await click('全部重叠项换版')
    await click(/核对影响/)
    const batch = 'historical-uk'
    const run = {
      ...friday,
      origin: 'run',
      batch,
      day: row.day,
      include: false,
      status: 'waiting',
      reason: 'historical',
      deadline: logTime,
      actions: [
        { task: 'prices', choice: 'replaced', version: 1, target: 2, execution: 84, worker: 'ldn' },
        { task: 'fx', choice: 'replaced', version: 0, target: 1, execution: 22, worker: null },
        { task: 'fx-uk', choice: 'added', version: null, target: 0 },
      ],
    }
    const kept = {
      ...run,
      origin: 'kept',
      parameters: { portfolio: 'UK', source: 'secondary-close' },
      day: '2026-02-03',
      status: 'unchanged',
      actions: [{ task: 'nav', choice: 'kept', version: 1, target: 1 }],
    }
    const failed = {
      ...run,
      origin: 'failed',
      day: '2026-01-30',
      batch: 'rejected-uk',
      status: 'rejected',
      rejection: 'history_changed',
    }
    const backup = {
      ...market,
      series: 'alternate',
      parameters: { portfolio: 'UK', source: 'secondary-close' },
      history: [kept],
    }
    Object.assign(net.data.seeders as object, { groups: [{ ...market, history: [friday, run, failed] }, backup] })
    net.data['seeders/history'] = { status: 'pending', series: 'uk', batch }
    await click('确认整批登记')
    await screen.findByText(/执行 ID 84 · ldn/)
    await screen.findByText(/执行 ID 22.*未知/)
    expect((screen.getByLabelText('补登记批次') as HTMLSelectElement).value).toBe(batch)
    expect(screen.queryByRole('button', { name: friday.day })).toBeNull()
    await click(kept.day)
    await screen.findByText('secondary-close')
    await screen.findByText('nav')
    await fill('补登记批次', failed.batch)
    await screen.findByText(/原任务或派发已变化/)
    await fill('补登记批次', '')
    expect(screen.queryByRole('button', { name: kept.day })).toBeNull()
    await click(friday.day)
    await screen.findByRole('button', { name: '查看任务实例' })
  },
)

it('excludes paused and skipped inputs from the deadline impact count before tracking a delayed receipt', async () => {
  const net = openDesk()
  const day = '2026-02-02',
    past = '2021-01-01',
    future = '2099-01-01'
  const states = [
    { deadline: past },
    { deadline: past, skip_when: true },
    { deadline: past, initial_state: 'Paused' },
    { not_before: future },
    { not_before: past, deadline: future },
  ]
  net.data['seeders/history'] = historyPlan(
    't',
    states.map((after, i) => ({
      key: 'uk' + i,
      task: 'NAV' + i,
      decision: 'add',
      version: null,
      execution: null,
      day,
      after,
      downstream: [],
    })),
  )
  await click('指定日期重跑')
  await fill('运行日期', day)
  await click('预览补登记')
  await click(/核对影响/)
  await screen.findByText(/已到启动窗口 1 项.*预计过期 1 项/)
  net.data['seeders/history'] = { status: 'pending', series: 'uk', batch: 'finance' }
  await click('确认整批登记')
  await screen.findByText(/正在核对批次 finance/)
})

it('refuses a disabled template before previewing historical prices', async () => {
  const net = openDesk()
  net.data['seeders/fields'] = { enabled: false }
  await click('指定日期重跑')
  await screen.findByText('模板已禁用')
  expect((screen.getByRole('button', { name: '预览补登记' }) as HTMLButtonElement).disabled).toBe(true)
})

it('keeps a restricted execution link out of the unrelated default series', async () => {
  const net = openDesk(['audit'], [market], '&execution=31&source=run-a&template=pricing&group=pricing("UK")')
  net.data['executions/31'] = {
    source: 'run-a',
    definition: { template: 'pricing', group: friday.group, parameters: {} },
  }
  await screen.findByText(/没有对应的可见编排/)
})
