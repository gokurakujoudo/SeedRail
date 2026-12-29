import { screen } from '@testing-library/react'
import { afterEach, expect, it } from 'vitest'
import { active, endReview, first, getButton, match, press, primary, startReview, summary } from './dispatch_fixture'

afterEach(endReview)

it('shows both observations of a shared quote without turning a waiting candidate into evidence', async () => {
  const net = startReview()
  const quote = { ...primary, state: null, varied: true }
  const early = {
    ...first,
    key: { ...first.key, task_instance_id: 'early' },
    execution_id: 81,
    parents: [{ ...quote, observed_state: 'Running', offset: null, used: false }],
  }
  const late = {
    ...first,
    key: { ...first.key, task_instance_id: 'late' },
    execution_id: 82,
    parents: [{ ...quote, observed_state: 'Success', offset: null, used: true }],
  }
  const center = {
    ...first,
    parents: [
      { ...early, used: true, offset: 0 },
      { ...late, used: true, offset: 1 },
    ],
  }
  net.data['executions/1/dispatch'] = { ...summary, items: [center, early, late, quote] }
  await press('复盘本次派发')
  const source = await getButton(/^quotes .*多次观察不同$/)
  expect(source.title).toMatch(/early .*Running/)
  expect(source.title).toMatch(/late .*Success/)
  const before = await getButton(/^定位条件 quotes .* → early /)
  const after = await getButton(/^定位条件 quotes .* → late /)
  expect(before.parentElement!.querySelector('[data-direction]')!.hasAttribute('stroke-dasharray')).toBe(true)
  expect(after.parentElement!.querySelector('[data-direction]')!.hasAttribute('stroke-dasharray')).toBe(false)
})

it('labels a switch differently from an absent quote in the shared node tooltip', async () => {
  const net = startReview()
  const quote = { ...primary, execution_id: null, state: null, version: null, varied: true }
  const missing = { ...quote, observed_state: null, offset: 0, used: false }
  const switching = { ...missing, switching: true }
  const revised = { ...first, key: { ...first.key, task_instance_id: 'replacement' }, execution_id: 81 }
  net.data['executions/1/dispatch'] = {
    ...summary,
    items: [{ ...first, parents: [missing] }, { ...revised, parents: [switching] }, quote],
  }
  await press('复盘本次派发')
  const source = await getButton(/^quotes .*多次观察不同$/)
  expect(source.title).toMatch(/valuation.A .*未登记/)
  expect(source.title).toMatch(/replacement .*换版中/)
  expect(source.hasAttribute('disabled')).toBe(true)
})

it('requests the first page again when the runtime responds with a different attempt', async () => {
  const net = startReview()
  net.data['executions/1/dispatch'] = active
  await press('复盘本次派发')
  await screen.findByText('查询期间数据已变更')
  net.data['executions/1/dispatch'] = summary
  await press('重新读取')
  await screen.findByText(/后续修正 Abolished/)
})

it('retains direct conditions and page links when access is restricted only further upstream', async () => {
  const net = startReview()
  const hidden = { ...first, key: { ...first.key, task_instance_id: 'restricted' }, execution_id: null, masked: true }
  const sales = { ...primary, conditions_restricted: true, parents: [{ ...hidden, offset: null, used: false }] }
  net.data['executions/1/dispatch'] = {
    ...summary,
    restricted: true,
    conditions_restricted: false,
    items: [summary.items[0], sales, hidden],
    conditions: [match],
    total: 51,
  }
  await press('复盘本次派发')
  await screen.findByText('依据受限')
  expect(screen.getByLabelText('依赖条件').textContent).toContain('放行依据')
  expect(screen.queryByRole('button', { name: /^定位条件 restricted / })).toBeNull()
  expect(await getButton('下一页条件')).toBeTruthy()
  expect(await getButton(/^定位条件 quotes /)).toBeTruthy()
})

it('refreshes a whole history page by dispatch frame even if the global revision advances', async () => {
  const net = startReview()
  net.data['executions/1/dispatch'] = (url: URL) => {
    const next = url.searchParams.get('offset') === '50'
    return {
      ...summary,
      revision: next ? 82 : 81,
      total: 51,
      conditions: next ? [{ ...match, used: false, path: [49] }] : [match],
    }
  }
  await press('复盘本次派发')
  await press('下一页条件')
  await screen.findByText('51–51 / 51')
  expect(screen.getByLabelText('依赖条件').textContent).toContain('已命中，未采用')
  expect(screen.getByLabelText('依赖条件').textContent).not.toContain('放行依据')
})

it('requires a fresh current verdict if the runtime advances between pages', async () => {
  const net = startReview()
  net.data['executions/2/dispatch'] = { ...active, total: 51, conditions: [match] }
  await press('复盘本次派发')
  await press('当前判定')
  await screen.findByText('按当前定义和最新执行重新核对')
  net.data['executions/2/dispatch'] = { ...active, revision: active.revision + 1 }
  await press('下一页条件')
  await screen.findByText('查询期间数据已变更')
  await press('重新读取')
  await screen.findByText('当前无依赖')
})
