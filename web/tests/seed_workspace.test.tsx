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
      { template: 'nav', head: 'nav1', version: null, official: 1, can_run: rights.includes('task_execute') },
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
  net.data['config/read'] = new Error('offline')
  await click('查看组模板')
  await screen.findByText(/连接中断/)
  net.data['seeders/history'] = {
    confirmation: 'frozen',
    items: [{day:'2026-01-30', task:'quotes',key:'quotes',version:null,updated:'',after:{},execution:null,downstream:[]}],
  }
  await click('指定日期重跑')
  await fill('运行日期', '2026-01-30')
  expect(screen.queryByRole('button', { name: '添加参数' })).toBeNull()
  const box = screen.getByRole('checkbox') as HTMLInputElement
  expect(box.checked).toBe(false)
  fireEvent.click(box)
  await click('预览补登记')
  await click(/核对影响/)
  net.data['seeders/history'] = { status: 'registered', series: 'uk' }
  await click('确认整批登记')
  await screen.findByRole('status')
  const call = net.handle.mock.calls.filter(([path]) => path === '/v1/seeders/history').at(-1)!
  expect(JSON.parse(String(call[1].body))).toMatchObject({ confirmation: 'frozen', selected: [], include: true, series: 'uk', parameters: market.parameters })
  await click('手工 Seed')
  await click('返回')
})

it('checks the selected dates and compares overlapping versions before an all-or-nothing batch', async () => {
  const net = openDesk()
  const definition = { task_id:'prices',priority:3000,initial_state:'Initialized',skip_when:false }
  const row = {
    day:'2026-02-06',task:'quotes',key:'fri',version:0,state:'Running',execution:7,
    worker:'uk',downstream:['nav'],before:definition,after:{...definition,priority:4200},updated:'2026-02-06T12:00:00Z',
  }
  net.data['seeders/history'] = {
    confirmation:'observed',
    items:[row,{...row,day:'2026-02-09',key:'mon',same:true,execution:null,after:definition}],
  }
  await click('指定日期重跑')
  await fill('运行日期','2026-02-06')
  await fill('登记范围','range')
  await click('预览补登记')
  await screen.findByText(/请选择不早于/)
  await fill('截至业务日','2026-02-09')
  await fill(/统一最晚启动/,'2026-02-12T18:00')
  await click('预览补登记')
  await click('调整范围')
  await click('预览补登记')
  await click('比较版本')
  await screen.findByText('拟登记版本')
  await click('比较版本')
  await click('相同')
  await click('关闭比较')
  await click('全选')
  await click('反选')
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
  net.data['seeders/history']={status:'waiting',series:'uk'}
  await click('确认整批登记')
  await screen.findByRole('status')
  const call=net.handle.mock.calls.filter(([path])=>path==='/v1/seeders/history').at(-1)!
  expect(JSON.parse(String(call[1].body))).toMatchObject({
    confirmation:'observed', selected:['fri'],include:false,end:'2026-02-09',
    deadline:new Date('2026-02-12T18:00').toISOString(),
  })
})

it('blocks an impossible deadline for additions and replacements, never for retained prices', async () => {
  const net = openDesk()
  const row = {
    day:'2026-02-09', task:'closing', key:'mon', version:1, invalid_window:true, execution:null,
    after:{not_before:'2026-02-09T18:00:00Z', deadline:'2026-02-09T17:00:00Z'}, downstream:[],
  }
  const opening = {...row, task:'opening', key:'open', version:null, invalid_window:false, after:{}}
  net.data['seeders/history'] = { confirmation:'quotes', items:[opening, row] }
  await click('指定日期重跑')
  await fill('运行日期','2026-02-09')
  await fill(/统一最晚启动/,'2026-02-09T17:00')
  await click('预览补登记')
  await screen.findByText(/截止早于最早启动/)
  const next = () => screen.getByRole('button',{name:/核对影响/}) as HTMLButtonElement
  expect(next().disabled).toBe(false)
  await click('全选')
  expect(next().disabled).toBe(true)
  expect(screen.getByRole('alert').textContent).toContain('2026-02-09 closing')
  await click('反选')
  expect(next().disabled).toBe(false)
  await click('调整范围')
  net.data['seeders/history'] = { confirmation:'new', items:[{...row,version:null}] }
  await click('预览补登记')
  await screen.findByRole('alert')
  expect(next().disabled).toBe(true)
})

it('tracks a batch across different daily inputs, equal timestamps and a later active continuation', async () => {
  const net = openDesk()
  const row = { day:'2026-02-02', task:'prices', key:'mon', version:1, after:{}, execution:84, downstream:[] }
  net.data['seeders/history'] = { confirmation:'observed', items:[row] }
  await click('指定日期重跑')
  await fill('运行日期',row.day)
  await click('预览补登记')
  await click('全选')
  await click(/核对影响/)
  const batch = 'historical-uk'
  const run = { ...friday, batch, day:row.day, include:false, status:'waiting', reason:'historical',deadline:logTime,
    actions:[{task:'prices',choice:'replaced',version:1,target:2,execution:84,worker:'ldn'},
      {task:'fx',choice:'replaced',version:0,target:1,execution:22,worker:null},
      {task:'fx-uk',choice:'added',version:null,target:0}] }
  const kept = { ...run, day:'2026-02-03',status:'unchanged', actions:[{task:'nav',choice:'kept',version:1,target:1}] }
  const failed = { ...run, day:'2026-01-30', batch:'rejected-uk', status:'rejected', rejection:'history_changed' }
  const backup = {...market, series:'alternate', parameters:{portfolio:'UK',source:'secondary-close'}, history:[kept]}
  Object.assign(net.data.seeders as object, {groups:[{...market,history:[friday,run,failed]},backup]})
  net.data['seeders/history'] = {status:'pending',series:'uk',batch}
  await click('确认整批登记')
  await screen.findByText(/执行 ID 84 · ldn/)
  await screen.findByText('执行 ID 22 · 未派发')
  expect((screen.getByLabelText('补登记批次') as HTMLSelectElement).value).toBe(batch)
  expect(screen.queryByRole('button',{name:friday.day})).toBeNull()
  await click(kept.day)
  await screen.findByText('secondary-close')
  await screen.findByText('nav')
  await fill('补登记批次',failed.batch)
  await screen.findByText(/原任务或派发已变化/)
  await fill('补登记批次','')
  expect(screen.queryByRole('button',{name:kept.day})).toBeNull()
  await click(friday.day)
  await screen.findByRole('button',{name:'查看任务实例'})
})

it('excludes paused and skipped inputs from the deadline impact count before tracking a delayed receipt', async () => {
  const net = openDesk()
  const day = '2026-02-02', past = '2021-01-01', future = '2099-01-01'
  const states = [{deadline:past},{deadline:past,skip_when:true},{deadline:past,initial_state:'Paused'},
    {not_before:future},{not_before:past,deadline:future}]
  net.data['seeders/history'] = {confirmation:'t',items:states.map((after,i)=>({
    key:'uk'+i, task:'NAV'+i, version:null, execution:null, day, after, downstream:[],
  }))}
  await click('指定日期重跑')
  await fill('运行日期',day)
  await click('预览补登记')
  await click(/核对影响/)
  await screen.findByText(/已到启动窗口 1 项.*预计过期 1 项/)
  net.data['seeders/history']={status:'pending',series:'uk',batch:'finance'}
  await click('确认整批登记')
  await screen.findByText(/正在核对批次 finance/)
})

it('refuses a disabled template before previewing historical prices', async () => {
  const net = openDesk()
  net.data['seeders/fields'] = {enabled:false}
  await click('指定日期重跑')
  await screen.findByText('模板已禁用')
  expect((screen.getByRole('button',{name:'预览补登记'}) as HTMLButtonElement).disabled).toBe(true)
})

it('keeps a restricted execution link out of the unrelated default series', async () => {
  const net = openDesk(['audit'], [market], '&execution=31&source=run-a&template=pricing&group=pricing.UK')
  net.data['executions/31'] = {source:'run-a',definition:{template:'pricing',group:'pricing.UK',parameters:{}}}
  await screen.findByText(/没有对应的可见编排/)
})
