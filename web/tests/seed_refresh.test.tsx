import React from 'react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { expect, it } from 'vitest'
import { SessionContext } from '../src/desk_client'
import { SeedWorkspace } from '../src/seeders/seed_workspace'
import { makeNetwork, profile } from './monitor_fixture'
import { click, fill, market } from './seeding_fixture'

const selected = (name: string) => (screen.getByLabelText('选择任务 ' + name) as HTMLInputElement).checked
const button = (name: string) => screen.getByRole('button', { name }) as HTMLButtonElement

async function openReplay() {
  const client = new QueryClient()
  const net = makeNetwork()
  const published = (version: number) => ({
    source: 'run-a',
    groups: [market],
    templates: [{ template: 'pricing', version: 'v' + version, published: version, can_run: true }],
  })
  const fields = { enabled: true, task_names: ['prices', 'publish', 'seeder'] }
  net.data.seeders = published(1)
  net.data['seeders/fields'] = fields
  net.data['seeders/graph'] = { source: 'run-a', items: [], restricted: false, incomplete: [] }
  net.data['seeders/history'] = { confirmation: 'same-day', items: [] }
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
