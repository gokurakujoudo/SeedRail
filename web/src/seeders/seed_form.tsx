import { DateRange } from '../date_range'
import { DateControl } from '../date_control'
import { isDate } from '../calendar_values'
import React, { useContext, useState } from 'react'
import { sendRequest, SessionContext, useSnapshot } from '../desk_client'
import { HistoryComparison, type HistoryPlan } from './history_comparison'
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
  batch?: string
  deadline?: string
  rejection?: string
  actions?: {
    task: string
    version: number | null
    choice: string
    target: number
    execution: number | null
    worker: string | null
  }[]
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
  const session = useContext(SessionContext)
  const [range, setRange] = useState(false),
    [end, changeEnd] = useState(''),
    [deadline, setDeadline] = useState('')
  const [savedTime, saveTime] = useState('')
  const [preview, setPreview] = useState<{ plan: HistoryPlan; body: Record<string, unknown> }>()
  const [checking, check] = useState(false)
  const current = templates.find((t) => t.template === name)
  const { data, error } = useSnapshot<SeedSchema>(
    'seeders/fields?' + new URLSearchParams({ template: name, version: current?.version ?? '' }),
    undefined,
    0,
    !!current?.version,
  )
  if (preview)
    return (
      <HistoryComparison
        plan={preview.plan}
        busy={busy}
        submit={(selected) => submit({ ...preview.body, selected, confirmation: preview.plan.confirmation })}
        back={() => setPreview(undefined)}
      />
    )
  return (
    <>
      <header className="line">
        <h2>{locked ? '指定日期重跑' : '手工 Seed'}</h2>
        <button onClick={close}>返回</button>
      </header>
      <fieldset disabled={checking || busy} style={{ display: 'contents' }}>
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
        <div className="historyChoice">
          <label>
            登记范围
            <select
              disabled={checking || busy}
              value={range ? 'range' : 'day'}
              onChange={(e) => setRange(e.target.value === 'range')}
            >
              <option value="day">单个业务日</option>
              <option value="range">历史日期段</option>
            </select>
          </label>
          {range ? (
            <DateRange
              start={row.day}
              end={end}
              startLabel="运行日期"
              endLabel="截至业务日"
              onChange={({ start, end }) => {
                change({ ...row, day: start })
                changeEnd(end)
              }}
            />
          ) : (
            <DateControl title="运行日期" value={row.day} onChange={(day) => change({ ...row, day })} required />
          )}
          <DateControl
            time
            title="统一最晚启动时间（选填）"
            value={savedTime}
            onChange={(value, text) => {
              setDeadline(value)
              saveTime(text)
            }}
          />
        </div>
        {range ? (
          <small>从运行日期起按组日历选择业务日。整段只补普通任务，单日入口可恢复接续。</small>
        ) : (
          <label className="line">
            <input type="checkbox" checked={include} onChange={(e) => toggle(e.target.checked)} />
            同时生成该业务日的下一日 Seeder
          </label>
        )}
        <small>最晚启动按本机时区填写，不改变任务运行时长上限。</small>
      </fieldset>
      {warning && <p role="alert">{warning}</p>}
      <button
        disabled={checking || busy || !current?.version || !data?.enabled}
        className="primary"
        onClick={async () => {
          try {
            const input = parseSamples([row])[0]
            warn('')
            const body = {
              ...input,
              series: locked?.series,
              parameters: locked?.parameters ?? input.parameters,
              request_id: crypto.randomUUID(),
              template: name,
              version: current?.version,
              include: !range && include,
            }
            if (deadline === 'invalid') throw Error('请确认本地时间和 UTC 偏移。')
            if (range && (!isDate(end) || end < input.day)) throw Error('请选择不早于运行日期的截至业务日。')
            const selection = {
              ...body,
              end: range ? end : undefined,
              deadline: deadline ? new Date(deadline).toISOString() : undefined,
            }
            check(true)
            const plan = await sendRequest<HistoryPlan>('seeders/history', session, selection)
            setPreview({ plan, body: selection })
          } catch (e) {
            warn((e as Error).message)
          } finally {
            check(false)
          }
        }}
      >
        {checking ? '正在核对…' : '预览补登记'}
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
  if (locked) return <ValueGrid values={locked.parameters} />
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
