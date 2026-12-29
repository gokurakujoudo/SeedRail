import { DateRange } from '../date_range'
import { DateControl } from '../date_control'
import { isDate } from '../calendar_values'
import React, { useEffect, useState } from 'react'
import { useSnapshot } from '../desk_client'
import { useHistoryPreview } from './use_history_preview'
import { HistoryComparison } from './history_comparison'
import { copySample, parseSamples } from '../config/review_models'
import { ArrowLeft, ArrowRight, ListChecks } from 'lucide-react'
import { SeedInputs } from './seed_inputs'
import { TemplateSource } from './template_source'
import './seed_form.css'
import { SeedScope } from './seed_scope'
import type { SeedTemplate, SeedSchema, LockedOrigin } from './seed_models'
export { ValueGrid } from './seed_models'

export function SeedForm({
  templates,
  publications = templates,
  source,
  refresh,
  refuse,
  locked,
  prefill,
  busy,
  submit,
  close,
}: {
  templates: SeedTemplate[]
  publications?: SeedTemplate[]
  source?: string
  refresh?: () => void
  refuse?: (message: string, changed: boolean) => void
  locked?: LockedOrigin
  prefill?: { template: string; parameters: Record<string, unknown>; expressions?: Record<string, string> }
  busy: boolean
  submit: (body: Record<string, unknown>) => void | Promise<void>
  close: (message?: string) => void
}) {
  const [name, setName] = useState(locked?.template ?? prefill?.template ?? ''),
    [row, setRow] = useState(() => copySample(locked ? { day: locked.day } : prefill))
  const [range, setRange] = useState(false),
    [end, changeEnd] = useState(''),
    [deadline, setDeadline] = useState('')
  const [savedTime, saveTime] = useState('')
  const [choice, choose] = useState<{ version: string; sequence?: number; names: string[]; changed?: string }>()
  const current = templates.find((t) => t.template === name)
  const activation = current?.version && JSON.stringify([current.version, current.sequence])
  const history = useHistoryPreview({ source, current, publications, locked, busy, submit, close, refresh, refuse })
  const { preview, checking, warning, warn } = history
  const field = React.useRef<HTMLFieldSetElement>(null)
  useEffect(() => {
    if (!warning || busy || checking) return
    const target = /截止|最晚启动|偏移/.test(warning)
      ? '.clockValue'
      : /日期|业务日/.test(warning)
        ? 'input[aria-label="运行日期"]'
        : /参数|身份/.test(warning)
          ? '.seedInputs :is(input, button:not(:disabled))'
          : 'select:not(:disabled)'
    field.current?.querySelector<HTMLElement>(target)?.focus()
  }, [warning, busy, checking])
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
    const version = current?.version,
      sequence = current?.sequence
    if (!data?.enabled || !version || error) return
    // Prune removed names permanently, including when a later activation rolls back.
    choose((prior) => {
      if (!prior) return { version, sequence, names: data.task_names }
      if (prior.version === version && prior.sequence === sequence) return prior
      const changed = prior.version === version ? '同一主线已重新激活，激活序号已更新' : '激活版本已变化'
      const removed = prior.names.filter((name) => !data.task_names.includes(name))
      const message = removed.length ? changed + '。已移除 ' + removed.join('、') : changed
      return {
        version,
        sequence,
        names: prior.names.filter((name) => data.task_names.includes(name)),
        changed: message,
      }
    })
  }, [data, current?.version, current?.sequence, error])
  function change(updated: typeof row) {
    history.edit()
    setRow(updated)
  }
  function selectTasks(update: React.SetStateAction<string[]>) {
    const version = current?.version
    if (!version || checking || busy) return
    history.edit()
    choose((prior) => {
      const selected = typeof update === 'function' ? update(prior?.names ?? names) : update
      // Date ranges exclude continuations, but must not alter the single-day preference.
      const keepSeeder = range && prior?.names.includes('seeder')
      return { version, sequence: current?.sequence, names: keepSeeder ? [...selected, 'seeder'] : selected }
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
      return { query: JSON.stringify(readInputs()), hint: '', source, reject: history.reject }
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
      await history.compare(body)
    } catch (e) {
      warn((e as Error).message)
    }
  }
  if (name && !current) return null
  if (preview)
    return (
      <HistoryComparison
        plan={preview.plan}
        busy={busy}
        range={range}
        deadline={preview.body.deadline}
        rechecked={preview.rechecked}
        submit={history.confirm}
        back={history.adjust}
      />
    )
  return (
    <fieldset ref={field} className="seedForm" disabled={checking || busy} onChange={history.edit}>
      <header className="line seedFormHeader">
        <button type="button" onClick={() => close()}>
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
      {current?.version && (
        <div className="seedProvenance">
          {locked && (
            <span>
              参数取自 {locked.day} 登记 · {locked.official == null ? '主线未记录' : '主线 v' + locked.official}
            </span>
          )}
          <b>
            本次求值用激活主线 v{current.published} · 激活序号 {current.sequence ?? '未记录'}
          </b>
          {range && <small>按组日历逐日登记普通任务，不改接续。</small>}
        </div>
      )}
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
              history.edit()
              setDeadline(value)
              saveTime(text)
            }}
          />
        </div>
        {current?.can_read && current.version && (
          <TemplateSource key={activation} template={current.template} version={current.version} />
        )}
        {current?.version && data?.enabled && !error && (
          <SeedInputs key={current.version} data={data} locked={locked} row={row} change={change} />
        )}
      </div>
      {warning && (
        <p role="alert" className="invalidWindow">
          {warning}
        </p>
      )}
      {!warning && data?.enabled && choice?.changed && (
        <p role="alert" className="invalidWindow">
          {choice.changed}。已保留同名任务的选择，新增任务未勾选。请重新预览。
        </p>
      )}
      {current?.version && data?.enabled && !error ? (
        <SeedScope key={activation} names={names} selected={tasks} choose={selectTasks} graph={graphInputs()} />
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
