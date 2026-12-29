import React from 'react'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, vi } from 'vitest'
import { makeNetwork, profile, logTime } from './monitor_fixture'
import { SessionGate } from '../src/session_gate'

const template = { template: 'pricing', head: 'v2', version: 'v1', published: 1, official: 2, sequence: 1 }
export const friday = {
  origin: 'friday',
  runtime_source: 'run-a',
  parameter_literals: {},
  omitted: [],
  calendar_sources: [],
  parameters: { portfolio: 'UK', size: 2 },
  version: 'v1',
  group: 'pricing("UK")',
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
export const market = {
  group: friday.group,
  series: 'uk',
  template: 'pricing',
  status: 'active',
  parameters: { portfolio: 'UK', size: 2 },
  link: friday,
  history: [
    friday,
    {
      ...friday,
      origin: 'thursday',
      created: '2026-02-05T08:00:00Z',
      day: '2026-02-05',
      actor: null,
      include: false,
      instance: null,
      reason: 'existing_seeder',
    },
  ],
}
export function openDesk(rights = profile.rights, groups = [market], link = '') {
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
    task_names: ['prices', 'publish', 'seeder'],
    identity_parameters: ['portfolio'],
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
export const click = async (name: string | RegExp) => fireEvent.click(await screen.findByRole('button', { name }))
export const fill = async (name: string | RegExp, value: string) =>
  fireEvent.change(await screen.findByLabelText(name), { target: { value } })
