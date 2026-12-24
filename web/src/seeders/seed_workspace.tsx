import React, { useContext, useState } from 'react'
import { CalendarPlus, GitCommitHorizontal, Play, Sprout } from 'lucide-react'
import { canAccess, SessionContext, sendRequest, showTime, useSnapshot, openTask } from '../desk_client'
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
  const session = useContext(SessionContext),
    canRun = canAccess(session, 'seed'),
    canPublish = canAccess(session, 'config_merge')
  const { data, error, refetch } = useSnapshot<{ templates: SeedTemplate[]; groups: SeedSeries[]; source: string }>(
    'seeders',
  )
  const [choice, choose] = useState(''),
    [mode, setMode] = useState('info'),
    [notice, report] = useState(''),
    [busy, setBusy] = useState(false)
  const groups = data?.groups ?? [],
    templates = data?.templates ?? []
  const selected = groups.find((g) => g.series === choice) ?? groups[0]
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
      if (action === 'run') {
        choose(result.series)
        show('info')
        report(labels[result.status])
      } else report(body.active ? '已激活主线版本' : '已停用模板')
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
        {canPublish && (
          <button className="seedChoice" aria-pressed={mode === 'templates'} onClick={() => show('templates')}>
            <GitCommitHorizontal size={16} />
            主线激活管理 · {templates.length}
          </button>
        )}
        {groups.map((g) => (
          <button
            key={g.series}
            aria-pressed={selected === g && mode === 'info'}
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
        {mode === 'templates' ? (
          <>
            <h2>主线激活管理</h2>
            <table>
              <thead>
                <tr>
                  <th>组模板</th>
                  <th>最新主线</th>
                  <th>当前激活</th>
                  <th>操作</th>
                </tr>
              </thead>
              <tbody>
                {templates.map((t) => (
                  <tr key={t.template}>
                    <td>{t.template}</td>
                    <td>v{t.official}</td>
                    <td>{t.published ? 'v' + t.published : '未激活'}</td>
                    <td className="buttons">
                      {[true, false].map(
                        (active) =>
                          (active ? t.head !== t.version : !!t.version) && (
                            <button
                              disabled={busy}
                              key={String(active)}
                              onClick={() => perform('publish', { template: t.template, head: t.head, active })}
                            >
                              {active ? '激活 v' + t.official : '停用模板'}
                            </button>
                          ),
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </>
        ) : mode === 'new' || mode === 'rerun' ? (
          <SeedForm
            key={mode}
            templates={templates}
            locked={mode === 'rerun' ? selected : undefined}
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
                  disabled={!source?.version}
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
            <SeedHistory key={selected.series} group={selected} source={data!.source} />
          </>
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

function SeedHistory({ group, source }: { group: SeedSeries; source: string }) {
  const [id, setId] = useState('')
  const run = group.history.find((h) => h.created === id) ?? group.link ?? group.history[0]
  const canView = canAccess(useContext(SessionContext), 'view')
  return (
    <>
      <header className="line">
        <h3>
          Seeder 参数 · {run.day} · main v{run.official}
        </h3>
        <TemplateSource key={run.version} template={group.template} version={run.version} />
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
