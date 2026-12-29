import React from 'react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen } from '@testing-library/react'
import { vi } from 'vitest'
import { SessionContext, type ExecutionFact, type TaskRecord } from '../src/desk_client'
import { CascadeLauncher } from '../src/recovery/cascade_workspace'
import { initialRun, makeNetwork, observed, profile, taskKey, taskRow } from './monitor_fixture'

export const day = '2026-12-11'
export const key = { ...taskKey, as_of_date: day }
const deadline = '2026-12-11T10:00:00Z'
const run = {
  ...initialRun,
  key,
  state: 'Failure',
  version: 3,
  execution_id: 43,
  execution_number: 3,
  stop_pending: false,
}
export const detail = {
  ...taskRow,
  key,
  version: 3,
  state: 'Failure',
  priority: 3000,
  deadline,
  registered_deadline: deadline,
  latest_id: 43,
  active_id: null,
  normal_retries: 2,
  can_recover: true,
  retry_at: '',
  remaining_retries: null,
}
export const root = {
  id: 43,
  key,
  version: 3,
  execution_number: 3,
  state: 'Failure',
  action: 'new',
  priority: 3000,
  required: true,
  parents: [],
  actual: [],
  deadline,
}
export const successor = {
  ...root,
  id: 71,
  key: { task_instance_id: 'publish', as_of_date: '2026-12-14' },
  parents: [43],
  actual: [43],
  current_actual: [],
  state: 'Success',
}
export const plan = {
  source: observed.source,
  token: 'friday',
  roots: [43],
  items: [root, successor],
  missing: ['Restricted successor'],
}
export const single = '按条件重跑本项'
export const waiting = '核对本项等待'
export const keep = '关闭，继续按原计划等待'
export const commit = '确认级联重跑'
export const review = '核对 1 项'
export const click = async (name: string | RegExp) => fireEvent.click(await screen.findByRole('button', { name }))
export const check = () => screen.getByLabelText(/^延期 valuation/) as HTMLInputElement
export const fill = (label: string | RegExp, value: string) =>
  fireEvent.change(screen.getByLabelText(label), { target: { value } })

export function openRecovery(state = 'Failure', override = {}) {
  const network = makeNetwork()
  HTMLDialogElement.prototype.showModal = function () {
    this.open = true
  }
  HTMLDialogElement.prototype.close = function () {
    this.open = false
  }
  const client = new QueryClient()
  const finished = state === 'Failure'
  const active = !finished && state !== 'Running'
  const id = active ? 42 : 43
  const number = active ? 2 : 3
  const meta = {
    ...detail,
    state,
    latest_id: id,
    active_id: finished ? null : id,
    retry_at: state === 'WaitTime' ? day + 'T09:05:00Z' : '',
    remaining_retries: active ? 1 : null,
    ...override,
  }
  const selected = {
    ...run,
    state,
    execution_id: id,
    execution_number: number,
    finished_at: finished ? day + 'T09:12:00Z' : null,
    started_at: active ? null : day + 'T09:11:00Z',
    exit_code: finished ? 2 : null,
    dispatch_seq: active ? 0 : 1,
    assignments: active ? [] : run.assignments,
  }
  const item = {
    ...root,
    dispatch_seq: selected.dispatch_seq,
    id,
    execution_number: number,
    state,
    action: finished ? 'new' : active ? 'reuse' : 'interrupt',
  }
  const preview = { ...plan, roots: [id], items: [item, { ...successor, parents: [id], actual: [id] }] }
  network.data['cascades/preview'] = preview
  network.data['cascades/run'] = { status: 'applied', recovery: 'live' }
  function view(props = {}) {
    return (
      <QueryClientProvider client={client}>
        <SessionContext.Provider value={profile}>
          <CascadeLauncher
            task={key}
            source={observed.source}
            disabled={false}
            detail={meta as unknown as TaskRecord}
            run={selected as unknown as ExecutionFact}
            {...props}
          />
        </SessionContext.Provider>
      </QueryClientProvider>
    )
  }
  const { rerender } = render(view())
  const read = (suffix: string) =>
    network.handle.mock.calls
      .filter(([path]) => path === '/v1/cascades/' + suffix)
      .map(([, options]) => JSON.parse(String(options.body)))
  return {
    ...network,
    selected,
    item,
    preview,
    update: (props: object) => rerender(view(props)),
    previews: () => read('preview'),
    runs: () => read('run'),
  }
}
