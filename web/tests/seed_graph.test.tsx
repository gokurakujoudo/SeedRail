import React from 'react'
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { expect, it, vi } from 'vitest'
import { click, fill, friday, openDesk } from './seeding_fixture'
import { historyPlan } from './history_fixture'
import { makeNetwork, profile } from './monitor_fixture'
import { SessionContext } from '../src/desk_client'
import { SeedForm } from '../src/seeders/seed_form'

const key = (name: string) => ({ task_instance_id: name, as_of_date: friday.day })
const fx = key('market("UK").fx')
const prices = key('pricing("UK").prices')
const publish = key('pricing("UK").publish')
const seeder = key('pricing("UK").seeder')
const nav = key('fund("UK").nav')
const chart = {
  source: 'run-a',
  items: [
    { key: prices, name: 'prices', parents: [fx] },
    { key: publish, name: 'publish', parents: [prices] },
    { key: seeder, name: 'seeder', parents: [publish] },
    { key: fx, name: null, parents: [] },
    { key: nav, name: null, parents: [publish], version: 0 },
  ],
  restricted: false,
  incomplete: [],
}

const box = (name: string) => screen.getByLabelText('选择任务 ' + name) as HTMLInputElement
const node = (item: typeof prices) =>
  screen.findByRole('button', { name: item.task_instance_id + ' · ' + item.as_of_date })
const graphs = (net: ReturnType<typeof openDesk>) =>
  net.handle.mock.calls.filter(([url]) => url === '/v1/seeders/graph').map(([, opts]) => JSON.parse(String(opts.body)))

it('keeps all local checkboxes in sync with the DAG and never includes external neighbours', async () => {
  const net = openDesk()
  net.data['seeders/graph'] = chart
  net.data['seeders/history'] = historyPlan('empty', [])
  await click('指定日期重跑')
  const publication = await node(publish)
  expect(net.handle.mock.calls.some(([url]) => url.includes('names_only=true'))).toBe(true)
  expect(graphs(net)[0]).toMatchObject({ day: friday.day, origin: friday.origin, series: 'uk' })
  expect(graphs(net)[0].parameters).toBeUndefined()
  for (const item of [prices, publish, seeder]) expect((await node(item)).getAttribute('aria-pressed')).toBe('true')
  for (const item of [nav, fx]) expect(((await node(item)) as HTMLButtonElement).disabled).toBe(true)
  expect(screen.queryByRole('button', { name: /^展开 / })).toBeNull()
  const visit = vi.fn()
  vi.stubGlobal('open', () => ({ opener: null, location: { replace: visit } }))
  fireEvent.doubleClick((await node(nav)).closest('.dagCard')!)
  expect(visit).not.toHaveBeenCalled()
  fireEvent.click(
    screen.getByRole('button', { name: '在新标签页打开任务详情 ' + nav.task_instance_id + ' · ' + friday.day }),
  )
  expect(visit.mock.calls[0][0]).toContain('source=run-a&runVersion=0')
  expect((await node(fx)).closest('.dagCard')!.querySelector('.dagOpen')).toBeNull()
  expect(visit).toHaveBeenCalledTimes(1)
  fireEvent.click(publication)
  expect(box('publish').checked).toBe(false)
  expect(box('prices').checked).toBe(true)
  fireEvent.click(box('seeder'))
  expect((await node(seeder)).getAttribute('aria-pressed')).toBe('false')
  await click('清空')
  fireEvent.click(publication)
  expect(graphs(net)).toHaveLength(1)
  await click('预览补登记')
  await screen.findByText('核对补登记')
  const call = net.handle.mock.calls.find(([path]) => path === '/v1/seeders/history')!
  expect(JSON.parse(String(call[1].body))).toMatchObject({ task_names: ['publish'], include: false })
})

it('requests relationships only for complete inputs and removes the graph for date ranges', async () => {
  const net = openDesk()
  net.data['seeders/graph'] = { ...chart, restricted: true, incomplete: ['publish'] }
  await click('手工 Seed')
  await fill(/任务组模板/, 'pricing')
  await fill('运行日期', friday.day)
  await screen.findByText(/填写必填参数/)
  expect(graphs(net)).toEqual([])
  await click('填写参数 portfolio')
  await fill('值 1', 'UK')
  await node(publish)
  expect(graphs(net)[0].parameters).toEqual({ portfolio: 'UK' })
  expect(screen.getByText(/超出可见范围/).textContent).toContain('publish')
  fireEvent.click(box('publish'))
  await fill('运行日期', '2026-02-09')
  expect(screen.queryByLabelText('选择登记任务')).toBeNull()
  await fill('登记范围', 'range')
  expect(screen.queryByLabelText('选择任务 seeder')).toBeNull()
  expect(box('prices').checked).toBe(true)
  expect(box('publish').checked).toBe(false)
  await click('反选')
  await fill('登记范围', 'day')
  expect(box('prices').checked).toBe(false)
  expect(box('publish').checked).toBe(true)
  expect(box('seeder').checked).toBe(true)
  expect(graphs(net)).toHaveLength(1)
})

it('keeps an available subset selectable while a dependency lookup is unavailable', async () => {
  const net = openDesk()
  net.data['seeders/graph'] = new Error('slow server')
  await click('指定日期重跑')
  await screen.findByText(/仍可在列表中选择/)
  await click('清空')
  fireEvent.click(box('prices'))
  expect((screen.getByRole('button', { name: '预览补登记' }) as HTMLButtonElement).disabled).toBe(false)
  net.data['seeders/graph'] = chart
  await click('重试加载')
  expect((await node(prices)).getAttribute('aria-pressed')).toBe('true')
  expect((await node(publish)).getAttribute('aria-pressed')).toBe('false')
})

it('keeps a selection and the graph across routine session renewals', async () => {
  const net = openDesk()
  net.data['seeders/graph'] = { ...chart, items: chart.items.map((row) => ({ ...row, version: 0 })) }
  await click('指定日期重跑')
  const publication = await node(publish)
  const controls = [
    screen.getByRole('button', { name: '全选' }),
    screen.getByRole('button', { name: '反选' }),
    screen.getByRole('button', { name: '清空' }),
    screen.getByRole('button', { name: '预览补登记' }),
    screen.getByLabelText('登记范围'),
    box('publish'),
  ]
  fireEvent.click(publication, { detail: 1 })
  expect(box('publish').checked).toBe(false)
  await act(async () => {
    window.dispatchEvent(new Event('verify-session'))
  })
  expect(screen.queryByLabelText('选择登记任务')).toBeTruthy()
  await waitFor(() => expect(box('publish').checked).toBe(false))
  expect(controls.some((control) => control.hasAttribute('disabled'))).toBe(false)
  expect(graphs(net)).toHaveLength(1)
})

it('does not mix a different runtime graph with the original registration', async () => {
  const net = openDesk()
  net.data['seeders/graph'] = { ...chart, source: 'other' }
  await click('指定日期重跑')
  await screen.findByText(/已清除原运行库的选择和确认/)
  expect(screen.queryByLabelText('选择任务 prices')).toBeNull()
  expect(screen.queryByLabelText('选择登记任务')).toBeNull()
  expect(screen.queryByText('预览补登记')).toBeNull()
  expect(net.handle.mock.calls.some(([url]) => url === '/v1/seeders/history')).toBe(false)
})

it('does not restore unchecked tasks or opt into new ones when a publication changes', async () => {
  const net = makeNetwork()
  const client = new QueryClient()
  const form = (version: string) => (
    <SessionContext.Provider value={profile}>
      <QueryClientProvider client={client}>
        <SeedForm
          templates={[
            { template: 'pricing', version, head: version, published: 2, official: 2, can_run: true, can_read: true },
          ]}
          prefill={{ template: 'pricing', parameters: {} }}
          busy={false}
          submit={vi.fn()}
          close={vi.fn()}
        />
      </QueryClientProvider>
    </SessionContext.Provider>
  )
  const fields = { enabled: true, task_names: ['prices', 'publish', 'seeder'], parameters: {} }
  net.data['seeders/fields'] = fields
  const page = render(form('v1'))
  await screen.findByText('已选 3 / 3')
  await click('清空')
  fireEvent.click(box('publish'))
  net.data['seeders/fields'] = { ...fields, task_names: [...fields.task_names, 'audit'] }
  page.rerender(form('v2'))
  await screen.findByLabelText('选择任务 audit')
  expect(box('publish').checked).toBe(true)
  expect(box('prices').checked).toBe(false)
  expect(box('audit').checked).toBe(false)
  expect(box('seeder').checked).toBe(false)
  expect(screen.getByRole('alert').textContent).toContain('激活版本已变化')
})
