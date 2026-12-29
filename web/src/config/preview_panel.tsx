import { definitionJSON } from '../exit_code_json'
import { DateControl } from '../date_control'
import React, { useState } from 'react'
import { CalendarFeedback } from './calendar_feedback'
import { describeStatus } from './review_models'
import type { PreviewReport } from './config_client'
import { ReleaseTable } from '../release/release_table'
import { AccessNotes } from './access_notes'

export function PreviewPanel({
  report,
  simulateGroup,
  busy,
}: {
  report: PreviewReport
  simulateGroup: (day: string, parameters: Record<string, unknown>, expressions?: Record<string, string>) => void
  busy: boolean
}) {
  const [day, setDay] = useState('')
  const [values, setValues] = useState<Record<string, string>>({})
  const [changed, mark] = useState(false)
  if (!report.error && report.enabled === false)
    return <p className="configPreview">已禁用，将跳过。仅检查组标识和停用标记。</p>
  return (
    <section className="configPreview">
      <h3>
        模拟预览 <small>仅验证此版本的所列样例，不生成任务</small>
      </h3>
      <form
        className="sampleForm"
        onSubmit={(e) => {
          e.preventDefault()
          mark(false)
          const params: Record<string, string | boolean> = Object.create(null)
          const expressions: Record<string, string> = Object.create(null)
          for (const [name, arg] of Object.entries(report.parameters ?? {})) {
            if (!Object.hasOwn(values, name)) continue
            const text = values[name]
            if (arg.type === 'str') params[name] = text
            else if (arg.type === 'bool') params[name] = text === 'true'
            // Preserve signed zero and IDs larger than Number.MAX_SAFE_INTEGER.
            else expressions[name] = arg.type === 'float' && /^-?[0-9]+$/.test(text) ? text + '.0' : text
          }
          if (Object.keys(expressions).length) simulateGroup(day, params, expressions)
          else simulateGroup(day, params)
        }}
      >
        <DateControl
          title="模拟业务日"
          required
          value={day}
          onChange={(value) => {
            mark(true)
            setDay(value)
          }}
        />
        {Object.entries(report.parameters ?? {}).map(([name, arg]) => {
          const props = {
            value: Object.hasOwn(values, name) ? values[name] : (arg.default_literal ?? String(arg.default ?? '')),
            onChange: (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) => {
              mark(true)
              setValues({ ...values, [name]: e.target.value })
            },
          }
          return (
            <label key={name}>
              {arg.display_title} · {arg.type}
              {arg.type === 'bool' ? (
                <select required {...props}>
                  <option value="">请选择</option>
                  <option>true</option>
                  <option>false</option>
                </select>
              ) : (
                <input
                  {...props}
                  required={arg.default === null || arg.type !== 'str'}
                  type={arg.type === 'float' ? 'number' : 'text'}
                  inputMode={arg.type === 'int' ? 'numeric' : undefined}
                  pattern={arg.type === 'int' ? '-?[0-9]+' : undefined}
                  step={arg.type === 'float' ? 'any' : undefined}
                />
              )}
            </label>
          )
        })}
        <button disabled={busy} className="primary">
          运行模拟
        </button>
      </form>
      {report.error && (
        <p role="alert">
          模拟未通过 · {describeStatus(report.error)}
          {report.parameter ? ' · ' + report.parameter : ''}
        </p>
      )}
      <CalendarFeedback report={report} />
      {report.preview && (
        <details open>
          <summary>
            {report.preview.group}　{report.preview.date} · {report.preview.tasks.length} 个模拟任务
          </summary>
          {report.parameter_json && (
            <>
              <small>实际参数</small>
              <pre>{report.parameter_json}</pre>
            </>
          )}
          {changed ? (
            <p role="status">输入已更改，以下仍为上次结果。请重新运行模拟。</p>
          ) : (
            <>
              <AccessNotes tasks={report.preview.tasks} notes={report.access_notes} />
              {report.rule_effects && (
                <ReleaseTable key={report.preview.date} after={report.rule_effects} labels={['', '本次模拟']} />
              )}
            </>
          )}
          <pre>{definitionJSON(report.parameter_json ? report.preview.tasks : report.preview, 2)}</pre>
        </details>
      )}
    </section>
  )
}
