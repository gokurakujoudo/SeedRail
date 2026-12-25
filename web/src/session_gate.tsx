import React, { useCallback, useEffect, useRef, useState } from 'react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { ArrowRight, LockKeyhole } from 'lucide-react'
import { DeskSession, notifyTabs, SessionContext, sendRequest } from './desk_client'
import { DeskWorkspace } from './desk_workspace'
import { RailScene } from './rail_scene'

import { BrandMark } from './desk_labels'
function SignIn({
  session,
  finishLogin,
  leaveDesk,
}: {
  session: DeskSession | null
  finishLogin: (s: DeskSession) => void
  leaveDesk: (reset?: boolean) => void
}) {
  const [issue, setIssue] = useState(''),
    [busy, setBusy] = useState(false)
  async function verifyLogin(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const values = Object.fromEntries(new FormData(event.currentTarget))
    setBusy(true)
    setIssue('')
    try {
      if (session) {
        if (values.new_password !== values.repeat) throw Error('两次输入的新密码不一致')
        await sendRequest('account/password', session, {
          current_password: values.current_password,
          new_password: values.new_password,
        })
        notifyTabs('session')
        leaveDesk(true)
      } else {
        const s = await sendRequest<DeskSession>('session/login', undefined, values)
        finishLogin(s)
        notifyTabs('session')
      }
    } catch (error) {
      setIssue((error as Error).message)
    } finally {
      setBusy(false)
    }
  }
  return (
    <main className="login">
      <aside>
        <BrandMark />
        <div className="headline">
          <small>运行业务日 · 追踪每次执行</small>
          <h1>业务工作流调度平台</h1>
        </div>
        <RailScene />
      </aside>
      <section>
        <form onSubmit={verifyLogin}>
          <div className="emblem">
            <LockKeyhole />
          </div>
          <h2>{session ? '修改密码' : '登录 SeedRail'}</h2>
          <p>
            {session
              ? session.must_change
                ? '首次登录或重置后，请先设置新密码。'
                : '密码更新后，所有浏览器都需重新登录。'
              : '使用本机管理员开通的账号登录。'}
          </p>
          {!session && (
            <label>
              用户名
              <input name="principal" autoComplete="username" required autoFocus placeholder="输入用户名" />
            </label>
          )}
          <label>
            {session ? '当前密码' : '密码'}
            <input
              type="password"
              name={session ? 'current_password' : 'password'}
              autoComplete="current-password"
              placeholder="输入密码"
              required
            />
          </label>
          {session && (
            <>
              <label>
                新密码
                <input
                  name="new_password"
                  type="password"
                  minLength={12}
                  maxLength={256}
                  required
                  autoComplete="new-password"
                  placeholder="至少 12 个字符"
                />
              </label>
              <label>
                确认新密码
                <input name="repeat" type="password" required autoComplete="new-password" />
              </label>
            </>
          )}
          {issue && <p role="alert">{issue}</p>}
          <button className="primary" disabled={busy}>
            {session ? '保存并重新登录' : '登录'}
            <ArrowRight size={17} />
          </button>
          {session && (
            <button type="button" className="quiet" onClick={() => leaveDesk()}>
              退出登录
            </button>
          )}
          <footer>SeedRail　/　0.0.11　·　本机服务</footer>
        </form>
      </section>
    </main>
  )
}

function SignedDesk({
  session,
  leaveDesk,
  changePassword,
}: {
  session: DeskSession
  leaveDesk: () => void
  changePassword: () => void
}) {
  const [client] = useState(() => new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } }))
  useEffect(() => () => client.clear(), [client])
  return (
    <SessionContext.Provider value={session}>
      <QueryClientProvider client={client}>
        <DeskWorkspace leaveDesk={leaveDesk} changePassword={changePassword} />
      </QueryClientProvider>
    </SessionContext.Provider>
  )
}

export function SessionGate() {
  const [session, setSession] = useState<DeskSession | null>(),
    [editing, setEditing] = useState(false)
  const serial = useRef(0),
    last = useRef(0)
  const installSession = useCallback((next: DeskSession | null) => {
    serial.current++
    setSession(next)
    setEditing(false)
  }, [])
  useEffect(() => {
    const verifySession = async (activity = false) => {
      const number = ++serial.current
      try {
        const fresh = await sendRequest<DeskSession>(
          activity ? 'session/activity' : 'session',
          session || undefined,
          activity ? {} : undefined,
        )
        if (number !== serial.current) return
        if (session && fresh.csrf !== session.csrf) {
          location.hash = ''
          installSession(null)
          return
        }
        setSession(fresh)
      } catch {
        if (number === serial.current) installSession(null)
      }
    }
    if (session === undefined) void verifySession()
    const listener = () => {
      if (!document.hidden) void verifySession()
    }
    const channel = typeof BroadcastChannel !== 'undefined' ? new BroadcastChannel('seedrail') : null
    if (channel)
      channel.onmessage = (e) => {
        if (e.data === 'session' || e.data === 'accounts') listener()
      }
    window.addEventListener('verify-session', listener)
    document.addEventListener('visibilitychange', listener)
    const timer = session ? setInterval(listener, 10000) : undefined
    const lock = session
      ? setTimeout(() => installSession(null), Math.max(0, session.expires_at * 1000 - Date.now()))
      : undefined

    function refreshActivity() {
      if (session && !document.hidden && Date.now() - last.current > 10000) {
        last.current = Date.now()
        void verifySession(true)
      }
    }
    window.addEventListener('pointerdown', refreshActivity)
    window.addEventListener('keydown', refreshActivity)
    return () => {
      clearTimeout(lock)
      clearInterval(timer)
      channel?.close()
      window.removeEventListener('verify-session', listener)
      document.removeEventListener('visibilitychange', listener)
      window.removeEventListener('pointerdown', refreshActivity)
      window.removeEventListener('keydown', refreshActivity)
    }
  }, [session, installSession])
  function leaveDesk(reset = false) {
    location.hash = ''
    installSession(null)
    if (!reset)
      void sendRequest('session/logout', session!, {})
        .catch(() => {})
        .finally(() => notifyTabs('session'))
  }
  if (session === undefined) return <main className="loading">正在核验会话…</main>
  if (!session || editing || session.must_change)
    return (
      <SignIn key={session?.csrf || 'login'} session={session} finishLogin={installSession} leaveDesk={leaveDesk} />
    )
  return (
    <SignedDesk
      key={session.csrf + JSON.stringify([session.rights, session.folders])}
      session={session}
      leaveDesk={leaveDesk}
      changePassword={() => setEditing(true)}
    />
  )
}
