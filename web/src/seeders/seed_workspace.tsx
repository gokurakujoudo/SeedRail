import React, { useContext, useEffect, useState } from 'react'
import { CalendarPlus, Sprout } from 'lucide-react'
import {
  SessionContext,
  changeView,
  sendRequest,
  useSnapshot,
  readRoute,
  showTime,
  type ExecutionFact,
} from '../desk_client'
import type { ConnectionIssue } from '../desk_access'
import { SeedForm } from './seed_form'
import { useRegistrationRefresh } from './use_history_preview'
import {
  ValueGrid,
  currentBindings,
  displayBindings,
  matchesOrigin,
  showValues,
  type SeedTemplate,
  type SeedSeries,
  type LockedOrigin,
} from './seed_models'
import { SeedHistory, labels } from './seed_history'
import './seed_styles.css'

type SeedResult = {
  batch?: string
  status: string
  series: string
}

type SeedJournal = { templates: SeedTemplate[]; groups: SeedSeries[]; source: string }

type SeedExecution = ExecutionFact & {
  key: { as_of_date: string }
  parameter_literals?: Record<string, string>
}

export function SeedWorkspace() {
  const session = useContext(SessionContext)
  const { data, error, refetch, dataUpdatedAt } = useSnapshot<SeedJournal>('seeders')
  useRegistrationRefresh(data?.source, refetch)
  const [blocked, block] = useState('')
  const [revoked, setRevoked] = useState(false)
  const status = (error as (Error & { status?: number }) | null)?.status
  const transient = status === 0 || (status !== undefined && status >= 500)
  useEffect(() => {
    // A subsequent network failure cannot restore data withheld after a denial.
    if (!error || !transient) setRevoked(!!error)
  }, [error, transient])
  if (!data || (error && (revoked || !transient))) return <p role="status">{error?.message ?? '正在读取编排…'}</p>
  const scope = JSON.stringify([data.source, session.principal, session.tab, session.rights, session.folders])
  if (blocked)
    return (
      <p role="status">
        {blocked}{' '}
        <button
          onClick={async () => {
            const result = await refetch()
            if (result.data && !result.error) block('')
          }}
        >
          重新读取列表
        </button>
      </p>
    )
  return (
    <SeedDesk
      key={scope}
      data={data}
      error={error}
      refetch={refetch}
      last={showTime(new Date(dataUpdatedAt).toISOString())}
      refuse={(message, changed) => {
        block(message)
        session.access?.invalidate(message, changed)
      }}
    />
  )
}

function SeedDesk({
  data,
  error,
  refetch,
  last,
  refuse,
}: {
  data: SeedJournal
  error: Error | null
  refetch: () => Promise<unknown>
  last: string
  refuse: (message: string, changed: boolean) => void
}) {
  const session = useContext(SessionContext)
  const [target] = useState(readRoute)
  const [request, identify] = useState('')
  const [origin, lock] = useState<LockedOrigin>()
  const [choice, choose] = useState(''),
    [batch, track] = useState(''),
    [mode, setMode] = useState(
      /^[1-9]\d*$/.test(target.execution) && target.source && target.template ? 'linked' : 'info',
    ),
    [notice, report] = useState(''),
    [busy, setBusy] = useState(false)
  const { groups, templates } = data
  const linked = mode === 'linked'
  const record = useSnapshot<SeedExecution>('executions/' + target.execution, target.source, 0, linked)
  const definition = !record.error && linked && data.source === target.source ? record.data?.definition : undefined
  const match = definition?.template === target.template && definition?.group === target.group ? definition : undefined
  const linkedOrigin = match?.submission?.startsWith('desk.')
    ? groups
        .filter((g) => g.template === match.template && g.group === match.group)
        .flatMap((g) => g.history)
        .find(
          (run) =>
            run.runtime_source === target.source &&
            run.day === record.data?.key?.as_of_date &&
            run.version === match.version &&
            'desk.' + run.origin === match.submission,
        )
    : undefined
  const selected = linked
    ? linkedOrigin && groups.find((g) => g.history.includes(linkedOrigin))
    : (groups.find((g) => g.series === choice) ?? (!batch ? groups[0] : undefined))
  const canRun = templates.some((t) => t.can_run)
  const literals = record.data?.parameter_literals ?? {}
  const prefill =
    match?.version === 'offline' &&
    !match.submission &&
    templates.some((t) => t.template === match.template && t.can_run) &&
    Object.entries(match.parameters).every(([k, v]) => typeof v !== 'number' || Object.hasOwn(literals, k))
      ? {
          template: match.template,
          parameters: Object.fromEntries(Object.entries(match.parameters).filter(([, v]) => typeof v !== 'number')),
          expressions: literals,
        }
      : undefined
  const source = templates.find((t) => t.template === selected?.template)
  const editing = mode === 'new' || mode === 'rerun' || !!prefill
  const show = (page: string) => {
    if (page !== 'rerun') lock(undefined)
    setMode(page)
    report('')
    identify('')
  }
  const expired = mode === 'rerun' && (!source?.can_run || !matchesOrigin(origin, selected, data.source))
  useEffect(() => {
    if (expired) {
      show('info')
      report('来源记录或权限已变化，请重新选择来源。')
    }
  }, [expired])
  async function perform(body: Record<string, unknown>) {
    setBusy(true)
    const number = String(body.request_id)
    try {
      const result = await sendRequest<SeedResult>('seeders/history', session, body)
      choose(result.series)
      track(result.batch ?? '')
      show('info')
      identify(number)
      report(result.batch ? '补登记请求 · ' + result.batch.slice(0, 12) : labels[result.status])
      void refetch()
    } catch (error) {
      if (session.lifetime?.aborted) return
      const { status, code } = error as ConnectionIssue
      const conflict = code === 'request_changed'
      if (!conflict && code !== 'invalid_seed_receipt' && status !== 0 && !(status && status >= 500)) throw error
      show('info')
      identify(number)
      report(conflict ? '原请求号已用于不同内容，请先核对原请求。' : '登记结果待核实，请按原请求号查询。')
    } finally {
      setBusy(false)
    }
  }
  return (
    <section className={'seedDesk' + (editing ? ' seedEditing' : '')}>
      <aside hidden={editing}>
        <header className="line">
          <h3>编排组 · {groups.length}</h3>
          {canRun && (
            <button className="primary" disabled={!!error} onClick={() => show('new')}>
              <CalendarPlus size={15} />
              手工 Seed
            </button>
          )}
        </header>
        {groups.map((g) => (
          <button
            key={g.series}
            aria-pressed={selected === g && (mode === 'info' || linked)}
            className="seedChoice"
            onClick={() => {
              choose(g.series)
              track('')
              show('info')
            }}
          >
            <b>{g.group}</b>
            <span className={'linkState ' + g.status}>{labels[g.status]}</span>
            <small>{showValues(currentBindings(g))}</small>
          </button>
        ))}
        {!groups.length && <p>暂无编排记录</p>}
      </aside>
      <article>
        {(notice || error) && (
          <p role="status">
            {error ? error.message + ' · 上次更新 ' + last + '。恢复连接后请重新核对。' : notice}
            {request && (
              <span className="seedLookup">
                请求号 {request}
                <button className="textButton" onClick={() => changeView({ page: 'requests', request, kind: 'seed' })}>
                  核对登记请求
                </button>
              </span>
            )}
          </p>
        )}
        {prefill && <p>该实例来自离线导入。已载入实例参数，请选择业务日期。</p>}
        {expired ? null : editing ? (
          <SeedForm
            key={mode}
            templates={templates.filter((t) => t.can_run)}
            publications={templates}
            locked={mode === 'rerun' ? origin : undefined}
            prefill={prefill}
            busy={busy || !!error || !!session.access?.snapshot().offline}
            source={data.source}
            refresh={() => void refetch()}
            refuse={refuse}
            submit={perform}
            close={(message) => {
              show('info')
              report(message ?? '')
            }}
          />
        ) : selected ? (
          <>
            <header className="line">
              <h2>
                {selected.group} <span className={'linkState ' + selected.status}>{labels[selected.status]}</span>
              </h2>
            </header>
            <h3>所选编排运行参数 · {source?.published ? '激活版本 v' + source.published : '模板未激活'}</h3>
            <ValueGrid values={currentBindings(selected)} />
            <SeedHistory
              canRead={!!source?.can_read}
              key={selected.series + batch}
              group={selected}
              groups={groups}
              source={data.source}
              initialBatch={batch}
              initialOrigin={linkedOrigin?.origin}
              rerun={
                !error && source?.can_run && source.version
                  ? (series, row) => {
                      choose(series.series)
                      lock({
                        series: series.series,
                        template: series.template,
                        group: row.group,
                        parameters: displayBindings(row),
                        origin: row.origin,
                        day: row.day,
                        official: row.official,
                        version: row.version,
                        runtime_source: row.runtime_source,
                      })
                      show('rerun')
                    }
                  : undefined
              }
            />
          </>
        ) : batch ? (
          <p>正在核对批次 {batch} 的回执…</p>
        ) : linked ? (
          <p role="status">
            {record.error?.message ?? (record.data ? '没有对应的可见编排，或当前账号无法创建编排。' : '正在查找编排…')}
          </p>
        ) : (
          <div className="seedEmpty">
            <Sprout size={30} />
            <h2>尚无 Seeder 运行记录</h2>
            <p>激活主线版本后，可选择业务日期和参数进行首次 Seed。</p>
          </div>
        )}
      </article>
    </section>
  )
}
