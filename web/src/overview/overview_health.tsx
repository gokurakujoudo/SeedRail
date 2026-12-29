import React from 'react'
import { Activity, Server, Sprout, Timer, ChartColumn } from 'lucide-react'
import { changeView, showText, showTime } from '../desk_client'
import { OverviewData, ShiftFlow, seriesNames, showClock } from './overview_data'

function ShiftTrend({ flow }: { flow: ShiftFlow }) {
  const max = Math.max(1, ...flow.minutes.flatMap((m) => [m.started, m.finished]))
  return (
    <section className="shiftTrend">
      <h3>
        <ChartColumn size={15} />
        实际执行 <small>所选业务日累计</small>
      </h3>
      <div className="shiftTotals">
        <span>
          启动 <b>{flow.started}</b>
        </span>
        <span>
          完成 <b>{flow.finished}</b>
        </span>
        <span>
          中断 <b>{flow.interrupted}</b>
        </span>
      </div>
      <div className="shiftBars" role="img" aria-label="最近 60 分钟实际启动与完成">
        {flow.minutes.map((m) => (
          <span key={m.at} title={showTime(m.at) + ' · 启动 ' + m.started + ' · 完成 ' + m.finished}>
            <i style={{ height: (m.started / max) * 100 + '%' }} />
            <i style={{ height: (m.finished / max) * 100 + '%' }} />
          </span>
        ))}
      </div>
      <div className="shiftTicks">
        {[0, 15, 30, 45, 59].map((i) => (
          <small key={i}>{showClock(flow.minutes[i]?.at).slice(0, 5)}</small>
        ))}
      </div>
      <p>
        最长回报延迟 {flow.delay_seconds == null ? '—' : flow.delay_seconds.toFixed(1) + ' 秒'}　时间未知 {flow.unknown}
        　换版停止 {flow.replaced}
      </p>
    </section>
  )
}

export function ConnectionImpact({ error }: { error: Error & { code?: string; status?: number } }) {
  if (error.code === 'scheduler_unavailable' || error.code === 'scheduler_unreachable')
    return <small>派发和容量暂时无法更新。请先核对调度服务，再查看原执行的回报。</small>
  if (error.code === 'configuration_unavailable')
    return <small>目录信息暂时无法核实。请恢复配置读取后再核对当前范围。</small>
  if (error.status !== 0) return null
  return (
    <small>
      连接失败，服务状态待核实。先在本机检查管理服务。 仅在本机确认 Management
      停机后，才可判断经它提交的手工操作和新接续受阻。已受理命令请按原执行号核实。
    </small>
  )
}

export function OverviewHealth({ data, goToWorker }: { data: OverviewData; goToWorker: (name: string) => void }) {
  const s = data.scheduler
  const late = s?.cycle && Date.parse(data.observed_at) - Date.parse(s.cycle) > 30000
  return (
    <aside className="shiftHealth">
      {data.flow && <ShiftTrend flow={data.flow} />}
      <section>
        <h3>
          <Activity size={15} />
          服务观测<small>本机时间</small>
        </h3>
        <div className="shiftTicks">
          <span title={showTime(data.monitor_at)}>监控 {showClock(data.monitor_at)}</span>
          <span title={showTime(data.config_at)}>配置 {data.config_at ? showClock(data.config_at) : '不可用'}</span>
          <span title={showTime(data.observed_at)}>调度 {showClock(data.observed_at)}</span>
        </div>
        {!data.config_at && <p>缺少配置观测。接续状态待核实，请稍后刷新。</p>}
        {late && <p>调度循环的记录已超过 30 秒。先核实服务进程，再判断派发进度。</p>}
        {s && (
          <>
            <div className="shiftTicks">
              <strong>Scheduler</strong>
              <span title={showTime(s.cycle)} className={late ? 'isLate' : ''}>
                循环 {s.cycle ? showClock(s.cycle) : '待观测'} {late ? '观测过期' : ''}
              </span>
              <span title={s.last ? '帧 ' + s.last[0] + ' · ' + showTime(s.last[1]) : ''}>已提交 {s.frames} 帧</span>
            </div>
            <div className="shiftMetrics">
              <span>
                到期事件 <b>{s.due}</b>
              </span>
              <span>
                未来唤醒 <b>{s.future}</b>
              </span>
              <span>
                派发待确认 <b>{s.dispatches}</b>
              </span>
              <span>
                停止待确认 <b>{s.stopping}</b>
              </span>
              {Object.entries(s.hooks).map(([key, count]) => (
                <span key={key}>
                  积压 · {key}
                  <b>{count}</b>
                </span>
              ))}
            </div>
            {!!s.samples && (
              <p title={showTime(s.since) + ' 起 ' + s.samples + ' 帧平均耗时'}>
                <Timer size={13} /> {showClock(s.since)} 起　决策 {s.decision_ms?.toFixed(2)} ms　提交{' '}
                {s.commit_ms?.toFixed(2)} ms
              </p>
            )}
          </>
        )}
      </section>
      {data.seeders && (
        <section>
          <h3>
            <Sprout size={15} />
            Seeder 接续<button onClick={() => changeView({ page: 'seeders' })}>编排详情</button>
          </h3>
          <div className="shiftMetrics">
            {Object.entries(seriesNames).map(([key, label]) => (
              <span key={key}>
                {label}
                <b className={key === 'broken' && data.seeders![key] ? 'isLate' : ''}>{data.seeders![key] || 0}</b>
              </span>
            ))}
          </div>
        </section>
      )}
      <section>
        <h3>
          <Server size={15} />
          Worker <small>{data.workers.length} 个可见节点</small>
        </h3>
        {data.workers.map((w) => (
          <button key={w.name} className="shiftHost" onClick={() => goToWorker(w.name)}>
            <span className="shiftTicks">
              <strong>{w.name}</strong>
              <span className={!w.connected || w.blocked_reason ? 'isLate' : ''}>
                {w.reason ? showText(w.reason) : w.connected ? '已连接' : '离线'}
              </span>
              <small title={showTime(w.heartbeat)}>心跳 {showClock(w.heartbeat)}</small>
            </span>
            {w.tags && (
              <small>
                {w.tags.join(' · ')}　运行 {w.occupied ?? '—'} / {w.capacity ?? '—'}　预约 {w.reserved}　可接{' '}
                {w.available}
              </small>
            )}
            {!w.connected && <small>该节点暂不接新派发。已有预约仍待核对，请打开节点查看原执行。</small>}
            {w.blocked_reason && <small className="isLate">{w.blocked_reason}</small>}
          </button>
        ))}
      </section>
    </aside>
  )
}
