import React, { useState } from 'react'
import { PreviewReport, PreviewSample } from './config_client'

export function PreviewPanel({
  report,
  simulateGroup,
  busy,
}: {
  report: PreviewReport
  simulateGroup: (path: string, day: string, parameters: Record<string, unknown>) => void
  busy: boolean
}) {
  const groups = Object.entries(report.groups)
  const [chosen, chooseGroup] = useState('')
  const active = report.groups[chosen] ? chosen : report.missing?.[0] || groups[0]?.[0]
  const group = report.groups[active]
  const [day, setDay] = useState('')
  const [values, setValues] = useState<Record<string, string>>({})
  const proof: Record<string, PreviewSample> = report.evidence || {}
  return (
    <section className="configPreview">
      <h3>
        模拟预览 <small>仅验证所列样例，不生成任务</small>
      </h3>
      <div className="sampleList">
        {groups.map(([id, item]) => (
          <button
            key={id}
            disabled={busy}
            aria-pressed={active === id}
            onClick={() => {
              chooseGroup(id)
              setValues({})
            }}
          >
            {id} ·{' '}
            {!item.enabled
              ? '已禁用，将跳过'
              : proof[item.path]
                ? '已通过'
                : report.affected.includes(id)
                  ? '待验证'
                  : '未变更'}
          </button>
        ))}
      </div>
      {Object.entries(proof).map(([file, sample]) => (
        <p key={file}>
          {file}　{sample.day}　{JSON.stringify(sample.parameters)}
        </p>
      ))}
      {group?.enabled && (
        <form
          className="sampleForm"
          onSubmit={(event) => {
            event.preventDefault()
            const params = Object.fromEntries(
              Object.entries(group.parameters).map(([name, arg]) => {
                const text = values[name] ?? String(arg.default ?? '')
                return [name, arg.type === 'str' ? text : arg.type === 'bool' ? text === 'true' : Number(text)]
              }),
            )
            chooseGroup(active)
            simulateGroup(group.path, day, params)
          }}
        >
          <label>
            模拟业务日
            <input type="date" required value={day} onChange={(e) => setDay(e.target.value)} />
          </label>
          {Object.entries(group.parameters).map(([name, arg]) => {
            const props = {
              value: values[name] ?? String(arg.default ?? ''),
              onChange: (event: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) =>
                setValues({ ...values, [name]: event.target.value }),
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
      )}
      {group?.enabled && report.preview && (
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
