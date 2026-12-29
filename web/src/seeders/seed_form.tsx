import { DateRange } from '../date_range'
import { DateControl } from '../date_control'
import { isDate } from '../calendar_values'
import React, { useContext, useState } from 'react'
import { sendRequest, SessionContext, useSnapshot } from '../desk_client'
import { HistoryComparison, type HistoryPlan } from './history_comparison'
import { copySample, parseSamples } from '../config/review_models'
import { ScenarioFields } from '../config/review_samples'
import { SeedScope, type CalendarSource } from './seed_scope'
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
  origin: string
  runtime_source: string
  parameter_literals: Record<string, string>
  parameters: Record<string, unknown>
  omitted: string[]
  calendar_sources: CalendarSource[]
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
  group: string
  series: string
  template: string
  parameters: Record<string, unknown>
  link: SeedRun | null
  status: string
  history: SeedRun[]
}
type SeedSchema = {
  enabled: boolean
  task_names: string[]
  identity_parameters: string[]
  parameters: Record<string, { type: string; display_title: string; default: unknown; default_literal?: string }>
}
export type LockedOrigin = Pick<SeedSeries, 'series' | 'template' | 'group' | 'parameters'> & {
  origin: string
  day: string
}
export function displayBindings(run: SeedRun) {
  return Object.fromEntries(
    Object.entries(run.parameters).map(([key, value]) => [
      key,
      typeof value === 'string' ? value : (run.parameter_literals?.[key] ?? value),
    ]),
  )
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
  locked?: LockedOrigin
  prefill?: { template: string; parameters: Record<string, unknown>; expressions?: Record<string, string> }
  busy: boolean
  submit: (body: Record<string, unknown>) => void
  close: () => void
}) {
  const [name, setName] = useState(locked?.template ?? prefill?.template ?? ''),
    [row, change] = useState(copySample(prefill)),
    [warning, warn] = useState('')
  const session = useContext(SessionContext)
  const [range, setRange] = useState(false),
    [end, changeEnd] = useState(''),
    [deadline, setDeadline] = useState('')
  const [savedTime, saveTime] = useState('')
  const [preview, setPreview] = useState<{ plan: HistoryPlan; body: Record<string, unknown> }>()
  const [checking, check] = useState(false)
  const [choice, choose] = useState<{ version?: string; names: string[] }>()
  const current = templates.find((t) => t.template === name)
  const { data, error } = useSnapshot<SeedSchema>(
    'seeders/fields?' + new URLSearchParams({ template: name, version: current?.version ?? '' }),
    undefined,
    0,
    !!current?.version,
  )
  const names = (data?.task_names ?? []).filter((n) => !range || n !== 'seeder')
  const tasks = choice && choice.version === current?.version ? names.filter((n) => choice.names.includes(n)) : names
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
              choose(undefined)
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
              onChange={(e) => {
                setRange(e.target.value === 'range')
                choose(undefined)
              }}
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
        {range && <small>从运行日期起按组日历选择业务日。整段只补普通任务，单日入口可恢复接续。</small>}
        <small>最晚启动按本机时区填写，不改变任务运行时长上限。</small>
        {!!data?.enabled && (
          <SeedScope
            names={names}
            selected={tasks}
            choose={(names) => choose({ version: current?.version ?? undefined, names })}
          />
        )}
      </fieldset>
      {warning && <p role="alert">{warning}</p>}
      <button
        disabled={checking || busy || !current?.version || !data?.enabled || !tasks.length}
        className="primary"
        onClick={async () => {
          try {
            const input = parseSamples([row])[0]
            warn('')
            const body = {
              ...(locked ? { day: input.day, series: locked.series, origin: locked.origin } : input),
              request_id: crypto.randomUUID(),
              template: name,
              version: current?.version,
              task_names: tasks,
              include: tasks.includes('seeder'),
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
  locked?: LockedOrigin
  row: ReturnType<typeof copySample>
  change: (input: ReturnType<typeof copySample>) => void
}) {
  if (locked)
    return (
      <>
        <small>
          {locked.group} · 使用 {locked.day} 的登记参数，身份和运行参数均已锁定。
        </small>
        <ValueGrid values={locked.parameters} />
      </>
    )
  return (
    <>
      <ValueGrid
        values={Object.fromEntries(
          Object.entries(data.parameters).map(([key, v]) => [
            key,
            v.display_title +
              ' · ' +
              v.type +
              (data.identity_parameters.includes(key) ? ' · 身份参数' : ' · 运行参数') +
              ' · ' +
              (v.default == null ? '必填' : '默认 ' + (v.default_literal ?? String(v.default))),
          ]),
        )}
      />
      <small>只改运行参数仍属于同一编排。新参数仅随本次实际登记的 Seeder 继续传递。</small>
      <ScenarioFields seed row={row} change={change} names={Object.keys(data.parameters)} />
    </>
  )
}
