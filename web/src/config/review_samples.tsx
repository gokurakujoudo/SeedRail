import { definitionJSON } from '../exit_code_json'
import { CalendarFeedback } from './calendar_feedback'
import { DateControl } from '../date_control'
import React from 'react'
import { Plus, Trash2 } from 'lucide-react'
import { describeStatus, type PairedReport, type CaseInput, copySample, type ReviewSide } from './review_models'
import { RuleRequest } from '../release/scenario_rules'
import { ReleaseTable } from '../release/release_table'
import type { RuleLocation } from '../release/rule_model'
import { LineComparison } from './line_comparison'

export function ScenarioFields({
  row,
  change,
  names = [],
  seed = false,
}: {
  row: CaseInput
  change: (item: CaseInput) => void
  names?: string[]
  seed?: boolean
}) {
  const list = React.useId()
  const edit = (fields: Partial<CaseInput>) => change({ ...row, ...fields })
  return (
    <div className="scenarioForm">
      <div className="prBar">
        {!seed && (
          <label>
            情景标题
            <input
              maxLength={160}
              placeholder="例如 月末收盘"
              value={row.title}
              onChange={(e) => edit({ title: e.target.value })}
            />
          </label>
        )}
        {!seed && <DateControl title="运行日期" value={row.day} onChange={(day) => edit({ day })} />}
      </div>
      <datalist id={list}>
        {names.map((name) => (
          <option key={name}>{name}</option>
        ))}
      </datalist>
      {row.values.map((field, i) => {
        const update = (fields: Partial<typeof field>) =>
          edit({ values: row.values.map((other, j) => (j === i ? { ...field, ...fields } : other)) })
        const n = i + 1
        return (
          <div className="inputGrid" key={i}>
            <input
              list={list}
              aria-label={'参数名 ' + n}
              placeholder="参数名"
              value={field.key}
              onChange={(e) => update({ key: e.target.value })}
            />
            <select aria-label={'输入方式 ' + n} value={field.mode} onChange={(e) => update({ mode: e.target.value })}>
              <option>LCL</option>
              <option>文本</option>
              <option>数值或布尔</option>
            </select>
            <input
              aria-label={'值 ' + n}
              placeholder={field.mode === 'LCL' ? 'f"UK-{as_of_date}"' : '参数值'}
              value={field.value}
              onChange={(e) => update({ value: e.target.value })}
            />
            <button
              aria-label={'删除参数 ' + n}
              className="quiet"
              onClick={() => edit({ values: row.values.filter((_, j) => i !== j) })}
            >
              <Trash2 size={14} />
            </button>
          </div>
        )
      })}
      <div className="prBar">
        <button onClick={() => edit({ values: [...row.values, { key: '', mode: 'LCL', value: '' }] })}>
          <Plus size={14} />
          添加参数
        </button>
        <small>省略时各用自己的默认值 · LCL 可引用 as_of_date · 禁止传密</small>
      </div>
    </div>
  )
}

export function SampleFields({ rows, change }: { rows: CaseInput[]; change: (items: CaseInput[]) => void }) {
  return (
    <div className="sampleRows">
      {rows.map((row, i) => (
        <section key={i}>
          <div className="prBar">
            <b>情景 {i + 1}</b>
            <button onClick={() => change([...rows, row])}>复制情景</button>
            <button onClick={() => change(rows.filter((_, j) => j !== i))}>移除</button>
          </div>
          <label>
            上游缺失时的跳过说明
            <input
              value={row.skip_reason ?? ''}
              maxLength={1200}
              placeholder="留空则不允许跳过"
              onChange={(e) => change(rows.map((old, j) => (j === i ? { ...old, skip_reason: e.target.value } : old)))}
            />
          </label>
          <ScenarioFields row={row} change={(item) => change(rows.map((old, j) => (j === i ? item : old)))} />
        </section>
      ))}
      <button onClick={() => change([...rows, copySample()])}>新增情景</button>
    </div>
  )
}

export function showOutcome(side: ReviewSide) {
  if (side.skipped) return '已跳过 · 上游不可用'
  return side.error
    ? describeStatus(side.error) + (side.parameter ? ' · ' + side.parameter : '')
    : side.enabled
      ? '求值通过'
      : '已禁用，将跳过'
}
function showValue(value: unknown) {
  return definitionJSON(value) ?? '—'
}
export function SampleResult({ report, location }: { report: PairedReport; location?: RuleLocation }) {
  const { before, after, sample } = report
  const a = before.preview,
    b = after.preview
  const names = [
    ...new Set([
      ...Object.keys(a?.parameters ?? {}),
      ...Object.keys(b?.parameters ?? {}),
      ...Object.keys(sample.parameters ?? {}),
      ...Object.keys(sample.expressions ?? {}),
    ]),
  ]
  const ids = [...new Set([...(a?.tasks ?? []), ...(b?.tasks ?? [])].map((t) => String(t.task_id)))]
  const [focus, setFocus] = React.useState('')
  const [compact, setCompact] = React.useState(true)
  const picker = React.useRef<HTMLSelectElement>(null)
  const [returnTo, remember] = React.useState<{ button: HTMLButtonElement; focus: string; compact: boolean }>()
  function jump(task: string, button: HTMLButtonElement) {
    remember({ button, focus, compact })
    setFocus(task)
    setCompact(false)
    picker.current!.focus()
  }
  function goBack() {
    setFocus(returnTo!.focus)
    setCompact(returnTo!.compact)
    const button = returnTo!.button
    if (button.isConnected) button.focus()
    else picker.current!.focus()
    remember(undefined)
  }
  function definitions(side: ReviewSide) {
    return new Map(side.preview?.tasks.map((t) => [String(t.task_id), definitionJSON(t, 2)]))
  }
  const leftTasks = definitions(before),
    rightTasks = definitions(after)
  const displayed = ids.filter(
    (id) => (!focus || focus === id) && (!compact || leftTasks.get(id) !== rightTasks.get(id)),
  )
  return (
    <section className="caseResult">
      {names.length > 0 && (
        <div className="valueGrid">
          <b>参数</b>
          <b>输入</b>
          <b>main</b>
          <b>支线</b>
          {names.map((key) => {
            const left = showValue(a?.parameters[key]),
              right = showValue(b?.parameters[key])
            return (
              <React.Fragment key={key}>
                <code>{key}</code>
                <code>
                  {sample.expressions?.[key] ??
                    (sample.parameters?.[key] === undefined ? '默认' : showValue(sample.parameters[key]))}
                </code>
                <code data-delta={left !== right ? 'old' : ''}>{left}</code>
                <code data-delta={left !== right ? 'new' : ''}>{right}</code>
              </React.Fragment>
            )
          })}
        </div>
      )}
      <div className="caseSides">
        {[before, after].map((side, i) => (
          <div key={i}>
            <b className={side.error ? 'errorText' : ''}>
              {i ? '支线' : 'main'} · {showOutcome(side)}
            </b>
            {side.preview && (
              <small>
                　{side.preview.group} · {side.preview.tasks.length} 个任务
              </small>
            )}
            <CalendarFeedback report={side} />
            {side.skipped && <p>作者说明 · {sample.skip_reason}</p>}
            {!!side.warnings?.length && (
              <details>
                <summary>范围外依赖未验证 · {side.warnings.length}</summary>
                {side.warnings.map((warning, n) => (
                  <p key={n}>
                    #{n + 1} {warning.task} → {warning.target} · {warning.day}
                    {side.warnings!.some(
                      (other, index) =>
                        index !== n &&
                        other.task === warning.task &&
                        other.day === warning.day &&
                        other.target === warning.target,
                    ) && ' · 同一实例，分别计数'}
                  </p>
                ))}
              </details>
            )}
          </div>
        ))}
      </div>
      {location && (
        <RuleRequest query={location}>
          {(result) => (
            <ReleaseTable
              before={result.before}
              after={result.after}
              interpreter={result.interpreter}
              location={location}
              jump={jump}
              unchanged={new Set(ids.filter((id) => leftTasks.get(id) === rightTasks.get(id)))}
            />
          )}
        </RuleRequest>
      )}
      {!!ids.length && (
        <>
          <div className="prBar definitionBar">
            <strong>任务定义</strong>
            {returnTo && location && (
              <button type="button" onClick={goBack}>
                返回放行条件
              </button>
            )}
            <select ref={picker} aria-label="定位任务" value={focus} onChange={(e) => setFocus(e.target.value)}>
              <option value="">全部任务</option>
              {ids.map((id) => (
                <option key={id}>{id}</option>
              ))}
            </select>
            <button aria-pressed={compact} onClick={() => setCompact(!compact)}>
              仅看差异
            </button>
            <small>左 main · 右支线</small>
          </div>
          {!displayed.length && <p className="equalDefinitions">两侧任务定义一致</p>}
          {displayed.map((id) => (
            <section key={id} className="taskComparison">
              <h3>
                {id}
                <small>
                  {!leftTasks.has(id)
                    ? '仅支线'
                    : !rightTasks.has(id)
                      ? '仅 main'
                      : leftTasks.get(id) === rightTasks.get(id)
                        ? '一致'
                        : '已修改'}
                </small>
              </h3>
              <LineComparison compact={compact} original={leftTasks.get(id) ?? ''} source={rightTasks.get(id) ?? ''} />
            </section>
          ))}
        </>
      )}
    </section>
  )
}
