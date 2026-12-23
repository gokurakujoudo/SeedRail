import React from 'react'
import { describeStatus, type PairedReport, type CaseInput, copySample, type ReviewSide } from './review_models'

export function SampleFields({
  rows,
  change,
  select = false,
}: {
  rows: CaseInput[]
  change: (items: CaseInput[]) => void
  select?: boolean
}) {
  return (
    <div className="sampleRows">
      <p>
        只传显式参数。留空对象 <code>{'{}'}</code> 可比较两版各自的默认值。禁止填写凭据。
      </p>
      {rows.map((row, i) => {
        const edit = (fields: Partial<CaseInput>) => change(rows.map((r, j) => (i === j ? { ...r, ...fields } : r)))
        return (
          <div key={i} className="caseRow">
            {select && (
              <input
                aria-label={'选中样例 ' + (i + 1)}
                type="checkbox"
                checked={row.selected}
                onChange={(e) => edit({ selected: e.target.checked })}
              />
            )}
            <label>
              业务日 {i + 1}
              <input type="date" value={row.day} onChange={(e) => edit({ day: e.target.value })} />
            </label>
            <label>
              显式参数 {i + 1}
              <input
                value={row.text}
                placeholder='{"portfolio":"A"}'
                onChange={(e) => edit({ text: e.target.value })}
              />
            </label>
            <button onClick={() => change([...rows, { ...row, selected: true }])}>复制样例</button>
            <button onClick={() => change(rows.filter((_, j) => i !== j))}>移除</button>
          </div>
        )
      })}
      <button onClick={() => change([...rows, copySample()])}>新增样例</button>
    </div>
  )
}

function renderValue(value: unknown) {
  return JSON.stringify(value, null, 2) ?? '—'
}
function compareTasks(before: ReviewSide, after: ReviewSide) {
  const differences: { label: string; left: unknown; right: unknown }[] = []
  function compareFields(label: string, a: Record<string, unknown> = {}, b: Record<string, unknown> = {}) {
    for (const key of new Set([...Object.keys(a), ...Object.keys(b)])) {
      if (renderValue(a[key]) !== renderValue(b[key]))
        differences.push({ label: label + ' · ' + key, left: a[key], right: b[key] })
    }
  }
  compareFields(
    '模板组',
    { enabled: before.enabled, group: before.preview?.group },
    { enabled: after.enabled, group: after.preview?.group },
  )
  compareFields('参数定义', before.parameters, after.parameters)
  compareFields('实际参数', before.preview?.parameters, after.preview?.parameters)
  const a = before.preview?.tasks ?? [],
    b = after.preview?.tasks ?? []
  for (const id of new Set([...a, ...b].map((t) => String(t.task_id)))) {
    const left = a.find((t) => t.task_id === id),
      right = b.find((t) => t.task_id === id)
    if (left && right) compareFields(id, left, right)
    else differences.push({ label: id + (left ? ' · 移除' : ' · 新增'), left, right })
  }
  const keys = (side: typeof a) => side.map((t) => JSON.stringify(t.key))
  const old = keys(a),
    next = keys(b)
  compareFields(
    '实例键',
    { 移除: old.filter((k) => !next.includes(k)), 新增: [] },
    { 移除: [], 新增: next.filter((k) => !old.includes(k)) },
  )
  return differences
}

export function SampleResult({ report }: { report: PairedReport }) {
  const { before, after, sample } = report
  const differences = compareTasks(before, after)
  return (
    <div className="caseResult">
      <strong>
        {sample.day ?? '停用检查'} · {JSON.stringify(sample.parameters ?? {})}
      </strong>
      <div className="caseSides">
        {[before, after].map((side, i) => (
          <div key={i}>
            <b>
              {i ? '支线' : 'main'} ·{' '}
              {side.error ? describeStatus(side.error) : side.enabled ? '通过' : '已禁用，将跳过'}
            </b>
            {side.preview && (
              <p>
                {side.preview.group} · {side.preview.tasks.length} 个任务 · {JSON.stringify(side.preview.parameters)}
              </p>
            )}
            {side.warnings?.map((warning, n) => (
              <p key={n} className="reviewWarning">
                范围外依赖未验证 · {warning.task} → {warning.target} · {warning.day}
              </p>
            ))}
            <details>
              <summary>参数与任务定义</summary>
              <pre>{renderValue(side)}</pre>
            </details>
          </div>
        ))}
      </div>
      {before.error || after.error ? (
        <p className="reviewWarning">此样例无法完整比较两侧。</p>
      ) : differences.length ? (
        <div className="reviewDiff">
          <table>
            <thead>
              <tr>
                <th>变化字段</th>
                <th>main</th>
                <th>支线</th>
              </tr>
            </thead>
            <tbody>
              {differences.map((row) => (
                <tr key={row.label}>
                  <th>{row.label}</th>
                  <td>
                    <pre>{renderValue(row.left)}</pre>
                  </td>
                  <td>
                    <pre>{renderValue(row.right)}</pre>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <small>参数与任务字段一致</small>
      )}
    </div>
  )
}
