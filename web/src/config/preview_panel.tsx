import React, { useState } from 'react'
import type { PreviewReport } from './config_client'

export function PreviewPanel({
  report,
  simulateGroup,
  busy,
}: {
  report: PreviewReport
  simulateGroup: (day: string, parameters: Record<string, unknown>) => void
  busy: boolean
}) {
  const [day, setDay] = useState('')
  const [values, setValues] = useState<Record<string, string>>({})
  if (!report.enabled) return <p className="configPreview">已禁用，将跳过。仅检查组标识和停用标记。</p>
  return (
    <section className="configPreview">
      <h3>
        模拟预览 <small>仅验证此版本的所列样例，不生成任务</small>
      </h3>
      <form
        className="sampleForm"
        onSubmit={(e) => {
          e.preventDefault()
          const params = Object.fromEntries(
            Object.entries(report.parameters)
              .filter(([name]) => Object.hasOwn(values, name))
              .map(([name, arg]) => {
                const text = values[name] ?? String(arg.default ?? '')
                return [name, arg.type === 'str' ? text : arg.type === 'bool' ? text === 'true' : Number(text)]
              }),
          )
          simulateGroup(day, params)
        }}
      >
        <label>
          模拟业务日
          <input type="date" required value={day} onChange={(e) => setDay(e.target.value)} />
        </label>
        {Object.entries(report.parameters).map(([name, arg]) => {
          const props = {
            value: values[name] ?? String(arg.default ?? ''),
            onChange: (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) =>
              setValues({ ...values, [name]: e.target.value }),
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
                  type={arg.type === 'str' ? 'text' : 'number'}
                  step={arg.type === 'int' ? 1 : 'any'}
                />
              )}
            </label>
          )
        })}
        <button disabled={busy} className="primary">
          运行模拟
        </button>
      </form>
      {report.preview && (
        <details open>
          <summary>
            {report.preview.group}　{report.preview.date} · {report.preview.tasks.length} 个模拟任务
          </summary>
          <pre>{JSON.stringify(report.preview, null, 2)}</pre>
        </details>
      )}
    </section>
  )
}
