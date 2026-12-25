import React, { useEffect, useState } from 'react'
import { executionTitle, showExecution, openTask, ExecutionFact, TaskKey, showTime, useSnapshot } from './desk_client'
import type { RouteState } from './desk_client'
import { ValueGrid } from './seeders/seed_form'

export function usePinnedRun(runs: ExecutionFact[] | undefined, route: RouteState) {
  const version = route.runVersion || ''
  const [pin, setPin] = useState<{ version: string; id: number }>()
  const id = route.run ? Number(route.run) : pin?.version === version ? pin.id : undefined
  // A Seeder receipt identifies a version, while dispatch evidence identifies an exact attempt.
  const run =
    id != null
      ? runs?.find((entry) => entry.execution_id === id)
      : runs?.filter((entry) => !version || entry.version === Number(version)).at(-1)
  useEffect(() => {
    if (id == null && run) setPin({ version, id: run.execution_id })
  }, [id, version, run])
  return run
}

type SeedPlan = {
  day: string
  official?: number
  origin: number
  status: string
  kind: string
  reason?: string
  group?: string
  items: {
    key: TaskKey
    change?: string
    depends?: unknown
    restricted?: boolean
    version?: number
    not_before?: string
    status: string
  }[]
}
const labels: Record<string, string> = {
  blocked: '目录冲突',
  added: '新增',
  replaced: '换版',
  unchanged: '保持不变',
  waiting_for_stop: '等停止',
  queued: '排队',
  planned: '预计登记',
  existing_seeder: '保留同日 Seeder',
  inactive_group: '模板未激活或已禁用',
  invalid_expression: '当前版本求值失败',
  no_receipt: '未取得本次登记记录',
  registered: '已登记',
  waiting: '等待换版',
  pending: '等待核实',
  skipped: '已跳过',
  rejected: '登记失败',
}
function SeedForecast({ run, source }: { run: ExecutionFact; source: string }) {
  const id = run.execution_id
  const { data, error, isFetching, refetch } = useSnapshot<SeedPlan>(
    'seeders/preview?' + new URLSearchParams({ execution_id: String(id), source }),
    source,
    0,
  )
  return (
    <section className="notice">
      <div className="line">
        <b title={executionTitle(id)}>
          {showExecution(run.execution_number)} · {data?.kind === 'actual' ? '实际登记' : '预计登记'}
        </b>
        <button disabled={isFetching} onClick={() => refetch()}>
          重新查询
        </button>
      </div>
      {error ? (
        <p role="alert">{error.message}</p>
      ) : (
        data && (
          <>
            <p>
              目标业务日 <strong>{data.day}</strong> · 来源 v{data.origin} {data.official ? ' → v' + data.official : ''}
            </p>
            <p>
              {data.group} {labels[data.status]} {labels[data.reason ?? '']}
            </p>
            {data.kind === 'forecast' && <small>按当前激活版本估算，执行时重新读取。</small>}
            {data.items.map((t) => (
              <div key={t.key.task_instance_id}>
                <div className="line">
                  {data.kind === 'actual' && t.version != null ? (
                    <button onClick={() => openTask(t.key, source, {}, undefined, t.version)}>
                      {t.key.task_instance_id}
                    </button>
                  ) : (
                    <b>{t.key.task_instance_id}</b>
                  )}
                  <small>
                    {t.version != null ? 'v' + t.version : showTime(t.not_before || '')} · {labels[t.change ?? '']}{' '}
                    {labels[t.status] ?? t.status}
                  </small>
                </div>
                {t.restricted && <small>存在受限依赖</small>}
                {!!t.depends && (
                  <details>
                    <summary>依赖条件</summary>
                    <pre style={{ whiteSpace: 'pre-wrap' }}>{JSON.stringify(t.depends, null, 2)}</pre>
                  </details>
                )}
              </div>
            ))}
          </>
        )
      )}
    </section>
  )
}
export function TaskDefinition({ run, source }: { run: ExecutionFact; source: string }) {
  const d = run.definition
  const [preview, setPreview] = useState(0)
  if (!d) return <small>仅提供执行摘要</small>
  const { parameters, task_id, argv, template, group, version, not_before, deadline, scope, submission, ...settings } =
    d
  return (
    <>
      <details>
        <summary title={executionTitle(run.execution_id)}>
          任务定义与参数 · {showExecution(run.execution_number)} · {task_id}
        </summary>
        <p>
          {template} / {group} · {version === 'offline' ? '离线导入' : version}
        </p>
        <ValueGrid values={parameters} />
        {argv && (
          <pre style={{ whiteSpace: 'pre-wrap', overflowWrap: 'anywhere' }}>{JSON.stringify(argv, null, 2)}</pre>
        )}
        <ValueGrid
          values={{
            最早: showTime(not_before),
            截止: showTime(deadline),
            ...settings,
            expected_exit_codes: d.expected_exit_codes?.length ? d.expected_exit_codes : '时限内正常退出即成功',
          }}
        />
      </details>
      {run.restricted && <p>存在受限证据</p>}
      {task_id === 'seeder' && !submission?.startsWith('desk.') && <p>离线导入，无接续回执</p>}
      {task_id === 'seeder' &&
        submission?.startsWith('desk.') &&
        (preview === run.execution_id ? (
          <SeedForecast run={run} source={source} />
        ) : (
          <button onClick={() => setPreview(run.execution_id)}>预览 Seed 目标与任务</button>
        ))}
    </>
  )
}
