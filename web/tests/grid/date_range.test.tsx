import React from 'react'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, expect, it } from 'vitest'
import { DateRange } from '../../src/date_range'

afterEach(cleanup)
function openRange(start = '2026-11-30', end = '2026-12-07') {
  const { container } = render(
    <form>
      <DateRange start={start} end={end} />
    </form>,
  )
  const form = container.querySelector('form')!
  const values = () => Object.fromEntries(new FormData(form))
  return { form, values }
}
const click = (name: string) => fireEvent.click(screen.getByRole('button', { name }))
const change = (label: string, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } })

it('selects an inclusive reporting interval across month boundaries in either order', () => {
  const { values } = openRange()
  click('选择日期段')
  expect(screen.getByRole('dialog', { name: '选择业务日期范围' })).toBeTruthy()
  click('2026-12-04')
  fireEvent.mouseEnter(screen.getByRole('button', { name: '2026-11-27' }))
  expect(screen.getByRole('button', { name: '2026-11-30' }).getAttribute('data-inside')).toBe('true')
  expect(values()).toEqual({ start: '2026-11-30', end: '2026-12-07' })
  click('2026-11-27')
  expect(values()).toEqual({ start: '2026-11-30', end: '2026-12-07' })
  click('应用日期')
  expect(values()).toEqual({ start: '2026-11-27', end: '2026-12-04' })
  expect(screen.queryByRole('dialog')).toBeNull()
  click('清空日期段')
  expect(values()).toEqual({ start: '', end: '' })
})

it('cancels a partial selection, supports one-day review and rolls through the new year', () => {
  const { values } = openRange('2026-12-31')
  click('选择日期段')
  click('2026-12-31')
  click('下个月')
  fireEvent.keyDown(document, { key: 'Escape' })
  expect(screen.queryByRole('dialog')).toBeNull()
  expect(values().start).toBe('2026-12-31')
  click('选择日期段')
  click('上个月')
  click('2026-11-30')
  click('2026-11-30')
  click('应用日期')
  expect(values()).toEqual({ start: '2026-11-30', end: '2026-11-30' })
  click('选择日期段')
  fireEvent.pointerDown(document.body)
  expect(screen.queryByRole('dialog')).toBeNull()
})

it('rejects impossible dates and reversed typed intervals without shifting business dates to UTC', () => {
  const { form, values } = openRange('', '')
  expect(form.checkValidity()).toBe(true)
  fireEvent.click(screen.getByLabelText('起始日'))
  expect(screen.getByRole('dialog')).toBeTruthy()
  change('起始日', '2026-02-29')
  expect(screen.queryByRole('dialog')).toBeNull()
  expect(form.checkValidity()).toBe(false)
  change('起始日', '2028-02-29')
  expect(form.checkValidity()).toBe(true)
  change('截至', '2028-02-28')
  expect(form.checkValidity()).toBe(false)
  change('截至', '2028-03-01')
  expect(form.checkValidity()).toBe(true)
  expect(values()).toEqual({ start: '2028-02-29', end: '2028-03-01' })
})
