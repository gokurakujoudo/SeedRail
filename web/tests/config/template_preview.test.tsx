import React from 'react'
import { afterEach, expect, it, vi } from 'vitest'
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'
import { PreviewPanel } from '../../src/config/preview_panel'
import { useConfigDesk } from '../../src/config/use_config_desk'
import { SessionContext } from '../../src/desk_client'
import { makeNetwork, profile } from '../monitor_fixture'

const day = '2026-12-14'
const template = 'nav'
const row = {
  template,
  version: 'branch',
  stamp: 'first',
  official: 1,
  owner: profile.principal,
  source: 'tasks.nav.depends: groups.market(portfolio).close',
}
const definition = {
  enabled: true,
  parameters: { portfolio: { display_title: '组合', type: 'str', default: null } },
}
const successful = {
  ...definition,
  calendar_sources: [
    {
      group: 'market("UK")',
      official: 2,
      version: 'active-market',
      targets: [{ task: 'nav', target: 'market("UK").close', day: '2026-12-10' }],
    },
  ],
  preview: { group: 'nav("UK")', date: day, tasks: [{ task_id: 'nav' }] },
}
function TemplatePreview() {
  const desk = useConfigDesk()
  const simulateGroup = (date?: string, values?: Record<string, unknown>, expressions?: Record<string, string>) =>
    void desk.runAction(() => desk.simulateGroup(date, values, expressions))
  return (
    <>
      {desk.opened && <button onClick={() => simulateGroup()}>检查并预览</button>}
      {desk.error && <p role="alert">{desk.error}</p>}
      <button onClick={() => desk.changePage(desk.page === 'source' ? 'history' : 'source')}>切换版本页</button>
      <button onClick={() => desk.openReview(desk.reviewPage ? undefined : 'list')}>切换评审页</button>
      {desk.page === 'source' && !desk.reviewPage && desk.report && (
        <PreviewPanel report={desk.report} busy={desk.busy} simulateGroup={simulateGroup} />
      )}
    </>
  )
}
async function openPreview(extra = {}) {
  history.replaceState({}, '', '/#page=config&template=nav')
  const network = makeNetwork()
  Object.assign(network.data, {
    'config/status': {
      versions: [row],
      files: [{ template, head: row.version }],
      folders: [],
    },
    'config/read': row,
    'config/check': { ...definition, parameters: { ...definition.parameters, ...extra } },
    'config/preview': successful,
  })
  render(
    <SessionContext.Provider value={profile}>
      <TemplatePreview />
    </SessionContext.Provider>,
  )
  fireEvent.click(await screen.findByText('检查并预览'))
  fireEvent.change(await screen.findByLabelText('模拟业务日'), { target: { value: day } })
  fireEvent.change(screen.getByLabelText('组合 · str'), { target: { value: 'UK' } })
  return network
}
const simulate = () => fireEvent.click(screen.getByRole('button', { name: '运行模拟' }))

it('does not pair a previous calendar and outcome with a remounted input form', async () => {
  await openPreview()
  simulate()
  await screen.findByText(/模拟任务/)
  fireEvent.change(screen.getByLabelText('组合 · str'), { target: { value: 'US' } })
  expect(screen.getByText(/输入已更改/)).toBeTruthy()
  fireEvent.click(screen.getByText('切换版本页'))
  fireEvent.click(screen.getByText('切换版本页'))
  expect(screen.queryByText(/模拟任务|上游日历/)).toBeNull()
})

it('discards a late preview after visiting the review page', async () => {
  const { handle } = await openPreview()
  let finish!: (r: Response) => void
  handle.mockImplementationOnce(
    () =>
      new Promise<Response>((resolve) => {
        finish = resolve
      }),
  )
  simulate()
  fireEvent.click(screen.getByText('切换评审页'))
  fireEvent.click(screen.getByText('切换评审页'))
  await act(async () => {
    finish(Response.json(successful))
  })
  expect(screen.queryByText(/模拟任务|上游日历/)).toBeNull()
})

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

it('keeps the London NAV form when the upstream calendar is inactive and can retry after activation', async () => {
  const { data, handle } = await openPreview()
  data['config/preview'] = {
    error: 'upstream_unavailable',
    unavailable: [{ template: 'market', task: 'nav', reason: 'inactive' }],
  }
  simulate()
  await screen.findByText(/nav.*market.*未激活/)
  expect(screen.queryByText(/已禁用，将跳过/)).toBeNull()
  expect(screen.getByLabelText<HTMLInputElement>('模拟业务日').value).toBe(day)
  expect(screen.getByLabelText<HTMLInputElement>('组合 · str').value).toBe('UK')
  data['config/preview'] = successful
  simulate()
  await screen.findByText(/模拟任务/)
  expect(screen.getByText(/上游日历.*market\("UK"\).*v2/)).toBeTruthy()
  expect(screen.getByText(/nav.*market\("UK"\).close.*2026-12-10/)).toBeTruthy()
  expect(screen.queryByText(/未激活/)).toBeNull()
  const inputs = handle.mock.calls
    .filter(([url]) => url.endsWith('/preview'))
    .map(([, o]) => JSON.parse(String(o.body)))
  expect(inputs).toEqual(
    Array(2).fill({ template, version: row.version, stamp: row.stamp, day, parameters: { portfolio: 'UK' } }),
  )
})

it('drops earlier task results and calendar observations when the next simulation fails', async () => {
  const { data } = await openPreview()
  simulate()
  await screen.findByText(/模拟任务/)
  data['config/preview'] = Response.json({ code: 'preview_timeout' }, { status: 503 })
  simulate()
  await screen.findByRole('alert')
  expect(screen.queryByText(/模拟任务|上游日历/)).toBeNull()
  expect(screen.getByLabelText<HTMLInputElement>('组合 · str').value).toBe('UK')
})

it('keeps the referenced business day but distinguishes hidden calendar sources from inactive groups', async () => {
  const { data } = await openPreview()
  data['config/preview'] = {
    ...successful,
    calendar_sources: [{ group: 'market("UK")', targets: successful.calendar_sources[0].targets, restricted: true }],
  }
  simulate()
  await screen.findByText(/market.*来源受限/)
  expect(screen.queryByText(/main v/)).toBeNull()
  expect(screen.getByText(/nav.*2026-12-10/)).toBeTruthy()
  data['config/preview'] = {
    error: 'upstream_unavailable',
    unavailable: [{ template: 'market', task: 'nav', reason: 'restricted' }],
  }
  simulate()
  await screen.findByText(/nav.*market.*来源受限/)
  expect(screen.queryByText(/已停用|未激活|不存在/)).toBeNull()
})

it('shows the rejected business parameter instead of a disabled-template warning', async () => {
  const { data, handle } = await openPreview({
    spread: { display_title: '买卖价差', type: 'float', default: 0 },
  })
  data['config/preview'] = { error: 'invalid_expression', parameter: 'spread' }
  fireEvent.change(screen.getByLabelText('买卖价差 · float'), { target: { value: '0.0012' } })
  simulate()
  await screen.findByText(/LCL 表达式或返回类型错误.*spread/)
  const payload = handle.mock.calls.find(([url]) => url.endsWith('/preview'))![1]
  expect(JSON.parse(String(payload.body)).expressions).toEqual({ spread: '0.0012' })
  expect(screen.queryByText(/已禁用/)).toBeNull()
  expect(screen.getByLabelText<HTMLInputElement>('买卖价差 · float').value).toBe('0.0012')
})

it('previews exact account numbers and the signed adjustment without JavaScript rounding', async () => {
  const { data, handle } = await openPreview({
    account: { display_title: '账号', type: 'int', default: 9007199254740992, default_literal: '9007199254740993' },
    spread: { display_title: '偏移', type: 'float', default: null },
  })
  const input = screen.getByLabelText<HTMLInputElement>('账号 · int')
  expect(input.value).toBe('9007199254740993')
  fireEvent.change(input, { target: { value: '9007199254740995' } })
  fireEvent.change(screen.getByLabelText('偏移 · float'), { target: { value: '-0' } })
  const literal = '{"account": 9007199254740995, "spread": -0.0, "portfolio": "UK"}'
  data['config/preview'] = {
    parameter_json: literal,
    preview: { ...successful.preview, parameters: JSON.parse(literal) },
  }
  simulate()
  await screen.findByText(/模拟任务/)
  const payload = handle.mock.calls.find(([url]) => url.endsWith('/preview'))![1]
  expect(JSON.parse(String(payload.body))).toMatchObject({
    parameters: { portfolio: 'UK' },
    expressions: { account: '9007199254740995', spread: '-0.0' },
  })
  expect(screen.getByText(literal)).toBeTruthy()
  expect(screen.queryByText(/9007199254740996/)).toBeNull()
})
