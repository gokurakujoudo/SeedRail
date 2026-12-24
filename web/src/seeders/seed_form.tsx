import React, { useState } from 'react'
import { useSnapshot } from '../desk_client'
import { copySample, parseSamples } from '../config/review_models'
import { ScenarioFields } from '../config/review_samples'
export type SeedTemplate = {
  template: string
  head: string
  official: number
  can_run: boolean
  can_read: boolean
  published: number | null
  version: string | null
}
export type SeederInstance = { state: string; version: number; execution: number; current: boolean }
export type SeedRun = {
  version: string
  day: string
  group: string
  official: number
  created: string
  actor: string | null
  target: string
  include: boolean
  reason: string
  count: number
  status: string
  instance: SeederInstance | null
  seeder: Record<string, unknown>
}
export type SeedSeries = {
  series: string
  template: string
  parameters: Record<string, unknown>
  link: SeedRun | null
  status: string
  history: SeedRun[]
}
type SeedSchema = {
  enabled: boolean
  parameters: Record<string, { type: string; display_title: string; default: unknown }>
}
export function ValueGrid({ values }: { values: Record<string, unknown> }) {
  return (
    <dl className="seedValues">
      {Object.entries(values).map(([key, value]) => (
        <div key={key}>
          <dt>{key}</dt>
          <dd>{typeof value === 'string' ? value : JSON.stringify(value)}</dd>
        </div>
      ))}
    </dl>
  )
}

export function SeedForm({
  templates,
  locked,
  prefill,
  busy,
  submit,
  close,
}: {
  templates: SeedTemplate[]
  locked?: SeedSeries
  prefill?: { template: string; parameters: Record<string, unknown> }
  busy: boolean
  submit: (body: Record<string, unknown>) => void
  close: () => void
}) {
  const [name, setName] = useState(locked?.template ?? prefill?.template ?? ''),
    [include, toggle] = useState(!locked),
    [row, change] = useState(copySample({ parameters: prefill?.parameters })),
    [warning, warn] = useState('')
  const current = templates.find((t) => t.template === name)
  const { data, error } = useSnapshot<SeedSchema>(
    'seeders/fields?' + new URLSearchParams({ template: name, version: current?.version ?? '' }),
    undefined,
    0,
    !!current?.version,
  )
  return (
    <>
      <header className="line">
        <h2>{locked ? '指定日期重跑' : '手工 Seed'}</h2>
        <button onClick={close}>返回</button>
      </header>
      <label>
        Task Group Template
        <select
          value={name}
          disabled={!!locked || busy}
          onChange={(e) => {
            setName(e.target.value)
            change(copySample())
          }}
        >
          <option value="">选择已激活模板</option>
          {templates.map((t) => (
            <option key={t.template} value={t.template} disabled={!t.version}>
              {t.template} · {t.published ? 'v' + t.published : '未激活'}
            </option>
          ))}
        </select>
      </label>
      {current?.version &&
        (data?.enabled ? (
          <SeedInputs key={current.version} data={data} locked={locked} row={row} change={change} />
        ) : (
          <p>{error?.message ?? (data ? '模板已禁用' : '正在读取参数…')}</p>
        ))}
      <label className="line">
        <input type="checkbox" checked={include} onChange={(e) => toggle(e.target.checked)} />
        同时生成该业务日的下一日 Seeder
      </label>
      <small>只在同组同日已有 Seeder 时询问覆盖。其他日期的接续保持不变。</small>
      {warning && <p role="alert">{warning}</p>}
      <button
        disabled={busy || !current?.version || !data?.enabled}
        className="primary"
        onClick={() => {
          try {
            const input = parseSamples([row])[0]
            warn('')
            submit({
              ...input,
              series: locked?.series,
              parameters: locked?.parameters ?? input.parameters,
              request_id: crypto.randomUUID(),
              template: name,
              version: current?.version,
              include,
            })
          } catch (e) {
            warn((e as Error).message)
          }
        }}
      >
        执行 Seed
      </button>
    </>
  )
}

function SeedInputs({
  data,
  locked,
  row,
  change,
}: {
  data: SeedSchema
  locked?: SeedSeries
  row: ReturnType<typeof copySample>
  change: (input: ReturnType<typeof copySample>) => void
}) {
  if (locked)
    return (
      <>
        <ValueGrid values={locked.parameters} />
        <label>
          运行日期
          <input type="date" value={row.day} onChange={(e) => change({ ...row, day: e.target.value })} />
        </label>
      </>
    )
  return (
    <>
      <ValueGrid
        values={Object.fromEntries(
          Object.entries(data.parameters).map(([key, v]) => [
            key,
            v.display_title + ' · ' + v.type + ' · ' + (v.default == null ? '必填' : '默认 ' + String(v.default)),
          ]),
        )}
      />
      <ScenarioFields seed row={row} change={change} names={Object.keys(data.parameters)} />
    </>
  )
}
