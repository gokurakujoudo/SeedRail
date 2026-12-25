import React, { useContext, useEffect, useState } from 'react'
import {
  FileCode2,
  Sprout,
  ListChecks,
  Server,
  Plus,
  ClipboardList,
  History,
  LogOut,
  KeyRound,
  ChevronDown,
  RefreshCw,
} from 'lucide-react'
import { useQueryClient } from '@tanstack/react-query'
import { BrandMark, StatusBadge } from './desk_labels'
import { RequestList, AuditTrail } from './request_records'
import {
  canAccess,
  changeView,
  readRoute,
  SessionContext,
  showTime,
  useSnapshot,
  ViewPage,
  WorkerRecord,
} from './desk_client'
import { SeedWorkspace } from './seeders/seed_workspace'
import { ConfigWorkspace } from './config/config_workspace'
import { TaskBrowser } from './task_browser'
import { AccountDesk } from './account_desk'
import { TemporaryDesk } from './temporary_desk'

export function DeskWorkspace({ leaveDesk, changePassword }: { leaveDesk: () => void; changePassword: () => void }) {
  const session = useContext(SessionContext),
    client = useQueryClient()
  const [route, setRoute] = useState(readRoute),
    [menu, setMenu] = useState(false)
  useEffect(() => {
    function updateView() {
      setRoute(readRoute())
      setMenu(false)
    }
    function closeMenu(e: KeyboardEvent) {
      if (e.key === 'Escape') setMenu(false)
    }
    window.addEventListener('hashchange', updateView)
    window.addEventListener('keydown', closeMenu)
    return () => {
      window.removeEventListener('hashchange', updateView)
      window.removeEventListener('keydown', closeMenu)
    }
  }, [])
  const pages = [
    { name: 'tasks', title: '任务', icon: ListChecks, allow: 'view' },
    { name: 'workers', title: 'Worker', icon: Server, allow: 'workers' },
    { name: 'config', title: '配置', icon: FileCode2, allow: 'config_view' },
    {
      name: 'seeders',
      title: 'Seeder',
      icon: Sprout,
      allow: 'seeders',
    },
    { name: 'accounts', title: '账号授权', icon: KeyRound, allow: 'accounts' },
    { name: 'requests', title: '我的请求', icon: ClipboardList, allow: session.principal === 'admin' ? 'hidden' : '' },
    { name: 'audit', title: '审计', icon: History, allow: 'audit' },
    { name: 'new', title: '新建临时任务', icon: Plus, allow: 'temporary' },
  ].filter((p) => !p.allow || canAccess(session, p.allow))
  const active = pages.find((x) => x.name === route.page) ?? pages[0]
  return (
    <>
      <header className="mast">
        <BrandMark />
        <nav>
          {pages
            .filter((p) => p.name !== 'new')
            .map((p) => (
              <a key={p.name} href={'#page=' + p.name} aria-current={active === p ? 'page' : undefined}>
                <p.icon size={17} />
                {p.title}
              </a>
            ))}
        </nav>
        <button className="profile" aria-expanded={menu} onClick={() => setMenu(!menu)}>
          <b>{session.principal[0].toUpperCase()}</b>
          <span title={session.principal}>{session.principal}</span>
          <ChevronDown size={15} />
        </button>
        {menu && (
          <div className="profileMenu">
            {session.principal !== 'admin' && (
              <button onClick={changePassword}>
                <KeyRound size={16} />
                修改密码
              </button>
            )}
            <button onClick={() => leaveDesk()}>
              <LogOut size={16} />
              退出登录
            </button>
          </div>
        )}
      </header>
      <main className="workspace">
        {!(active.name === 'tasks' && route.grid && route.target) && (
          <div className="pageTitle">
            <h1>
              {
                {
                  accounts: '账号授权',
                  seeders: 'Seeder 任务',
                  config: '配置管理',
                  tasks: '任务监控',
                  workers: 'Worker 状态',
                  requests: '我的请求',
                  audit: '操作审计',
                  new: '新建临时任务',
                }[active.name]
              }
            </h1>
            <div className="buttons">
              <button
                aria-label="刷新视图"
                onClick={() =>
                  active.name === 'config'
                    ? window.dispatchEvent(new Event('refresh-config'))
                    : client.invalidateQueries()
                }
              >
                <RefreshCw size={16} />
              </button>
              {active.name !== 'seeders' &&
                active.name !== 'config' &&
                active.name !== 'new' &&
                canAccess(session, 'temporary') && (
                  <button className="primary" onClick={() => changeView({ page: 'new' })}>
                    <Plus size={17} />
                    新建临时任务
                  </button>
                )}
            </div>
          </div>
        )}
        {active.name === 'accounts' ? (
          <AccountDesk />
        ) : active.name === 'seeders' ? (
          <SeedWorkspace />
        ) : active.name === 'config' ? (
          <ConfigWorkspace />
        ) : active.name === 'tasks' ? (
          <TaskBrowser route={route} />
        ) : active.name === 'workers' ? (
          <WorkerList />
        ) : active.name === 'new' ? (
          <TemporaryDesk route={route} />
        ) : active.name === 'audit' ? (
          <AuditTrail route={route} />
        ) : (
          <RequestList route={route} />
        )}
      </main>
    </>
  )
}

function WorkerList() {
  const { data, error } = useSnapshot<ViewPage<WorkerRecord>>('workers')
  return (
    <section className="card">
      <div className="cardTitle">
        <h2>执行节点</h2>
        <small>最近观测　{showTime(data?.observed_at || '')}</small>
      </div>
      {error && <p role="alert">{error.message}</p>}
      {data && !data.items.length && <p className="empty">尚未配置 Worker</p>}
      {data?.items.map((w) => (
        <article className="worker" key={w.name}>
          <div>
            <h3>
              {w.name} <StatusBadge state={w.reason} />
            </h3>
            <p>
              {w.connected ? '已连接' : '已断开'}　{w.tags.join(' · ') || '无标签'}
            </p>
            <p>心跳　{showTime(w.heartbeat)}</p>
            {w.blocked_reason && <p role="alert">{w.blocked_reason}</p>}
          </div>
          <div className="numbers">
            {['总容量', '实际占用', '已预约', '可新派'].map((t, i) => (
              <div key={t}>
                {t}
                <strong>{[w.capacity, w.occupied, w.reserved, w.available][i] ?? '—'}</strong>
              </div>
            ))}
          </div>
        </article>
      ))}
    </section>
  )
}
