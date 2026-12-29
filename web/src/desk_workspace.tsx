import React, { useContext, useEffect, useState } from 'react'
import {
  FileCode2,
  LayoutDashboard,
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
import { BrandMark } from './desk_labels'
import { AuditTrail } from './request_records'
import { RequestList } from './request_table'
import { canAccess, changeView, readRoute, SessionContext } from './desk_client'
import { TaskBrowser } from './task_browser'
import { SystemOverview } from './overview/system_overview'
import { AccessNotice } from './access_notice'
import { AccountSwitcher } from './account_switcher'

import { loadSection } from './lazy_section'

const SeedWorkspace = loadSection('Seeder', async () => (await import('./seeders/seed_workspace')).SeedWorkspace)
const ConfigWorkspace = loadSection('配置', async () => (await import('./config/config_workspace')).ConfigWorkspace)
const AccountDesk = loadSection('账号授权', async () => (await import('./account_desk')).AccountDesk)
const TemporaryDesk = loadSection('临时任务', async () => (await import('./temporary_desk')).TemporaryDesk)
const WorkerList = loadSection('Worker', async () => (await import('./worker_activity')).WorkerList)

export function DeskWorkspace({
  leaveDesk,
  changePassword,
  authenticateAccount,
}: {
  leaveDesk: () => void
  changePassword: () => void
  authenticateAccount: (values: object) => Promise<void>
}) {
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
      if (e.key === 'Escape' && !document.querySelector('.switchDialog')) setMenu(false)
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
    { name: 'overview', title: '总览', icon: LayoutDashboard, allow: 'view' },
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
  const access = session.access?.snapshot()
  const refused = access?.refused[active.name]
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
            <AccountSwitcher authenticateAccount={authenticateAccount} dismissMenu={() => setMenu(false)} />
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
      <AccessNotice access={session.access} page={active.name} />
      {(!refused || refused.resource) && (
        <fieldset className="deskContents" disabled={!!access?.offline}>
          <main className="workspace">
            {active.name !== 'overview' && !(active.name === 'tasks' && route.grid && route.target) && (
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
            ) : active.name === 'overview' ? (
              <SystemOverview route={route} />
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
        </fieldset>
      )}
    </>
  )
}
