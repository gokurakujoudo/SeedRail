import React from 'react'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { DateControl } from '../src/date_control'
import { DateRange } from '../src/date_range'
import { localOptions, shiftDay, localDate } from '../src/calendar_values'

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
})
const click = (name: string) => fireEvent.click(screen.getByRole('button', { name }))
const change = (name: string, value: string) => fireEvent.change(screen.getByLabelText(name), { target: { value } })
it('leaves an audit date unchanged on cancellation and moves by days or full weeks across years', () => {
  const { container } = render(
    <form>
      <DateControl title="业务日期" name="day" />
    </form>,
  )
  const input = screen.getByLabelText('业务日期') as HTMLInputElement
  change('业务日期', '2026-12-31')
  fireEvent.keyDown(input, { key: 'ArrowDown' })
  const previous = document.activeElement!
  expect(previous.getAttribute('aria-label')).toBe('2026-12-31')
  fireEvent.keyDown(previous, { key: 'ArrowRight' })
  expect(document.activeElement!.getAttribute('aria-label')).toBe('2027-01-01')
  fireEvent.keyDown(document.activeElement!, { key: 'ArrowDown' })
  expect(document.activeElement!.getAttribute('aria-label')).toBe('2027-01-08')
  click('2027-01-08')
  fireEvent.keyDown(document.activeElement!, { key: 'Escape' })
  expect(input.value).toBe('2026-12-31')
  click('打开日历')
  click('回到本月')
  click('今天')
  click('应用日期')
  expect(input.value).toBe(localDate())
  click('清空日期')
  change('业务日期', '2026-02-29')
  expect(container.querySelector('form')!.checkValidity()).toBe(false)
  click('清空日期')
  expect(container.querySelector('form')!.checkValidity()).toBe(true)
})
it('commits a seven day inclusive window with Enter and accepts seconds in the embedded clock', () => {
  const { container } = render(
    <form>
      <DateRange />
      <DateControl title="启动截止" name="deadline" time />
    </form>,
  )
  click('选择日期段')
  click('近 7 天')
  fireEvent.keyDown(screen.getByRole('button', { name: localDate() }), { key: 'Enter' })
  const values = () => Object.fromEntries(new FormData(container.querySelector('form')!))
  expect(values().start).toBe(shiftDay(localDate(), -6))
  expect(values().end).toBe(localDate())
  change('启动截止', '2026-03-01 15:30:00')
  click('打开日历')
  change('本地时间', '18:00:05')
  click('应用日期')
  expect(values().deadline).toBe(new Date('2026-03-01T18:00:05').toISOString())
  click('打开日历')
  click('2026-03-02')
  change('本地时间', '18:30')
  click('应用日期')
  expect(values().deadline).toBe(new Date('2026-03-02T18:30:00').toISOString())
  click('清空日期')
  expect(values().deadline).toBe('')
})
it('blocks the skipped hour at a London clock change and requires the intended offset on the repeated hour', () => {
  const time = '2026-10-25 01:30:00'
  const london = (d: Date) =>
    d.toISOString() >= '2026-03-29T01:00:00Z' && d.toISOString() < '2026-10-25T01:00:00Z' ? -60 : 0
  expect(localOptions('9999-12-31 23:30:00', () => 300)).toEqual([])
  expect(localOptions('0001-01-01 00:30:00', () => -480)).toEqual([])
  expect(localOptions('2026-03-29 01:30:00', london)).toEqual([])
  expect(localOptions(time, london).map((x) => x.label)).toEqual(['UTC+01:00', 'UTC+00:00'])
  vi.spyOn(Date.prototype, 'getTimezoneOffset').mockImplementation(function (this: Date) {
    return london(this)
  })
  const onChange = vi.fn()
  const { container } = render(
    <form>
      <DateControl title="启动截止" time onChange={onChange} />
    </form>,
  )
  change('启动截止', '2026-03-29 01:30:00')
  expect(container.querySelector('form')!.checkValidity()).toBe(false)
  change('启动截止', time)
  expect(container.querySelector('form')!.checkValidity()).toBe(false)
  change('启动截止 UTC 偏移', '2026-10-25T01:30:00.000Z')
  expect(onChange).toHaveBeenLastCalledWith('2026-10-25T01:30:00.000Z', time)
  expect(container.querySelector('form')!.checkValidity()).toBe(true)
  change('启动截止 UTC 偏移', '')
  expect(onChange).toHaveBeenLastCalledWith('invalid', time)
})
