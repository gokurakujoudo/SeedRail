import React, { useContext, useState } from 'react'
import { CalendarPlus, Play, Sprout } from 'lucide-react'
import {
  canAccess,
  SessionContext,
  sendRequest,
  showTime,
  useSnapshot,
  openTask,
  readRoute,
  type ExecutionFact,
} from '../desk_client'
import { SeedForm, ValueGrid, type SeedTemplate, type SeedSeries, type SeederInstance } from './seed_form'
import { TemplateSource } from './template_source'
import './seed_styles.css'

type SeedResult = {
  status: string
  series: string
  confirmation?: string
  group: string
  day: string
  existing: SeederInstance
}
const labels: Record<string, string> = {
  active: '激活',
  inactive: '模板未激活',
  paused: '已暂停',
  broken: '断链',
  waiting: '等待切换',
  pending: '待核实',
  registered: '已登记',
  rejected: '登记失败',
  inactive_group: '模板未激活，已跳过',
  existing_seeder: '已保留同日 Seeder',
}

function showValues(parameters: Record<string, unknown>) {
  return (
    Object.entries(parameters)
      .map(([key, value]) => key + '=' + String(value))
      .join(' · ') || '无参数'
  )
}

export function SeedWorkspace() {
  const session = useContext(SessionContext)
  const [target] = useState(readRoute)
  const { data, error, refetch } = useSnapshot<{ templates: SeedTemplate[]; groups: SeedSeries[]; source: string }>(
    'seeders',
  )
  const [choice, choose] = useState(''),
    [mode, setMode] = useState(
      /^[1-9]\d*$/.test(target.execution) && target.source && target.template ? 'linked' : 'info',
    ),
    [notice, report] = useState(''),
    [busy, setBusy] = useState(false)
  const groups = data?.groups ?? [],
    templates = data?.templates ?? []
  const linked = mode === 'linked'
  const record = useSnapshot<ExecutionFact>('executions/' + target.execution, target.source, 0, linked)
  const definition = !record.error && linked ? record.data?.definition : undefined
  const match = definition?.template === target.template && definition?.group === target.group ? definition : undefined
  const selected = linked
    ? match &&
      groups.find(
        (g) =>
          g.template === match.template &&
          g.history.some((run) => run.group === match.group) &&
          Object.keys(g.parameters).length === Object.keys(match.parameters).length &&
          Object.entries(g.parameters).every(([key, value]) => match.parameters[key] === value),
      )
    : (groups.find((g) => g.series === choice) ?? groups[0])
  const canRun = templates.some((t) => t.can_run)
  const prefill =
    linked && !selected && match && templates.some((t) => t.template === match.template && t.can_run)
      ? match
      : undefined
  const source = templates.find((t) => t.template === selected?.template)
  const show = (page: string) => {
    setMode(page)
    report('')
  }
  async function perform(action: string, body: Record<string, unknown>) {
    setBusy(true)
    try {
      let result = await sendRequest<SeedResult>('seeders/' + action, session, body)
      if (result.status === 'confirm') {
        if (
          !confirm(
            result.group +
              ' · ' +
              result.day +
              ' 已有 Seeder v' +
              result.existing.version +
              '（' +
              result.existing.state +
              '）。确认覆盖？将取消该日尚未结束的旧执行并创建新版本。其他日期保持不变。',
          )
        )
          return
        result = await sendRequest<SeedResult>('seeders/run', session, { ...body, confirmation: result.confirmation })
      }
      if (result.status === 'confirm') throw Error('同日实例已变化，请刷新后重新确认。')
      await refetch()
      choose(result.series)
      show('info')
      report(labels[result.status])
    } catch (e) {
      report((e as Error).message)
    } finally {
      setBusy(false)
    }
  }
  return (
    <section className="seedDesk">
      <aside>
        <header className="line">
          <h3>编排组 · {groups.length}</h3>
          {canRun && data && (
            <button className="primary" onClick={() => show('new')}>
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
              show('info')
            }}
          >
            <b>{g.template}</b>
            <span className={'linkState ' + g.status}>{labels[g.status]}</span>
            <small>{showValues(g.parameters)}</small>
          </button>
        ))}
        {!groups.length && <p>暂无编排记录</p>}
      </aside>
      <article>
        {(notice || error) && <p role="status">{error?.message || notice}</p>}
        {prefill && <p>该参数组合尚无编排记录。已载入实例参数，请选择业务日期。</p>}
        {mode === 'new' || mode === 'rerun' || prefill ? (
          <SeedForm
            key={mode}
            templates={templates.filter((t) => t.can_run)}
            locked={mode === 'rerun' ? selected : undefined}
            prefill={prefill}
            busy={busy}
            submit={(body) => perform('run', body)}
            close={() => show('info')}
          />
        ) : selected ? (
          <>
            <header className="line">
              <h2>
                {selected.template} <span className={'linkState ' + selected.status}>{labels[selected.status]}</span>
              </h2>
              {canRun && data && (
                <button
                  disabled={!source?.version || !source.can_run}
                  onClick={() => {
                    choose(selected.series)
                    show('rerun')
                  }}
                >
                  <Play size={14} />
                  指定日期重跑
                </button>
              )}
            </header>
            <h3>运行参数 · {source?.published ? '激活版本 v' + source.published : '模板未激活'}</h3>
            <ValueGrid values={selected.parameters} />
            <SeedHistory canRead={!!source?.can_read} key={selected.series} group={selected} source={data!.source} />
          </>
        ) : linked ? (
          <p role="status">
            {record.error?.message ??
              (data && record.data ? '没有对应的可见编排，或当前账号无法创建编排。' : '正在查找编排…')}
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

function SeedHistory({ group, source, canRead }: { group: SeedSeries; source: string; canRead: boolean }) {
  const [id, setId] = useState('')
  const run = group.history.find((h) => h.created === id) ?? group.link ?? group.history[0]
  const canView = canAccess(useContext(SessionContext), 'view')
  return (
    <>
      <header className="line">
        <h3>
          Seeder 参数 · {run.day} · main v{run.official}
        </h3>
        {canRead && <TemplateSource key={run.version} template={group.template} version={run.version} />}
        {run.instance?.current && canView && (
          <button onClick={() => openTask({ task_instance_id: 'seeder.' + run.group, as_of_date: run.day }, source)}>
            查看任务实例
          </button>
        )}
      </header>
      {run.include ? (
        <ValueGrid
          values={{
            next_seeder_date: run.target,
            ...Object.fromEntries(
              Object.entries(run.seeder).filter(([k, v]) => !['key', 'task_id', 'env', 'cwd'].includes(k) && v != null),
            ),
          }}
        />
      ) : (
        <p>{labels[run.reason] ?? '本次只生成普通任务'}</p>
      )}
      <h3>Seed 历史 · {group.history.length}</h3>
      <table>
        <thead>
          <tr>
            <th>业务日期</th>
            <th>组 ID</th>
            <th>触发</th>
            <th>普通任务</th>
            <th>登记结果</th>
            <th>Seeder 状态</th>
            <th>请求时间</th>
          </tr>
        </thead>
        <tbody>
          {group.history.map((h) => (
            <tr key={h.created} aria-selected={run.created === h.created} onClick={() => setId(h.created)}>
              <td>
                <button className="textButton">{h.day}</button>
              </td>
              <td>{h.group}</td>
              <td>{h.actor ?? '自动'}</td>
              <td>{h.count}</td>
              <td>{labels[h.status]}</td>
              <td>
                {h.instance && 'v' + h.instance.version + ' · ' + h.instance.state}{' '}
                {labels[h.reason] ?? (!h.include ? '仅普通任务' : '')}
              </td>
              <td>{showTime(h.created)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </>
  )
}
