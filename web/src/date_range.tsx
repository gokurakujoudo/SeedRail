import React, { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { CalendarRange, ChevronLeft, ChevronRight, X } from 'lucide-react'
import './date_range.css'

type DateSpan = { start: string; end: string }

import { isDate, localDate, shiftDay } from './calendar_values'

function getMonth(day: string, offset = 0) {
  // Work on date labels, not on instants in the browser's time zone.
  const date = new Date(day.slice(0, 7) + '-01T00:00:00Z')
  date.setUTCMonth(date.getUTCMonth() + offset)
  return date.toISOString().slice(0, 10)
}

type PickerProps = DateSpan & {
  field: React.RefObject<HTMLElement | null>
  single?: boolean
  clock?: string
  close: (choice?: DateSpan) => void
}
export function RangeCalendar({ start, end, field, close, single, clock }: PickerProps) {
  const today = localDate()
  const [time, setTime] = useState(clock)
  const [chosen, setChosen] = useState<DateSpan>()
  const focus = useRef('')
  const first = isDate(start) ? start : isDate(end) ? end : today
  const [month, setMonth] = useState(getMonth(first))
  const [pivot, setPivot] = useState('')
  const [hover, setHover] = useState('')
  const popup = useRef<HTMLDivElement>(null)
  const last = '9999-12-01'
  const colors = pivot ? [pivot, hover || pivot].sort() : chosen ? [chosen.start, chosen.end] : [start, end]

  useLayoutEffect(() => {
    const menu = popup.current!
    const position = () => {
      const anchor = field.current!.getBoundingClientRect()
      menu.style.left = Math.max(6, Math.min(anchor.left, innerWidth - menu.offsetWidth - 6)) + 'px'
      const below = anchor.bottom + 4
      menu.style.top =
        (below + menu.offsetHeight < innerHeight ? below : Math.max(6, anchor.top - 4 - menu.offsetHeight)) + 'px'
    }
    position()
    menu.querySelector<HTMLButtonElement>('[aria-label="' + (focus.current || first) + '"]')?.focus()
    focus.current = ''
    window.addEventListener('resize', position)
    window.addEventListener('scroll', position, true)
    return () => {
      window.removeEventListener('resize', position)
      window.removeEventListener('scroll', position, true)
    }
  }, [field, month, first])

  useEffect(() => {
    const outside = (e: Event) => {
      const target = e.target as Node
      if (!field.current?.contains(target) && !popup.current?.contains(target)) close()
    }
    const cancel = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.preventDefault()
        close()
        field.current?.querySelector('button')?.focus()
      }
    }
    document.addEventListener('pointerdown', outside)
    document.addEventListener('keydown', cancel)
    return () => {
      document.removeEventListener('pointerdown', outside)
      document.removeEventListener('keydown', cancel)
    }
  }, [close, field])
  function applyChoice() {
    if (!chosen || time === '') return
    close(time ? { ...chosen, start: chosen.start + ' ' + (time.length === 5 ? time + ':00' : time) } : chosen)
    field.current?.querySelector('button')?.focus()
  }
  function pickDay(day: string) {
    if (!single && !pivot) {
      setPivot(day)
      setHover(day)
      setChosen(undefined)
      return
    }
    const [start, end] = [pivot || day, day].sort()
    setChosen({ start, end })
    setPivot('')
  }
  function moveDay(e: React.KeyboardEvent, day: string) {
    const offsets: Record<string, number> = { ArrowUp: -7, ArrowDown: 7, ArrowLeft: -1, ArrowRight: 1 }
    if (e.key === 'Enter' && chosen && [chosen.start, chosen.end].includes(day)) {
      e.preventDefault()
      applyChoice()
    }
    if (!offsets[e.key]) return
    e.preventDefault()
    const next = shiftDay(day, offsets[e.key])
    const target = popup.current!.querySelector<HTMLButtonElement>('[aria-label="' + next + '"]')
    if (target && !(innerWidth <= 540 && getMonth(next) !== month)) target.focus()
    else {
      focus.current = next
      setMonth(getMonth(next))
    }
  }
  function renderMonth(value: string) {
    const date = new Date(value)
    const skip = (date.getUTCDay() + 6) % 7
    date.setUTCMonth(date.getUTCMonth() + 1, 0)
    return (
      <div className="monthGrid" key={value}>
        <strong>
          {value.slice(0, 4)} 年 {Number(value.slice(5, 7))} 月
        </strong>
        {Array.from('一二三四五六日', (name) => (
          <span key={name}>{name}</span>
        ))}
        {Array.from({ length: skip }, (_, i) => (
          <i key={'gap' + i} />
        ))}
        {Array.from({ length: date.getUTCDate() }, (_, i) => {
          const day = value.slice(0, 8) + String(i + 1).padStart(2, '0')
          return (
            <button
              key={day}
              type="button"
              aria-label={day}
              aria-current={day === today ? 'date' : undefined}
              aria-pressed={colors.includes(day)}
              data-inside={day > colors[0] && day < colors[1]}
              onMouseEnter={() => setHover(day)}
              onFocus={() => setHover(day)}
              onKeyDown={(e) => moveDay(e, day)}
              onClick={() => pickDay(day)}
            >
              {i + 1}
            </button>
          )
        })}
      </div>
    )
  }
  return createPortal(
    <div className="rangeCalendar" ref={popup} role="dialog" aria-label={single ? '选择日期' : '选择业务日期范围'}>
      <div className="rangeTools">
        <button
          type="button"
          aria-label="上个月"
          disabled={month === '0001-01-01'}
          onClick={() => setMonth(getMonth(month, -1))}
        >
          <ChevronLeft size={16} />
        </button>
        <span aria-live="polite">{pivot ? pivot + ' 起 · 选择另一端' : single ? '选择日期' : '选择起止日期'}</span>
        <button type="button" className="textButton" onClick={() => setMonth(getMonth(today))}>
          回到本月
        </button>
        <button
          type="button"
          aria-label="下个月"
          disabled={month === last}
          onClick={() => setMonth(getMonth(month, 1))}
        >
          <ChevronRight size={16} />
        </button>
      </div>
      <div className="rangeMonths">
        {renderMonth(month)}
        {!single && month !== last && renderMonth(getMonth(month, 1))}
      </div>
      <div className="calendarActions">
        {time !== undefined && (
          <input
            aria-label="本地时间"
            type="time"
            step="1"
            value={time}
            onChange={(e) => {
              setTime(e.target.value)
              if (!chosen && isDate(start)) setChosen({ start, end })
            }}
          />
        )}
        <button
          type="button"
          onClick={() => {
            setMonth(getMonth(today))
            setPivot('')
            setChosen({ start: today, end: today })
          }}
        >
          今天
        </button>
        {!single && (
          <button
            type="button"
            onClick={() => {
              setMonth(getMonth(shiftDay(today, -6)))
              setPivot('')
              setChosen({ start: shiftDay(today, -6), end: today })
            }}
          >
            近 7 天
          </button>
        )}
        <span>{chosen && (single ? chosen.start : chosen.start + ' 至 ' + chosen.end)}</span>
        <button type="button" className="primary" disabled={!chosen || time === ''} onClick={applyChoice}>
          应用日期
        </button>
      </div>
    </div>,
    field.current?.closest('dialog') ?? document.body,
  )
}

type DateRangeOptions = { startLabel?: string; endLabel?: string; onChange?: (span: DateSpan) => void; label?: string }
function DateField({
  start,
  end,
  onChange,
  startLabel = '起始日',
  endLabel = '截至',
  label = '业务日期范围',
}: DateSpan & DateRangeOptions) {
  const initial = { start, end }
  const [span, setSpan] = useState(initial)
  const [open, setOpen] = useState(false)
  const field = useRef<HTMLDivElement>(null)
  function closeMenu(choice?: DateSpan) {
    if (choice) {
      setSpan(choice)
      onChange?.(choice)
    }
    setOpen(false)
  }
  function renderInput(name: keyof DateSpan, title: string) {
    const value = span[name]
    const invalid = value && !isDate(value)
    const reversed = name === 'end' && isDate(span.start) && value && value < span.start
    const error = invalid ? '请按 YYYY-MM-DD 输入有效的业务日期' : reversed ? '截至日不能早于起始日' : ''
    return (
      <input
        ref={(el) => {
          el?.setCustomValidity(error)
        }}
        aria-label={title}
        name={name}
        value={value}
        type="text"
        placeholder={name === 'start' ? '开始日期' : '结束日期'}
        title={error || title + ' · YYYY-MM-DD'}
        autoComplete="off"
        maxLength={10}
        aria-invalid={!!error}
        onFocus={() => setOpen(false)}
        onClick={() => setOpen(true)}
        onChange={(e) => {
          setOpen(false)
          closeMenu({ ...span, [name]: e.target.value })
        }}
      />
    )
  }
  return (
    <div className="dateRange" ref={field} role="group" aria-label={label}>
      <button
        type="button"
        aria-label="选择日期段"
        title="选择日期段"
        aria-expanded={open}
        aria-haspopup="dialog"
        onClick={() => setOpen(!open)}
      >
        <CalendarRange size={16} />
      </button>
      {renderInput('start', startLabel)}
      <span aria-hidden="true">至</span>
      {renderInput('end', endLabel)}
      <button
        type="button"
        aria-label="清空日期段"
        title="清空日期段"
        disabled={!span.start && !span.end}
        onClick={() => closeMenu({ start: '', end: '' })}
      >
        <X size={14} />
      </button>
      {open && <RangeCalendar {...span} field={field} close={closeMenu} />}
    </div>
  )
}

export function DateRange({ start = '', end = '', ...props }: Partial<DateSpan> & DateRangeOptions) {
  return <DateField {...props} key={props.onChange ? 'edit' : start + '/' + end} start={start} end={end} />
}
