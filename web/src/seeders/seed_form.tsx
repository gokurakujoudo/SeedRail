import { DateRange } from '../date_range'
import { DateControl } from '../date_control'
import { isDate } from '../calendar_values'
import React, { useContext, useEffect, useState } from 'react'
import { sendRequest, SessionContext, useSnapshot } from '../desk_client'
import { HistoryComparison, type HistoryPlan } from './history_comparison'
import { copySample, parseSamples } from '../config/review_models'
import { ArrowLeft, ArrowRight, ListChecks } from 'lucide-react'
import { SeedInputs } from './seed_inputs'
import './seed_form.css'
import { SeedScope } from './seed_scope'
import type { SeedTemplate, SeedSchema, LockedOrigin } from './seed_models'
export { ValueGrid } from './seed_models'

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
    [row, change] = useState(() => copySample(locked ? { day: locked.day } : prefill)),
    [warning, warn] = useState('')
  const session = useContext(SessionContext)
  const [range, setRange] = useState(false),
    [end, changeEnd] = useState(''),
    [deadline, setDeadline] = useState('')
  const [savedTime, saveTime] = useState('')
  const [preview, setPreview] = useState<{ plan: HistoryPlan; body: Record<string, unknown> }>()
  const [checking, check] = useState(false)
  const [choice, choose] = useState<{ version: string; names: string[]; changed: boolean }>()
  const current = templates.find((t) => t.template === name)
  const { data, error, refetch } = useSnapshot<SeedSchema>(
    'seeders/fields?' +
      new URLSearchParams({
        template: name,
        version: current?.version ?? '',
        ...(locked ? { names_only: 'true' } : {}),
      }),
    undefined,
    0,
    !!current?.version,
  )
  const names = (data?.task_names ?? []).filter((n) => !range || n !== 'seeder')
  const tasks = choice ? names.filter((n) => choice.names.includes(n)) : names
  useEffect(() => {
    // A user may still see other folders after losing execution rights for this template.
    if (name && !current) close()
  }, [name, current, close])
  useEffect(() => {
    const version = current?.version
    if (!data?.enabled || !version || error) return
    // Prune removed names permanently, including when a later activation rolls back.
    choose((prior) => {
      if (!prior) return { version, names: data.task_names, changed: false }
      if (prior.version === version) return prior
      return { version, names: prior.names.filter((name) => data.task_names.includes(name)), changed: true }
    })
  }, [data, current?.version, error])
  useEffect(() => {
    if (preview && preview.body.version !== current?.version) setPreview(undefined)
  }, [preview, current?.version])
  function selectTasks(update: React.SetStateAction<string[]>) {
    const version = current?.version
    if (!version) return
    choose((prior) => {
      const selected = typeof update === 'function' ? update(prior?.names ?? names) : update
      // Date ranges exclude continuations, but must not alter the single-day preference.
      const keepSeeder = range && prior?.names.includes('seeder')
      return { version, names: keepSeeder ? [...selected, 'seeder'] : selected, changed: false }
    })
  }
  function readInputs() {
    const input = parseSamples([row])[0]
    return {
      ...(locked ? { day: input.day, series: locked.series, origin: locked.origin } : input),
      template: name,
      version: current?.version,
    }
  }
  function graphInputs() {
    if (range) return
    if (!isDate(row.day)) return { hint: '选择运行日期后显示依赖图' }
    if (!locked && data) {
      const missing = Object.keys(data.parameters).filter(
        (key) => data.parameters[key].default == null && !row.values.some((f) => f.key.trim() === key),
      )
      if (missing.length) return { hint: '填写必填参数后显示依赖图 · ' + missing.join('、') }
    }
    try {
      return { query: JSON.stringify(readInputs()), hint: '' }
    } catch {
      return { hint: '补全参数后显示依赖图' }
    }
  }
  async function compare() {
    try {
      const input = readInputs()
      warn('')
      if (deadline === 'invalid') throw Error('请确认本地时间和 UTC 偏移。')
      if (range && (!isDate(end) || end < input.day)) throw Error('请选择不早于运行日期的截至业务日。')
      const body = {
        ...input,
        request_id: crypto.randomUUID(),
        task_names: tasks,
        include: tasks.includes('seeder'),
        end: range ? end : undefined,
        deadline: deadline ? new Date(deadline).toISOString() : undefined,
      }
      check(true)
      const plan = await sendRequest<HistoryPlan>('seeders/history', session, body)
      setPreview({ plan, body })
    } catch (e) {
      warn((e as Error).message)
    } finally {
      check(false)
    }
  }
  if (name && !current) return null
  if (preview && preview.body.version === current?.version)
    return (
      <HistoryComparison
        plan={preview.plan}
        busy={busy}
        submit={(selected) => submit({ ...preview.body, selected, confirmation: preview.plan.confirmation })}
        back={() => setPreview(undefined)}
      />
    )
  return (
    <fieldset className="seedForm" disabled={checking || busy} onChange={() => warn('')}>
      <header className="line seedFormHeader">
        <button type="button" onClick={close}>
          <ArrowLeft size={15} />
          返回
        </button>
        <h2>{locked ? '指定日期重跑' : '手工 Seed'}</h2>
        {locked && <b>{locked.group}</b>}
        <button
          type="button"
          disabled={!current?.version || !data?.enabled || !!error || !tasks.length || checking || busy}
          className="primary"
          onClick={compare}
        >
          {checking ? '正在核对…' : '预览补登记'}
          <ArrowRight size={15} />
        </button>
      </header>
      <div className="seedSettings">
        <div className="seedControls">
          <label>
            任务组模板
            <select
              aria-label="任务组模板 · Task Group Template"
              value={name}
              disabled={!!locked || busy}
              onChange={(e) => {
                setName(e.target.value)
                choose(undefined)
                change(copySample({ day: row.day }))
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
          <label>
            登记范围
            <select value={range ? 'range' : 'day'} onChange={(e) => setRange(e.target.value === 'range')}>
              <option value="day">单个业务日</option>
              <option value="range">历史日期段</option>
            </select>
          </label>
          {range ? (
            <div className="dateControl">
              <span>起止业务日（含首尾）</span>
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
            </div>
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
        {current?.version && data?.enabled && !error && (
          <SeedInputs key={current.version} data={data} locked={locked} row={row} change={change} />
        )}
      </div>
      {warning && (
        <p role="alert" className="invalidWindow">
          {warning}
        </p>
      )}
      {data?.enabled && choice?.changed && (
        <p role="alert" className="invalidWindow">
          激活版本已变化。已保留同名任务的选择，新增任务未勾选。请核对参数和登记范围。
        </p>
      )}
      {current?.version && data?.enabled && !error ? (
        <SeedScope names={names} selected={tasks} choose={selectTasks} graph={graphInputs()} />
      ) : (
        <div className="seedEmpty">
          <ListChecks size={25} />
          <p>
            {!current?.version
              ? '选择已激活的模板，查看可登记的任务。'
              : (error?.message ?? (data ? '模板已禁用' : '正在读取任务…'))}
          </p>
          {error && (
            <button type="button" onClick={() => refetch()}>
              重新加载
            </button>
          )}
        </div>
      )}
    </fieldset>
  )
}
