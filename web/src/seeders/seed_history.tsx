import React, { useContext, useState } from 'react'
import { canAccess, openTask, SessionContext, showText, showTime } from '../desk_client'
import { type SeedSeries, type SeedRun, ValueGrid, displayBindings } from './seed_models'
import { TemplateSource } from './template_source'
import { CalendarRefs } from './seed_scope'

export const labels: Record<string, string> = {
  historical: '历史补登记',
  unchanged: '保留原任务',
  active: '激活',
  inactive: '模板未激活',
  disabled: '模板已禁用',
  paused: '已暂停',
  none: '未建立接续',
  broken: '断链',
  waiting: '等待切换',
  pending: '待核实',
  registered: '已登记',
  rejected: '登记失败',
  inactive_group: '模板未激活或已禁用，已跳过',
  existing_seeder: '已保留同日 Seeder',
}

function identifyDay(run: SeedRun) {
  return run.origin
}

type HistoryProps = {
  group: SeedSeries
  groups: SeedSeries[]
  source: string
  canRead: boolean
  initialBatch: string
  initialOrigin?: string
  rerun?: (series: SeedSeries, run: SeedRun) => void
}

export function SeedHistory({ group, groups, source, canRead, initialBatch, initialOrigin, rerun }: HistoryProps) {
  const [id, setId] = useState(initialOrigin ?? '')
  const [batch, selectBatch] = useState(initialBatch)
  const batches = [...new Set(group.history.flatMap((run) => (run.batch ? [run.batch] : [])))]
  // LCL may bind a different parameter series on each day of one authorized batch.
  const records = batch
    ? groups
        .filter((g) => g.template === group.template)
        .flatMap((g) => g.history.filter((h) => h.batch === batch))
        .sort((a, b) => b.day.localeCompare(a.day))
    : group.history
  const preferred = batch ? records.find((r) => r.status !== 'unchanged') : group.link
  const run = records.find((h) => identifyDay(h) === id) ?? preferred ?? records[0]
  const canView = canAccess(useContext(SessionContext), 'view')
  if (!run) return <p>正在核对批次 {batch} 的回执…</p>
  const owner = batch && groups.find((g) => g.history.includes(run))
  const sameSource = !!source && run.runtime_source === source
  return (
    <>
      {!!batches.length && (
        <label className="line">
          补登记批次
          <select
            aria-label="补登记批次"
            value={batch}
            onChange={(e) => {
              selectBatch(e.target.value)
              setId('')
            }}
          >
            <option value="">全部记录</option>
            {batches.map((value) => (
              <option key={value} value={value}>
                {value.slice(0, 12)}
              </option>
            ))}
          </select>
          <small>登记结果与业务命令的执行结果分别记录。</small>
        </label>
      )}
      {run.origin !== group.link?.origin && (
        <>
          <h3>{run.day} · 本次登记参数</h3>
          <ValueGrid values={displayBindings(run)} />
        </>
      )}
      <header className="line">
        <h3>
          Seeder 参数 · {run.day} · {run.official == null ? '主线未记录' : 'main v' + run.official}
        </h3>
        {rerun && sameSource && <button onClick={() => rerun(owner || group, run)}>指定日期重跑</button>}
        {!sameSource && <small>原运行库已更换或未记录，不能沿用这条登记。</small>}
        {canRead && run.version && <TemplateSource key={run.version} template={group.template} version={run.version} />}
        {sameSource && run.instance?.current && canView && (
          <button onClick={() => openTask({ task_instance_id: run.group + '.seeder', as_of_date: run.day }, source)}>
            查看任务实例
          </button>
        )}
      </header>
      {!!run.omitted.length && <small>未选 · {run.omitted.join('、')}</small>}
      <CalendarRefs references={run.calendar_sources} />
      {run.include ? (
        <ValueGrid
          values={{
            next_seeder_date: run.target,
            ...Object.fromEntries(
              Object.entries(run.seeder).filter(
                ([k, v]) => !['key', 'task_id', 'env', 'cwd', 'argv', 'restricted'].includes(k) && v != null,
              ),
            ),
          }}
        />
      ) : (
        <p>{labels[run.reason] ?? '本次只生成普通任务'}</p>
      )}
      {run.include && run.seeder.restricted === true && <small>接续任务依赖受限</small>}
      {run.batch && <BatchReceipt run={run} source={sameSource && canView ? source : undefined} />}
      <h3>Seed 历史 · {records.length}</h3>
      <table>
        <thead>
          <tr>
            <th>业务日期</th>
            {!!batches.length && <th>批次</th>}
            <th>组 ID</th>
            <th>触发</th>
            <th>普通任务</th>
            <th>登记结果</th>
            <th>Seeder 状态</th>
            <th>请求时间</th>
          </tr>
        </thead>
        <tbody>
          {records.map((h) => (
            <tr key={identifyDay(h)} aria-selected={run === h} onClick={() => setId(identifyDay(h))}>
              <td>
                <button className="textButton">{h.day}</button>
              </td>
              {!!batches.length && <td>{h.batch?.slice(0, 12) ?? '—'}</td>}
              <td>{h.group}</td>
              <td>{h.actor ?? '自动'}</td>
              <td>{h.count}</td>
              <td>{labels[h.status]}</td>
              <td>
                {h.instance && 'v' + h.instance.version + ' · ' + h.instance.state}{' '}
                {h.reason === 'historical' && !h.include
                  ? '仅普通任务'
                  : (labels[h.reason] ?? (!h.include ? '仅普通任务' : ''))}
              </td>
              <td>{showTime(h.created)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </>
  )
}

function BatchReceipt({ run, source }: { run: SeedRun; source?: string }) {
  const changed = run.actions?.filter((a) => a.choice === 'replaced') ?? []
  const stops = changed.filter((a) => a.requires_worker_stop).length
  const incomplete = changed.some((a) => typeof a.requires_worker_stop !== 'boolean')
  return (
    <section className="batchReceipt">
      <header className="line">
        <h3>
          补登记批次 · {run.batch!.slice(0, 12)} · {run.day}
        </h3>
        <b>{labels[run.status]}</b>
        <span>
          {run.actor} · {run.official == null ? '主线未记录' : 'main v' + run.official}
        </span>
        {run.deadline && <span>最晚启动 {showTime(run.deadline)}</span>}
      </header>
      {run.status === 'waiting' && <p>整批尚未切换，可能仍在排队或等待旧执行结束。</p>}
      {incomplete ? (
        <p>原回执未记录完整的待停信息。</p>
      ) : (
        stops > 0 && <p>确认时预计有 {stops} 条执行需要 Worker 停止确认。此项不代表当前进度。</p>
      )}
      {run.rejection && <p role="alert">{showText(run.rejection)}</p>}
      <div className="historyLog">
        <table>
          <thead>
            <tr>
              <th>任务</th>
              <th>处理</th>
              <th>原版本</th>
              <th>目标版本</th>
              <th>换版前最后一次执行</th>
            </tr>
          </thead>
          <tbody>
            {run.actions?.map((a) => (
              <tr key={a.task}>
                <td>
                  {source && run.status === 'registered' && a.choice !== 'kept' ? (
                    <button
                      className="textButton"
                      aria-label={'查看登记实例 ' + a.task}
                      onClick={() =>
                        openTask({ task_instance_id: a.task, as_of_date: run.day }, source, {}, undefined, a.target)
                      }
                    >
                      {a.task}
                    </button>
                  ) : (
                    a.task
                  )}
                </td>
                <td>{a.choice === 'kept' ? '保留' : a.choice === 'added' ? '新增' : '换版重跑'}</td>
                <td>{a.version === null ? '—' : 'v' + a.version}</td>
                <td>v{a.target}</td>
                <td>
                  {a.choice === 'replaced' && a.execution ? (
                    <>
                      <span>
                        执行 ID {a.execution}
                        {a.worker ? ' · ' + a.worker : ''} ·{' '}
                        {a.latest_ever_dispatched == null
                          ? '派发记录未知'
                          : a.latest_ever_dispatched
                            ? '曾派发'
                            : '从未派发'}
                        {a.latest_ever_dispatched && a.sequence != null ? ' · 派发序号 ' + a.sequence : ''}
                      </span>
                      {a.current_priority != null && <small>执行优先级 {a.current_priority}</small>}
                    </>
                  ) : (
                    '—'
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  )
}
