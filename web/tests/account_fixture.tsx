import React from 'react'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, vi } from 'vitest'
import type { Grants } from '../src/accounts/access_model'
import { SessionGate } from '../src/session_gate'
import { makeNetwork, profile } from './monitor_fixture'

const original = HTMLDialogElement.prototype.showModal
beforeEach(() => {
  HTMLDialogElement.prototype.showModal = function () {
    this.setAttribute('open', '')
  }
})
afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  HTMLDialogElement.prototype.showModal = original
})

export const root = 'Task Group Root'
export const london = root + ' / 基金 / UK'
export const click = async (name: string | RegExp) => fireEvent.click(await screen.findByRole('button', { name }))
export const change = (name: string, value: string) =>
  fireEvent.change(screen.getByLabelText(name), { target: { value } })
export const toggle = (name: string) => fireEvent.click(screen.getByLabelText(name))
export const field = (name: string) => screen.getByLabelText(name) as HTMLInputElement
export const post = (message: string, status: number) => Response.json({ code: message }, { status })

export function listing() {
  const user = { rights: [], folders: {}, enabled: true, has_password: true, has_token: false, revision: 'a' }
  return {
    accounts: [
      {
        ...user,
        principal: 'Lin',
        has_token: true,
        folders: {
          funds: ['task_execute'],
          lon: ['task_view', 'task_group_config_approval'],
          retired: ['one_off_task_execute'],
        },
      },
      { ...user, principal: 'bob', enabled: false, rights: ['task_view'] },
      { ...user, principal: 'Ann', has_password: false, rights: ['audit'] },
    ],
    folders: [
      { folder_id: 'lon', parent_id: 'funds', name: 'UK' },
      { folder_id: 'funds', parent_id: '', name: '基金' },
      { folder_id: 'us', parent_id: 'funds', name: 'US' },
    ],
  }
}

export function review() {
  const parent = { folder_id: 'funds', right: 'task_execute' }
  const own = { folder_id: 'lon', right: 'task_view' }
  const approval = { folder_id: 'lon', right: 'task_group_config_approval' }
  const after = {
    task_group_config_approval: [approval],
    task_group_config_view: [approval],
    task_group_config_edit: [],
    read_temporary: [],
    task_view: [parent],
    read_formal: [parent],
    task_execute: [parent],
    one_off_task_execute: [],
    audit: [],
  }
  return {
    complete: true,
    total: 4,
    principal: 'Lin',
    enabled: true,
    folder_id: 'lon',
    revision: 'a',
    confirmation: 'reviewed',
    before: { ...after, task_view: [own, parent] },
    after,
    changes: [] as { folder_id: string; gained: string[]; lost: string[] }[],
  }
}

export async function openDesk(admin = true) {
  const net = makeNetwork()
  net.data.session = admin ? { ...profile, principal: 'admin', rights: [] } : { ...profile, rights: ['audit'] }
  net.data.accounts = listing()
  net.data['accounts/preview'] = review()
  const writes: { action: string; user: Grants }[] = []
  const previews: { user: Grants; folder_id: string; revision: string }[] = []
  const request = net.handle.getMockImplementation()!
  net.handle.mockImplementation(async (path, options) => {
    if (options.method === 'POST' && path === '/v1/accounts/preview') previews.push(JSON.parse(String(options.body)))
    if (options.method === 'POST' && path === '/v1/accounts') {
      writes.push(JSON.parse(String(options.body)))
      return request('/v1/account-write', options)
    }
    return request(path, options)
  })
  net.data['account-write'] = { applied: true }
  history.replaceState({}, '', '/#page=accounts')
  render(<SessionGate />)
  await screen.findByText('Lin')
  return { ...net, writes, previews }
}

export async function editUK() {
  const net = await openDesk()
  change('账号', 'Lin')
  await click('查看有效权限 · ' + london)
  toggle(london + ' 查看任务')
  return net
}
