import React, { useEffect, useMemo, useState, useSyncExternalStore } from 'react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { ArrowRight, LockKeyhole } from 'lucide-react'
import { DeskSession, notifyTabs, SessionContext, sendRequest } from './desk_client'
import { DeskWorkspace } from './desk_workspace'
import { useSessionBinding } from './session_binding'
import { RailScene } from './rail_scene'

import { BrandMark } from './desk_labels'
function SignIn({
  session,
  accounts,
  logoutWarning,
  authenticateAccount,
  leaveDesk,
}: {
  session: DeskSession | null
  accounts: string[]
  logoutWarning: boolean
  authenticateAccount: (values: object) => Promise<void>
  leaveDesk: (reset?: boolean) => void
}) {
  const [choice, choose] = useState<string>()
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
        await authenticateAccount(values)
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
          {logoutWarning && (
            <p role="alert">
              当前标签已锁定，服务尚未确认退出。其他标签可能仍能使用该账号，请恢复连接后重新登录并退出，再交接浏览器。
            </p>
          )}
          {!session && accounts.length > 0 && choice === undefined ? (
            <>
              <b>选择账号并验证密码</b>
              {accounts.map((name) => (
                <button key={name} type="button" onClick={() => choose(name)}>
                  {name}
                </button>
              ))}
              <button type="button" onClick={() => choose('')}>
                添加账号
              </button>
            </>
          ) : (
            <>
              {!session && (
                <label>
                  用户名
                  <input
                    name="principal"
                    defaultValue={choice}
                    readOnly={busy || !!choice}
                    autoComplete="username"
                    required
                    autoFocus={!choice}
                    placeholder="输入用户名"
                  />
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
              {!session && accounts.length > 0 && (
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => {
                    choose(undefined)
                    setIssue('')
                  }}
                >
                  取消
                </button>
              )}
            </>
          )}
          <footer>SeedRail　/　0.0.15　·　本机服务</footer>
        </form>
      </section>
    </main>
  )
}

type SignedProps = {
  session: DeskSession
  leaveDesk: () => void
  changePassword: () => void
  authenticateAccount: (values: object) => Promise<void>
}

function SignedDesk(props: SignedProps) {
  const { session } = props
  const access = session.access!
  const { revision } = useSyncExternalStore(access.subscribe, access.snapshot)
  const lifetime = useMemo(
    () => AbortSignal.any([session.lifetime!, access.signal]),
    [session.lifetime, access, revision],
  )
  return <BoundDesk key={revision} {...props} session={{ ...session, lifetime }} />
}

function BoundDesk({ session, leaveDesk, changePassword, authenticateAccount }: SignedProps) {
  const [client] = useState(() => new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } }))
  useEffect(() => () => client.clear(), [client])
  return (
    <SessionContext.Provider value={session}>
      <QueryClientProvider client={client}>
        <DeskWorkspace
          authenticateAccount={authenticateAccount}
          leaveDesk={leaveDesk}
          changePassword={changePassword}
        />
      </QueryClientProvider>
    </SessionContext.Provider>
  )
}

export function SessionGate() {
  const { session, accounts, logoutWarning, authenticateAccount, leaveDesk } = useSessionBinding()
  const [editing, setEditing] = useState(false)
  function leaveSession(reset = false) {
    setEditing(false)
    leaveDesk(reset)
  }
  if (session === undefined) return <main className="loading">正在核验会话…</main>
  if (!session || editing || session.must_change)
    return (
      <SignIn
        key={session?.tab || 'login'}
        session={session}
        accounts={accounts}
        logoutWarning={logoutWarning}
        authenticateAccount={async (values) => {
          await authenticateAccount(values)
          setEditing(false)
        }}
        leaveDesk={leaveSession}
      />
    )
  return (
    <SignedDesk
      key={session.access!.binding}
      session={session}
      leaveDesk={leaveSession}
      authenticateAccount={authenticateAccount}
      changePassword={() => setEditing(true)}
    />
  )
}
