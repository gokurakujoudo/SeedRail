import React from 'react'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { initialRun, makeNetwork, observed, taskKey } from './monitor_fixture'
import { SessionGate } from '../src/session_gate'
import { RepairLinks } from '../src/repair_links'

let net: ReturnType<typeof makeNetwork>
const source = {
  ...observed,
  ...initialRun,
  key: taskKey,
  repair: { source: observed.source, execution_id: 1, latest_id: 2, state: 'WaitTime', correction_count: 0 },
  repair_timeout: 45,
  definition: {
    task_id: 'close',
    template: 'closing',
    group: 'prices.A',
    version: 'v2',
    scope: ['', 'uk'],
    parameters: {},
    argv: ['collect.exe', '--source', 'uk'],
    tags: ['london'],
    expected_exit_codes: [0, 3],
    retries: 3,
    priority: 9500,
    not_before: '2026-02-09T08:00:00Z',
  },
}
const click = async (name: string | RegExp) => fireEvent.click(await screen.findByRole('button', { name }))
function showPage(hash = 'page=tasks&id=valuation.A&date=2026-02-09&source=run-a&run=1') {
  history.replaceState({}, '', '/#' + hash)
  render(<SessionGate />)
}
beforeEach(() => {
  net = makeNetwork()
  net.data.executions = { ...observed, items: [source] }
  net.data['one-off-folders'] = { '': 'Root', uk: 'London' }
  net.data['executions/1'] = source
})
afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})
it('waits for the second tab’s authorized folders before allowing a new preview', async () => {
  const fetchData = net.handle.getMockImplementation()!
  let release!: () => void
  const waiting = new Promise<void>((resolve) => {
    release = resolve
  })
  net.handle.mockImplementation(async (url, options) => {
    if (url.endsWith('/one-off-folders')) await waiting
    return fetchData(url, options)
  })
  showPage('page=new')
  const preview = await screen.findByRole('button', { name: '预览命令' })
  expect(preview.hasAttribute('disabled')).toBe(true)
  expect(screen.queryByRole('option', { name: 'London' })).toBeNull()
  release()
  await screen.findByRole('option', { name: 'London' })
  expect(preview.hasAttribute('disabled')).toBe(false)
})

it('cannot send a preview when the account has no authorized folder', async () => {
  net.data['one-off-folders'] = {}
  showPage('page=new')
  await screen.findByText('没有可用的运行目录')
  expect(screen.getByRole('button', { name: '预览命令' }).hasAttribute('disabled')).toBe(true)
  expect(net.handle.mock.calls.some(([path]) => path.endsWith('/preview'))).toBe(false)
})

it('copies the pinned pricing version into its own folder without copying the original schedule', async () => {
  showPage()
  await click('以此创建临时任务')
  await screen.findByText(/工作目录和环境/)
  expect((screen.getByLabelText('运行目录') as HTMLSelectElement).disabled).toBe(true)
  expect((screen.getByLabelText('可执行文件') as HTMLInputElement).value).toBe('collect.exe')
  expect((screen.getByLabelText('业务日期') as HTMLInputElement).value).toBe(taskKey.as_of_date)
  expect(screen.getByText(/仍可能派发/)).toBeTruthy()
  fireEvent.change(screen.getByLabelText('参数 2'), { target: { value: 'backup' } })
  net.data['temporary-tasks/previews/tmp77'] = { status: 'preview', repair: source.repair }
  await click('预览命令')
  await screen.findByText('核对命令与参数')
  await screen.findByText(/仍可能派发/)
  const call = net.handle.mock.calls.find(([path]) => path.endsWith('/preview'))!
  expect(JSON.parse(call[1].body as string)).toEqual({
    repair: source.repair,
    folder_id: 'uk',
    as_of_date: taskKey.as_of_date,
    argv: ['collect.exe', '--source', 'backup'],
    initial_state: 'Initialized',
    expected_exit_codes: [0, 3],
    tags: ['london'],
    timeout: 'PT45S',
  })
  expect(location.hash).not.toContain('backup')
})

it('blocks duplicate work while the original Worker is stopping and rejects a copied Seeder', async () => {
  net.data.executions = { ...observed, items: [{ ...source, repair_blocked: true }] }
  showPage()
  expect(((await screen.findByRole('button', { name: '以此创建临时任务' })) as HTMLButtonElement).disabled).toBe(true)
  cleanup()
  net.data['executions/1'] = { ...source, definition: { task_id: 'seeder', argv: null } }
  showPage('page=new&repair=1&source=run-a')
  await screen.findByRole('alert')
  expect(screen.queryByLabelText('可执行文件')).toBeNull()
})

it('returns to the original failed attempt for a separate manual decision', async () => {
  net.data.executions = {
    ...observed,
    items: [
      {
        ...initialRun,
        state: 'Success',
        version_origin: 'temporary',
        repair_links: [{ key: taskKey, execution_id: 70, version: 3, state: 'Failure', execution_number: 2 }],
      },
    ],
  }
  showPage()
  await click(/返回原任务/)
  expect(location.hash).toContain('run=70')
  expect(net.handle.mock.calls.some(([p]) => p.endsWith('/operations'))).toBe(false)
})

it.each([
  ['Paused', /已暂停，恢复后可再次派发/],
  ['Failure', /当前执行已结束/],
])('explains the original %s state and allows returning without a submission', async (state, warning) => {
  net.data['executions/1'] = { ...source, repair: { ...source.repair, state } }
  showPage('page=new&repair=1&source=run-a')
  await screen.findByText(warning as RegExp)
  await click(/返回原任务/)
  expect(new URLSearchParams(location.hash.slice(1)).get('run')).toBe('1')
  expect(net.handle.mock.calls.some(([path]) => path.endsWith('temporary-tasks/preview'))).toBe(false)
})

it.each([
  [{ ...source, repair_blocked: true }, /原任务仍在派发/],
  [{ ...source, repair: { ...source.repair, source: 'previous-run' } }, /原任务或执行权限已变化/],
  [Response.json({ code: 'repair_changed' }, { status: 409 }), /原任务或执行权限已变化/],
])('refuses a stale or stopped repair request before exposing a command', async (reply, expected) => {
  net.data['executions/1'] = reply
  showPage('page=new&repair=1&source=run-a')
  expect((await screen.findByRole('alert')).textContent).toMatch(expected as RegExp)
  expect(screen.queryByLabelText('可执行文件')).toBeNull()
})

it('does not silently substitute the root when London execution access has been revoked', async () => {
  net.data['one-off-folders'] = { '': 'Root' }
  showPage('page=new&repair=1&source=run-a')
  await screen.findByRole('option', { name: 'Root' })
  await click('预览命令')
  await screen.findByText(/原任务或执行权限已变化/)
  expect(net.handle.mock.calls.some(([path]) => path.endsWith('temporary-tasks/preview'))).toBe(false)
})

it('links the failed formal attempt to its repair without implying a successful fix', () => {
  const link = {
    execution_id: 80,
    execution_number: 3,
    state: 'Failure',
    version: 2,
    key: { task_instance_id: 'repair-london', as_of_date: taskKey.as_of_date },
  }
  const original = { ...initialRun, reason: 'check-failed', stop_pending: false, repair_links: [link] }
  const panel = render(<RepairLinks run={original} source="run-a" disabled />)
  const label = /关联临时任务.*repair-london.*#3.*Failure/
  expect(screen.getByRole<HTMLButtonElement>('button', { name: label }).disabled).toBe(true)
  panel.rerender(<RepairLinks run={original} source="run-a" disabled={false} />)
  fireEvent.click(screen.getByRole('button', { name: label }))
  const route = new URLSearchParams(location.hash.slice(1))
  expect(route.get('id')).toBe('repair-london')
  expect(route.get('run')).toBe('80')
  const failed = { ...original, version_origin: 'temporary' }
  panel.rerender(<RepairLinks run={failed} source="run-a" disabled={false} />)
  expect(screen.queryByText(/单独确认成功/)).toBeNull()
  panel.rerender(
    <RepairLinks run={{ ...failed, state: 'Success', repair_links: [] }} source="run-a" disabled={false} />,
  )
  expect(screen.queryByRole('button')).toBeNull()
  expect(screen.queryByText(/单独确认成功/)).toBeNull()
})
