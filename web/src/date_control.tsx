import React, { useRef, useState } from 'react'
import { CalendarDays, X } from 'lucide-react'
import { isDate, localOptions } from './calendar_values'
import { RangeCalendar } from './date_range'

type DateProps = {
  name?: string
  title: string
  required?: boolean
  value?: string
  onChange?: (value: string, text: string) => void
  time?: boolean
}

export function DateControl({ title, name, required, value, onChange, time }: DateProps) {
  const id = React.useId()
  const field = useRef<HTMLSpanElement>(null)
  const [stored, setStored] = useState(value ?? '')
  const [open, setOpen] = useState(false)
  const [choice, setChoice] = useState('')
  const text = time || !onChange ? stored : (value ?? stored)
  const day = text.slice(0, 10)
  const options = time ? localOptions(text) : []
  const selected = options.length === 1 ? options[0].value : choice
  const invalid = text && (time ? !selected : !isDate(text))
  const issue = invalid
    ? options.length
      ? '此时间出现两次，请指定 UTC 偏移'
      : time
        ? '请输入存在的本地日期和时间'
        : '日期无效，请使用 YYYY-MM-DD'
    : ''
  function change(next: string) {
    setStored(next)
    setChoice('')
    setOpen(false)
    const matches = localOptions(next)
    onChange?.(time ? (!next ? '' : matches.length === 1 ? matches[0].value : 'invalid') : next, next)
  }
  return (
    <div className="dateControl">
      <label htmlFor={id}>{title}</label>
      <span className="dateRange" ref={field}>
        <input
          ref={(el) => el?.setCustomValidity(issue)}
          type="text"
          autoComplete="off"
          name={time ? undefined : name}
          value={text}
          id={id}
          aria-label={title}
          aria-invalid={!!issue}
          required={required}
          placeholder={time ? 'YYYY-MM-DD HH:mm:ss' : 'YYYY-MM-DD'}
          className={time ? 'clockValue' : ''}
          onChange={(e) => change(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'ArrowDown') {
              e.preventDefault()
              setOpen(true)
            }
          }}
        />
        <button
          type="button"
          aria-label="打开日历"
          title={'选择' + title}
          aria-expanded={open}
          onClick={() => setOpen(!open)}
        >
          <CalendarDays size={15} />
        </button>
        {!required && text && (
          <button type="button" aria-label="清空日期" title={'清空' + title} onClick={() => change('')}>
            <X size={14} />
          </button>
        )}
      </span>

      {time && (
        <>
          <input type="hidden" name={name} value={selected} />
          <small>
            {Intl.DateTimeFormat().resolvedOptions().timeZone} {options.length === 1 && options[0].label}
          </small>
          {options.length > 1 && (
            <select
              aria-label={title + ' UTC 偏移'}
              value={choice}
              onChange={(e) => {
                setChoice(e.target.value)
                onChange?.(e.target.value || 'invalid', text)
              }}
            >
              <option value="">选择 UTC 偏移</option>
              {options.map((o) => (
                <option value={o.value} key={o.value}>
                  {o.label}
                </option>
              ))}
            </select>
          )}
        </>
      )}
      {issue && <small role="alert">{issue}</small>}
      {open && (
        <RangeCalendar
          field={field}
          single
          clock={time ? text.slice(11) || '00:00:00' : undefined}
          start={day}
          end={day}
          close={(span) => (span ? change(span.start) : setOpen(false))}
        />
      )}
    </div>
  )
}
