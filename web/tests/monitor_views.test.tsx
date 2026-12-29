import React from 'react'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, afterEach, expect, it, vi } from 'vitest'
import { makeNetwork, profile, receipt, observed, initialRun, taskRow } from './monitor_fixture'
import { SessionGate } from '../src/session_gate'
import { changeView } from '../src/desk_client'

let net: ReturnType<typeof makeNetwork>
const channels = new Set<MockChannel>()
class MockChannel {
  onmessage?: (e: { data: string }) => void
  constructor() {
    channels.add(this)
  }
  postMessage(data: string) {
    channels.forEach((x) => {
      if (x !== this) x.onmessage?.({ data })
    })
  }
  close() {
    channels.delete(this)
  }
}
function showPage(hash = '') {
  history.replaceState({}, '', '/#' + hash)
  render(<SessionGate />)
}
const click = async (name: string | RegExp) => fireEvent.click(await screen.findByRole('button', { name }))
const fill = (label: string, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } })
function failRequest(code: string, status = 403) {
  return Response.json({ code, fields: [['task', 'reason']] }, { status })
}
beforeEach(() => {
  HTMLDialogElement.prototype.showModal = function () {
    this.open = true
  }
  HTMLDialogElement.prototype.close = function () {
    this.open = false
  }
  vi.stubGlobal('BroadcastChannel', MockChannel)
  net = makeNetwork()
})
afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  channels.clear()
})
it('requires the initial password change, then discards all cached holdings on logout', async () => {
  net.data.session = failRequest('login_required', 401)
  net.data['session/login'] = failRequest('invalid_login')
  showPage()
  await screen.findByText('登录 SeedRail')
  fill('用户名', 'Alice')
  fill('密码', 'holdings123456')
  await click('登录')
  await screen.findByText(/用户名或密码不正确/)
  net.data.session = net.data['session/login'] = { ...profile, must_change: true }
  await click('登录')
  await screen.findByText('修改密码')
  fill('当前密码', 'holdings123456')
  fill('新密码', 'market123456')
  fill('确认新密码', 'market654321')
  await click('保存并重新登录')
  await screen.findByText(/不一致/)
  net.data.session = failRequest('login_required', 401)
  fill('确认新密码', 'market123456')
  await click('保存并重新登录')
  await screen.findByText('登录 SeedRail')
  net.data.session = net.data['session/login'] = profile
  fill('用户名', 'Alice')
  fill('密码', 'market123456')
  await click('登录')
  await screen.findByText('任务监控')
  await click(/Alice/)
  fireEvent.keyDown(window, { key: 'Escape' })
  await click(/Alice/)
  net.data.session = failRequest('login_required', 401)
  await click('退出登录')
  await screen.findByText('登录 SeedRail')
  net.data.session = profile
  fill('用户名', 'Alice')
  fill('密码', 'market123456')
  await click('登录')
  await click(/Alice/)
  await click('修改密码')
  net.data.session = failRequest('login_required', 401)
  await click('退出登录')
  await screen.findByText('登录 SeedRail')
  expect(screen.queryByText('任务监控')).toBeNull()
})
it('locks a different session and clears the previous selection', async () => {
  showPage('page=workers')
  await screen.findByText('满载')
  fireEvent.pointerDown(window)
  await waitFor(() => expect(net.handle.mock.calls.some(([p]) => p.endsWith('/activity'))).toBe(true))
  net.data.session = { ...profile, csrf: 'new' }
  new MockChannel().postMessage('session')
  await screen.findByText('登录 SeedRail')
  expect(location.hash).toBe('')
})
it('shows the failure of a later rerun while keeping earlier logs', async () => {
  net.data['instances/detail'] = { ...taskRow, active_id: null, latest_id: 127, state: 'Failure' }
  net.data.executions = {
    ...observed,
    items: [
      { ...initialRun, state: 'Success', exit_code: 0 },
      { ...initialRun, execution_id: 127, execution_number: 2 },
    ],
  }
  showPage()
  const latest = await screen.findByRole('button', { name: /#2 · v0.*Failure.*最近执行/ })
  const best = screen.getByRole('button', { name: /#1 · v0.*Success/ })
  expect(document.querySelector('.runs button')).toBe(latest)
  expect(latest.title).toContain('127')
  expect(document.querySelector('.detail')?.textContent).not.toContain('#127')
  expect(screen.queryByText('活动执行')).toBeNull()
  expect(screen.getByText(/当前执行 #2/)).toBeTruthy()
  expect(screen.queryByText('最佳结果')).toBeNull()
  fireEvent.click(best)
  await waitFor(() => expect(best.getAttribute('aria-pressed')).toBe('true'))
})
it('keeps the filtered business dates across group pages and clears the filters', async () => {
  showPage()
  await screen.findByText('ABC')
  expect(screen.getByRole('button', { name: /#2 · v0.*活动执行.*最近执行/ })).toBeTruthy()
  expect(document.querySelector('.detail .facts')).toBeNull()
  fill('起始日', '2026-02-06')
  fill('截至', '2026-02-09')
  fill('任务组', 'prices.A')
  fill('实例状态', 'Ready')
  await click('应用筛选')
  await waitFor(() => expect(net.handle.mock.calls.some(([p]) => p.includes('group=prices.A&state=Ready'))).toBe(true))
  await click('下一页')
  await waitFor(() => expect(location.hash).toContain('offset=25'))
  expect(location.hash).toContain('start=2026-02-06')
  expect(location.hash).toContain('end=2026-02-09')
  await click('上一页')
  await click('清空筛选')
  await waitFor(() => expect(location.hash).toBe('#page=tasks'))
  expect((screen.getByLabelText('起始日') as HTMLInputElement).value).toBe('')
})
it('follows a Friday upstream while keeping the filtered list and pinned execution', async () => {
  showPage('page=tasks&group=prices.A&start=2026-02-06&end=2026-02-09')
  await screen.findByText('ABC')
  await click('任务详情 valuation.A 2026-02-09')
  await click(/#1 · v0/)
  await screen.findByText(/已有新执行/)
  await click('stderr')
  await click('从头重读')
  await waitFor(() =>
    expect(net.handle.mock.calls.some(([p]) => p.includes('executions/1/logs?stream=stderr'))).toBe(true),
  )
  await screen.findByText('返回列表')
  await click(/quotes .*#3/)
  await waitFor(() => expect(location.hash).toContain('date=2026-02-06'))
  expect(location.hash).toContain('run=44')
  expect(location.hash).toContain('group=prices.A')
  await click('返回列表')
  await waitFor(() => expect(screen.queryByText('返回列表')).toBeNull())
  await click(/quotes .*要求/)
  await waitFor(() => expect(location.hash).toContain('id=quotes'))
})
it('sends the task version and source displayed before the retry, never the selected execution', async () => {
  showPage()
  await click('取消执行')
  await click('返回')
  await click('取消执行')
  fill('操作原因', 'duplicate trade')
  await click('确认取消执行')
  await screen.findByText('已受理')
  const call = net.handle.mock.calls.find(([p]) => p === '/v1/operations')!
  const sent = JSON.parse(String(call[1].body))
  expect(sent).toMatchObject({
    action: 'cancel',
    expected_version: 0,
    expected_source: 'run-a',
    reason: 'duplicate trade',
  })
  expect(sent.execution_id).toBeUndefined()
  net.data.control = new Error()
  await click('跳过')
  await click('确认跳过')
  await click(/核对原请求/)
  await screen.findByText(/尚未核实原运行库的回执/)
  expect(net.handle.mock.calls.filter(([p, o]) => p === '/v1/operations' && o.method === 'POST')).toHaveLength(2)
})
it('separates an explicit reconfirmation from checking the original receipt', async () => {
  net.data['operations/retry'] = { ...receipt, status: 'confirmation_required', can_reconfirm: true }
  net.data['operations/retry/reconfirm'] = failRequest('permission_denied')
  showPage('page=requests')
  await click(/valuation.A/)
  await click('确认重新发送原请求')
  await screen.findByText(/没有执行此操作/)
  net.data['operations/retry'] = net.data['operations/retry/reconfirm'] = receipt
  await click('确认重新发送原请求')
  await screen.findByText(/执行 #1/)
  await click('查看实例')
  await screen.findByText('任务监控')
})
it('filters audit by portfolio owner and pages by sequence', async () => {
  const item = (net.data.audit as any).items[0]
  net.data.audit = { items: Array.from({ length: 100 }, (_, seq) => ({ ...item, seq: 101 - seq })) }
  showPage('page=audit')
  await screen.findByText('操作审计')
  fill('用户', 'alice')
  await click('筛选')
  await waitFor(() => expect(location.hash).toContain('principal=alice'))
  await click('下一页')
  await click('上一页')
  await waitFor(() => expect(location.hash).not.toContain('before='))
  await click('刷新视图')
})
it('keeps invalid input, rechecks preview on reconnect and removes accepted argv', async () => {
  showPage()
  await click('新建临时任务')
  await screen.findByText('运行命令')
  fill('业务日期', '2026-02-09')
  fill('可执行文件', 'check.exe')
  await click('添加参数')
  fill('参数 1', 'A')
  await click('添加参数')
  await click('移除参数 2')
  fill('期待退出码', '[oops')
  await click('预览命令')
  await screen.findByText(/格式有误/)
  fill('期待退出码', '[0]')
  await click('预览命令')
  await screen.findByText(/check.exe/)
  expect(net.handle.mock.calls.find(([p]) => p.endsWith('/preview'))![1].body).toContain('check.exe')
  net.data['temporary-tasks/previews/tmp77/confirm'] = new Error()
  await click('确认提交')
  await screen.findByText(/连接中断/)
  net.data['temporary-tasks/previews/tmp77/confirm'] = receipt
  net.data['temporary-tasks/previews/tmp77'] = receipt
  await waitFor(() => expect((screen.getByText('确认提交') as HTMLButtonElement).disabled).toBe(false))
  await click('确认提交')
  await screen.findByText('提交记录')
  expect(screen.queryByText(/check.exe/)).toBeNull()
  await click('查看任务实例')
  await screen.findByText('任务监控')
  changeView({ page: 'new', preview: 'tmp77' })
  await click('另建任务')
  await screen.findByText('运行命令')
  expect((screen.getByLabelText('可执行文件') as HTMLInputElement).value).toBe('')
})
it('receives a second tab notification without posting anything', async () => {
  showPage('page=new&preview=tmp77')
  await screen.findByText(/check.exe/)
  net.data['temporary-tasks/previews/tmp77'] = receipt
  new MockChannel().postMessage('preview')
  await screen.findByText('提交记录')
  expect(net.handle.mock.calls.every(([p, o]) => p === '/v1/session/bind' || o.method === 'GET')).toBe(true)
})
it('decodes split Chinese bytes and rejects a changed stream or truncated offset', async () => {
  net.data['executions/2/logs'] = (url: URL) => {
    const start = url.searchParams.get('offset') === '0'
    return {
      ...observed,
      execution_id: 2,
      stream: 'stdout',
      data: btoa(start ? '\xe6\xa0' : '\xb8'),
      next_offset: start ? 2 : 3,
      ended: !start,
      complete: false,
    }
  }
  showPage()
  await screen.findByText('核')
  await screen.findByText(/日志不完整/)
  net.data['executions/2/logs'] = failRequest('log_offset_beyond_end', 416)
  await click('从头重读')
  await screen.findByText(/日志已截断/)
  net.data['executions/2/logs'] = { source: 'run-b' }
  await click('从头重读')
  await screen.findByText(/运行库已更换/)
  expect(screen.queryByRole('button', { name: '从头重读' })).toBeNull()
  expect(screen.queryByText('核')).toBeNull()
  net.data['executions/2/logs'] = Response.json({ code: 'worker_offline' }, { status: 503 })
  await click('重新读取列表')
  await click('任务详情 valuation.A 2026-02-09')
  await screen.findByText(/原 Worker 已离线/)
})
it('does not fetch logs without grants or send another stop while waiting for Worker', async () => {
  net.data.session = { ...profile, rights: ['task_view'] }
  net.data['instances/detail'] = { ...taskRow, limited: true, actions: [] }
  net.data.executions = { ...observed, items: [] }
  showPage()
  await screen.findByText('依赖 Grid')
  expect(screen.queryByText('执行历史')).toBeNull()
  expect(net.handle.mock.calls.some(([p]) => p.includes('/logs'))).toBe(false)
  net.data['instances/detail'] = { ...taskRow, source: 'other' }
  await click('刷新视图')
  await screen.findByText(/运行库已更换/)
})
it('mounts the service entry with the Chakra provider', async () => {
  document.body.innerHTML = '<div id="root"></div>'
  history.replaceState({}, '', '/#page=workers')
  await import('../src/monitor_app')
  await screen.findByText('执行节点')
}, 20000)
