import React from 'react'
import { afterEach, expect, it, vi } from 'vitest'
import { render, fireEvent, screen, cleanup } from '@testing-library/react'
import { ReviewChanges } from '../../src/config/review_changes'
import { alignLines } from '../../src/config/line_comparison'
import { type ReviewRound, copySample, parseSamples } from '../../src/config/review_models'
import { SampleResult, ScenarioFields } from '../../src/config/review_samples'

afterEach(cleanup)
const before = 'venue: "LSE"\ncutoff: 10\n# End\n'
const source = 'venue: "LSE"\nprice: 5\ncutoff: 9\n# End'
const note = {
  id: 5,
  action: 'comment',
  created: '2026-02-01T00:00Z',
  actor: 'Sam',
  data: { line: 1, end_line: 2, side: 'after', message: 'Which time zone?' },
}
const round: ReviewRound = {
  revision: 1,
  official: 1,
  before,
  source,
  cause: 'open',
  events: [note],
  checks: [],
  samples: [],
}
const button = (name: string) => screen.getByRole('button', { name })
it('anchors multi-line notes on either side, cancels drafts and preserves edit identity', () => {
  const act = vi.fn(async (_action: string, _body?: object, done?: () => void) => done?.())
  const props = { round, original: before, canWrite: true, principal: 'Sam', act, latest: false }
  const { rerender } = render(<ReviewChanges {...props} />)
  fireEvent.click(button('编辑评论'))
  const write = (value: string) => fireEvent.change(screen.getByLabelText('行评论'), { target: { value } })
  write('UTC?')
  fireEvent.click(button('保存修改'))
  expect(act.mock.calls[0].slice(0, 2)).toEqual(['edit_comment', { comment_id: 5, previous_edit: 0, message: 'UTC?' }])
  const edit = { ...note, id: 7, action: 'edit_comment', data: { ...note.data, message: 'UTC?', comment_id: 5 } }
  rerender(<ReviewChanges {...props} round={{ ...round, events: [note, edit] }} />)
  expect(screen.queryByText('Which time zone?')).toBeNull()
  fireEvent.click(button('编辑评论'))
  fireEvent.click(button('保存修改'))
  expect(act.mock.calls[1][1]).toMatchObject({ comment_id: 5, previous_edit: 7 })
  const line = (n: number) => button('main第 ' + n + ' 行添加评论')
  fireEvent.mouseDown(line(3))
  fireEvent.mouseEnter(line(1), { buttons: 1 })
  fireEvent.mouseUp(line(1))
  write('Later?')
  fireEvent.click(button('发表评论'))
  expect(act.mock.calls[2][1]).toEqual({ side: 'before', line: 1, end_line: 3, message: 'Later?' })
  fireEvent.click(line(1))
  fireEvent.click(line(3), { shiftKey: true })
  expect(screen.getByText('main · L1–L3')).toBeTruthy()
  fireEvent.click(button('取消'))
  rerender(<ReviewChanges {...props} canWrite={false} latest />)
  expect(screen.queryByText('Which time zone?')).toBeNull()
  expect(screen.queryByLabelText('行评论')).toBeNull()
})
it('aligns inserted and deleted lines without shifting original numbers', () => {
  expect(alignLines(source, before).at(-1)?.after?.number).toBe(3)
  expect(alignLines('', source)[0].before).toBeUndefined()
  expect(alignLines(before, '')[0].after).toBeUndefined()
  expect(alignLines('', Array(2002).fill('price').join('\n'))).toHaveLength(2002)
})
it('validates related literal and LCL inputs without changing omitted defaults', () => {
  const row = copySample({
    day: '2026-02-02',
    parameters: { flag: false, price: 0, venue: '' },
    expressions: { day: 'f"{as_of_date}"' },
  })
  expect(parseSamples([row])[0]).toMatchObject({
    parameters: { flag: false, price: 0, venue: '' },
    expressions: { day: 'f"{as_of_date}"' },
  })
  expect(() => parseSamples([{ ...row, values: [...row.values, row.values[0]] }])).toThrow('参数名')
  expect(() => parseSamples([{ ...row, values: [{ key: 'n', mode: 'LCL', value: '' }] }])).toThrow('表达式')
  const change = vi.fn()
  render(<ScenarioFields row={row} change={change} names={['price']} />)
  fireEvent.click(button('删除参数 2'))
  expect(change.mock.calls[0][0].values.map((v: { key: string }) => v.key)).toEqual(['flag', 'venue', 'day'])
})
it('keeps the changed task name when compact output omits the rest of the definition', () => {
  const feed = { task_id: 'prices', argv: ['primary'] }
  const preview = { group: 'UK', date: '2026-02-27', parameters: {}, tasks: [feed, { task_id: 'fx' }] }
  const report = {
    sample: { day: preview.date },
    before: { enabled: true, preview },
    after: { enabled: true, preview: { ...preview, tasks: [{ ...feed, argv: ['backup'] }, { task_id: 'fx' }] } },
  }
  render(<SampleResult report={report} />)
  expect(document.querySelector('.taskComparison h3')?.textContent).toContain('prices')
  expect(document.querySelectorAll('.taskComparison')).toHaveLength(1)
  fireEvent.change(screen.getByLabelText('定位任务'), { target: { value: 'fx' } })
  expect(screen.getByText('两侧任务定义一致')).toBeTruthy()
  fireEvent.click(button('仅看差异'))
  expect(document.querySelector('.taskComparison h3')?.textContent).toContain('fx')
})
