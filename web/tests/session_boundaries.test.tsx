import React from 'react'
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { SessionGate } from '../src/session_gate'
import { readRoute } from '../src/desk_client'
import { initialRun, makeNetwork, observed, profile, taskKey, taskRow } from './monitor_fixture'

let net: ReturnType<typeof makeNetwork>
const line = { ...observed, execution_id: 41, stream: 'stdout', ended: true, complete: true }
const verify = () => fireEvent(window, new Event('verify-session'))
const click = (name: string) => fireEvent.click(screen.getByRole('button', { name }))
const log = 'executions/41/logs'
const calls = (path: string) => net.handle.mock.calls.filter(([url]) => url.split('?')[0] === '/v1/' + path)

function openDesk() {
  const route = {
    page: 'tasks',
    id: taskKey.task_instance_id,
    date: taskKey.as_of_date,
    source: observed.source,
    run: '41',
  }
  history.replaceState({}, '', '/#' + new URLSearchParams(route))
  render(<SessionGate />)
}

beforeEach(() => {
  net = makeNetwork()
  vi.stubGlobal('BroadcastChannel', undefined)
  HTMLDialogElement.prototype.showModal = function () {
    this.open = true
  }
  HTMLDialogElement.prototype.close = function () {
    this.open = false
  }
  net.data['instances/detail'] = { ...taskRow, latest_id: 41, active_id: 41 }
  net.data.executions = {
    ...observed,
    items: [
      {
        ...initialRun,
        execution_id: 41,
        key: taskKey,
        state: 'Ready',
        started_at: null,
        finished_at: null,
        exit_code: null,
        stop_pending: false,
      },
    ],
  }
  net.data[log] = { ...line, data: btoa('private-41'), next_offset: 10 }
})

afterEach(() => {
  cleanup()
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

it('holds the last verified log through a transport outage and drops an old confirmation on recovery', async () => {
  openDesk()
  await screen.findByText('private-41')
  click('取消执行')
  net.data.session = new Error('network')
  verify()
  await screen.findByText(/暂停写入/)
  expect(screen.getByText('private-41')).toBeTruthy()
  expect(screen.getByRole('button', { name: '取消执行' }).matches(':disabled')).toBe(true)
  expect(screen.queryByText('确认取消执行')).toBeNull()
  expect(screen.queryByText('登录 SeedRail')).toBeNull()
  expect(calls('operations')).toHaveLength(0)
  net.data.session = profile
  net.data[log] = { ...line, data: btoa('fresh-41'), next_offset: 8 }
  click('重新核对并刷新')
  await screen.findByText('fresh-41')
  expect(screen.queryByText('private-41')).toBeNull()
  expect(screen.getByRole('button', { name: '取消执行' }).matches(':disabled')).toBe(false)
  expect(calls('operations')).toHaveLength(0)
})

it('stops after a denied log read, keeps other pages usable, and requires a new read after reauthorization', async () => {
  openDesk()
  await screen.findByText('private-41')
  net.data[log] = Response.json({ code: 'permission_denied' }, { status: 403 })
  click('从头重读')
  await screen.findByRole('button', { name: '重新核对权限' })
  await screen.findByRole('button', { name: '任务详情 valuation.A 2026-02-09' })
  expect(screen.queryByText('private-41')).toBeNull()
  expect(readRoute().run).toBeUndefined()
  const before = calls(log).length
  expect(before).toBe(2)
  vi.useFakeTimers()
  await act(() => vi.advanceTimersByTimeAsync(12500))
  vi.useRealTimers()
  expect(calls(log)).toHaveLength(before)
  expect(screen.getByRole('link', { name: 'Worker' })).toBeTruthy()
  net.data[log] = { ...line, data: btoa('after-grant'), next_offset: 11 }
  click('重新核对权限')
  await screen.findByText('after-grant')
  expect(calls(log)).toHaveLength(before + 1)
})

it('ignores a delayed successful body even when the transport does not honor abort', async () => {
  openDesk()
  await screen.findByText('private-41')
  let finish!: (value: Response) => void
  const hold = new Promise<Response>((resolve) => {
    finish = resolve
  })
  net.handle.mockImplementationOnce(() => hold)
  click('从头重读')
  await waitFor(() => expect(calls(log)).toHaveLength(2))
  const signal = calls(log)[1][1].signal!
  net.data['instances/detail'] = Response.json({ code: 'grants_changed' }, { status: 403 })
  click('刷新视图')
  await screen.findByRole('button', { name: '重新核对权限' })
  expect(signal.aborted).toBe(true)
  net.data.session = { ...profile, rights: ['task_view'] }
  net.data['instances/detail'] = { ...taskRow, limited: true, actions: [] }
  net.data.executions = { ...observed, items: [] }
  verify()
  await screen.findByText('依赖 Grid')
  await act(async () => finish(Response.json({ ...line, data: btoa('late-41'), next_offset: 7 })))
  expect(screen.queryByText('late-41')).toBeNull()
  expect(screen.queryByText('private-41')).toBeNull()
  expect(screen.queryByText('取消执行')).toBeNull()
  expect(calls(log)).toHaveLength(2)
})

it('locks immediately on a rejected business session even when the check endpoint would succeed', async () => {
  openDesk()
  await screen.findByText('private-41')
  net.data[log] = Response.json({ code: 'login_required' }, { status: 401 })
  click('从头重读')
  await screen.findByText('登录 SeedRail')
  expect(location.hash).toBe('')
  expect(sessionStorage.getItem('seedrail.document')).toBe('locked')
  expect(screen.queryByText('private-41')).toBeNull()
})

it('retains access after a protected action is refused', async () => {
  openDesk()
  await screen.findByText('private-41')
  net.data.control = Response.json({ code: 'permission_denied' }, { status: 403 })
  click('取消执行')
  click('确认取消执行')
  await screen.findByText(/没有执行此操作/)
  expect(screen.getByText('private-41')).toBeTruthy()
  expect(screen.queryByText('重新核对权限')).toBeNull()
  expect(calls('operations')).toHaveLength(1)
})

it('does not continue a UTF-8 stream across a noncontiguous offset', async () => {
  net.data[log] = { ...line, data: btoa('gap'), next_offset: 4, ended: false }
  openDesk()
  await screen.findByText(/日志字节位置不连续/)
  expect(screen.queryByText('gap')).toBeNull()
  expect(calls(log)).toHaveLength(1)
})

it('pins every chunk to the original source and byte position until a different runtime refuses it', async () => {
  net.data[log] = (url: URL) =>
    url.searchParams.get('offset') === '0'
      ? { ...line, data: btoa('\xe6\xa0'), next_offset: 2, ended: false }
      : Response.json({ code: 'runtime_changed' }, { status: 409 })
  openDesk()
  await screen.findByRole('button', { name: '重新读取列表' })
  const requests = calls(log).map(([path]) => new URL(path, 'http://desk').searchParams)
  expect(requests.map((params) => [params.get('source'), params.get('offset')])).toEqual([
    [observed.source, '0'],
    [observed.source, '2'],
  ])
  expect(readRoute()).toEqual({ page: 'tasks' })
  expect(document.querySelector('.logs')).toBeNull()
  click('重新读取列表')
  await screen.findByText('选择任务查看等待原因和执行记录')
  expect(calls(log)).toHaveLength(2)
})
