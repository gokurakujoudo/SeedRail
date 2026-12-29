import React from 'react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { expect, it } from 'vitest'
import { SessionContext } from '../src/desk_client'
import { SeedWorkspace } from '../src/seeders/seed_workspace'
import { makeNetwork, profile } from './monitor_fixture'
import { historyPlan } from './history_fixture'
import { click, fill, market, friday } from './seeding_fixture'

const selected = (name: string) => (screen.getByLabelText('选择任务 ' + name) as HTMLInputElement).checked
const button = (name: string) => screen.getByRole('button', { name }) as HTMLButtonElement

async function openReplay() {
  const client = new QueryClient()
  const net = makeNetwork()
  const published = (version: number) => ({
    source: 'run-a',
    groups: [market],
    templates: [{ template: 'pricing', version: 'v' + version, published: version, sequence: version, can_run: true }],
  })
  const fields = { enabled: true, task_names: ['prices', 'publish', 'seeder'] }
  net.data.seeders = published(1)
  net.data['seeders/fields'] = fields
  net.data['seeders/graph'] = { source: 'run-a', items: [], restricted: false, incomplete: [] }
  net.data['seeders/history'] = historyPlan('same-day', [])
  const poll = async (reply: unknown) => {
    net.data.seeders = reply
    await act(async () => {
      await client.invalidateQueries({ queryKey: ['seeders'] })
    })
  }
  history.replaceState({}, '', '/#page=seeders')
  render(
    <SessionContext.Provider value={profile}>
      <QueryClientProvider client={client}>
        <SeedWorkspace />
      </QueryClientProvider>
    </SessionContext.Provider>,
  )
  await click('指定日期重跑')
  await screen.findByText('已选 3 / 3')
  return { poll, published, fields, net }
}

it.each([1, 3])('does not revive removed jobs after switching v1 → v2 → v%i', async (version) => {
  const { net, poll, fields, published } = await openReplay()
  await fill('登记范围', 'range')
  net.data['seeders/fields'] = { ...fields, task_names: ['prices', 'seeder'] }
  await poll(published(2))
  await screen.findByText('已选 1 / 1')
  expect(screen.getByRole('alert').textContent).toContain('已移除 publish')
  net.data['seeders/fields'] = fields
  await poll(published(version))
  await screen.findByText('已选 1 / 2')
  expect(selected('publish')).toBe(false)
  expect(screen.getByRole('alert').textContent).toContain('激活版本已变化')
  await fill('登记范围', 'day')
  expect(selected('seeder')).toBe(true)
  expect(selected('prices')).toBe(true)
  expect(selected('publish')).toBe(false)
})

it('keeps exclusions through a lost poll and disables confirmation while the service is down', async () => {
  const { poll, published } = await openReplay()
  fireEvent.click(screen.getByLabelText('选择任务 publish'))
  await fill('运行日期', '2026-02-03')
  await poll(new Response('{"source":', { status: 200 }))
  await screen.findByText(/连接中断/)
  expect(button('预览补登记').disabled).toBe(true)
  await poll(published(1))
  await waitFor(() => expect(button('预览补登记').disabled).toBe(false))
  expect(selected('publish')).toBe(false)
  await poll(new Error('Dropped connection'))
  await screen.findByText(/连接中断/)
  expect(button('预览补登记').disabled).toBe(true)
  await poll(published(1))
  await waitFor(() => expect(button('预览补登记').disabled).toBe(false))
  expect(selected('publish')).toBe(false)
  expect((screen.getByLabelText('运行日期') as HTMLInputElement).value).toBe('2026-02-03')
  await click('预览补登记')
  await click(/核对影响/)
  await poll(Response.json({ code: 'scheduler_unavailable' }, { status: 503 }))
  await waitFor(() => expect(button('确认整批登记').disabled).toBe(true))
  await poll(published(1))
  await waitFor(() => expect(button('确认整批登记').disabled).toBe(false))
})

it('drops an open preview when the active version changes and keeps only surviving choices', async () => {
  const { poll, published } = await openReplay()
  fireEvent.click(screen.getByLabelText('选择任务 publish'))
  await click('预览补登记')
  await click(/核对影响/)
  await poll(published(2))
  await screen.findByText('已选 2 / 3')
  expect(screen.queryByText('确认整批登记')).toBeNull()
  expect(selected('publish')).toBe(false)
})

it('discards the replay after access is revoked, even if the next poll also fails', async () => {
  const { poll, published } = await openReplay()
  await poll(Response.json({ code: 'grants_changed' }, { status: 403 }))
  await screen.findByText(/权限已变更/)
  expect(screen.queryByText('预览补登记')).toBeNull()
  expect(screen.queryByText(/沿用/)).toBeNull()
  await poll(new Error('Dropped connection'))
  await screen.findByText(/连接中断/)
  expect(screen.queryByText(/沿用/)).toBeNull()
  await poll(published(1))
  await screen.findByRole('button', { name: '指定日期重跑' })
  expect(screen.queryByText('预览补登记')).toBeNull()
})

it('closes a replay when the operator retains access to another folder only', async () => {
  const { poll, published } = await openReplay()
  const another = { template: 'risk', version: 'r1', published: 1, can_run: true }
  await poll({ source: 'run-a', templates: [another], groups: [] })
  await screen.findByRole('button', { name: '手工 Seed' })
  expect(screen.queryByText(/pricing/)).toBeNull()
  await poll(published(1))
  await screen.findByRole('button', { name: '指定日期重跑' })
  expect(screen.queryByText('预览补登记')).toBeNull()
})
const entries = (net: ReturnType<typeof makeNetwork>) =>
  net.handle.mock.calls
    .filter(([url]) => url === '/v1/seeders/history')
    .map(([, opts]) => ({
      body: JSON.parse(String(opts.body)),
      reference: new Headers(opts.headers).get('X-SeedRail-History-Reference'),
    }))

it('drops reactivated choices, compares once and sends the new confirmation without the reference', async () => {
  const { net, published, poll } = await openReplay()
  fireEvent.click(screen.getByLabelText('选择任务 publish'))
  await click('预览补登记')
  await click(/核对影响/)
  const sameVersion = published(1)
  sameVersion.templates[0].sequence = 2
  await poll(sameVersion)
  await screen.findByText('已选 2 / 3')
  expect(screen.queryByText('确认整批登记')).toBeNull()
  expect(selected('publish')).toBe(false)
  expect(screen.getByRole('alert').textContent).toMatch(/激活序号/)
  net.data['seeders/history'] = historyPlan('second', [], {
    context: { official: 1, sequence: 2, origin_day: friday.day, origin_official: 1 },
  })
  await click('预览补登记')
  await click(/核对影响/)
  net.data['seeders/history'] = { status: 'unchanged', series: 'uk', batch: 'confirmed' }
  await click('确认整批登记')
  await screen.findByRole('button', { name: '核对登记请求' })
  const [first, second, commit] = entries(net)
  expect(first.reference).toBeNull()
  expect(second.body.request_id).not.toBe(first.body.request_id)
  expect(second.reference).toBe('ref-same-day')
  expect(commit.reference).toBeNull()
  expect(commit.body).toEqual({ ...second.body, selected: [], confirmation: 'second' })
  expect(JSON.stringify(commit)).not.toContain('ref-second')
  expect(location.href + JSON.stringify(localStorage) + JSON.stringify(sessionStorage)).not.toContain('ref-same-day')
})

it('discards the summary when the operator changes the range, even after restoring the same day', async () => {
  const { net } = await openReplay()
  await click('预览补登记')
  await click('调整范围')
  await fill('运行日期', '2026-02-05')
  await fill('运行日期', friday.day)
  await click('预览补登记')
  await click('调整范围')
  await click('预览补登记')
  await screen.findByRole('heading', { name: '核对补登记' })
  expect(entries(net).map((entry) => entry.reference)).toEqual([null, null, 'ref-same-day'])
})

it('ignores an old response after the library switches away and back to the same version', async () => {
  const { net, published, poll } = await openReplay()
  let finish!: (result: Response) => void
  const route = net.handle.getMockImplementation()!
  net.handle.mockImplementation((url, options) => {
    if (url !== '/v1/seeders/history') return route(url, options)
    net.handle.mockImplementation(route)
    return new Promise<Response>((resolve) => {
      finish = resolve
    })
  })
  await click('预览补登记')
  expect(button('正在核对…').disabled).toBe(true)
  await poll(published(2))
  await screen.findByText(/激活版本已变化/)
  await poll(published(1))
  await screen.findByText(/本次求值用激活主线 v1/)
  await waitFor(() => expect(button('预览补登记').disabled).toBe(false))
  await act(async () => {
    finish(Response.json(historyPlan('stale', [])))
  })
  expect(screen.queryByRole('heading', { name: '核对补登记' })).toBeNull()
  await click('预览补登记')
  await screen.findByRole('heading', { name: '核对补登记' })
  expect(entries(net).map((entry) => entry.reference)).toEqual([null, null])
})

it('drops private history if the selected registration disappears or moves to another library', async () => {
  const { published, poll } = await openReplay()
  await click('预览补登记')
  await click(/核对影响/)
  const retired = { ...friday, runtime_source: 'previous' }
  await poll({ ...published(1), groups: [{ ...market, link: null, history: [retired] }] })
  await screen.findByText(/运行库.*不能沿用/)
  expect(screen.queryByText('确认整批登记')).toBeNull()
  expect(screen.queryByText('指定日期重跑')).toBeNull()
  await poll(published(1))
  await screen.findByRole('button', { name: '指定日期重跑' })
  expect(screen.queryByText('预览补登记')).toBeNull()
})

it('does not render a preview from another runtime even while the current list still matches', async () => {
  const { net } = await openReplay()
  net.data['seeders/history'] = historyPlan('other', [], { source: 'other' })
  await click('预览补登记')
  await screen.findByText(/运行库已更换/)
  expect(screen.queryByText('核对补登记')).toBeNull()
  expect(screen.queryByText('预览补登记')).toBeNull()
  expect(entries(net)).toHaveLength(1)
})

it.each(['history_changed', 'main_changed', 'version_pending', 'invalid_selection'])(
  'discards a rejected confirmation on %s',
  async (code) => {
    const { net } = await openReplay()
    await click('预览补登记')
    await click(/核对影响/)
    net.data['seeders/history'] = Response.json({ code }, { status: 409 })
    await click('确认整批登记')
    await screen.findByText(/重新预览/)
    expect(screen.queryByText('确认整批登记')).toBeNull()
    expect(screen.queryByText('核对登记请求')).toBeNull()
    net.data['seeders/history'] = historyPlan('new', [])
    await click('预览补登记')
    await screen.findByRole('heading', { name: '核对补登记' })
    const [first, commit, later] = entries(net)
    expect(commit.body.request_id).toBe(first.body.request_id)
    expect(later.body.request_id).not.toBe(first.body.request_id)
    expect(later.reference).toBe('ref-same-day')
  },
)

it('returns to source selection without applying new defaults after an identity mismatch', async () => {
  const { net } = await openReplay()
  net.data['seeders/history'] = Response.json({ code: 'series_changed' }, { status: 409 })
  await click('预览补登记')
  await screen.findByText(/重新选择来源/)
  expect(screen.queryByText('预览补登记')).toBeNull()
  expect(screen.queryByText('添加参数')).toBeNull()
  expect(entries(net)).toHaveLength(1)
})

it('wipes the old command on a directory conflict even when the server keeps the same account', async () => {
  const { net, poll, published } = await openReplay()
  await click('预览补登记')
  await click(/核对影响/)
  net.data['seeders/history'] = Response.json({ code: 'folder_conflict' }, { status: 409 })
  await click('确认整批登记')
  await screen.findByText(/当前权限无法核对/)
  await poll(new Error('offline'))
  expect(screen.queryByText(/pricing|核对补登记|指定日期重跑/)).toBeNull()
  await poll(published(1))
  await click('重新读取列表')
  await screen.findByRole('button', { name: '指定日期重跑' })
  expect(screen.queryByText(/确认整批登记/)).toBeNull()
  expect(entries(net)).toHaveLength(2)
})

it('rejects a differently dated origin even if the response has the same version and runtime', async () => {
  const { net } = await openReplay()
  net.data['seeders/history'] = historyPlan('other-date', [], {
    context: { official: 1, sequence: 1, origin_day: '2026-02-03', origin_official: 1 },
  })
  await click('预览补登记')
  await screen.findByText(/重新选择来源/)
  expect(screen.queryByText('核对补登记')).toBeNull()
})

it('requires another check when an authorized market calendar is reactivated', async () => {
  const { net, published, poll } = await openReplay()
  const quote = { template: 'fx', version: 'x', sequence: 7, can_read: true, published: 3, can_run: false }
  const data = published(1)
  await poll({ ...data, templates: [...data.templates, quote] })
  const calendar = { template: 'fx', group: 'fx()', version: 'x', sequence: 7, official: 3, targets: [] }
  net.data['seeders/history'] = historyPlan('markets', [], {
    days: [{ day: friday.day, calendar_sources: [calendar] }],
  })
  await click('预览补登记')
  await click(/核对影响/)
  await poll({ ...data, templates: [...data.templates, { ...quote, sequence: 8 }] })
  await screen.findByText(/上游日历.*重新预览/)
  expect(screen.queryByText('确认整批登记')).toBeNull()
  expect(entries(net)).toHaveLength(1)
})
