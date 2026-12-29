import React, { useContext, useEffect, useRef, useState } from 'react'
import { ArrowRightLeft, UserPlus } from 'lucide-react'
import { SessionContext, useSnapshot } from './desk_client'
import './account_switcher.css'

export function AccountSwitcher({
  authenticateAccount,
  dismissMenu,
}: {
  authenticateAccount: (values: object) => Promise<void>
  dismissMenu: () => void
}) {
  const session = useContext(SessionContext)
  const { data, error } = useSnapshot<{ accounts: string[] }>('session/accounts', undefined, 10000)
  const dialog = useRef<HTMLDialogElement>(null)
  const [choice, choose] = useState<string>()
  const [issue, setIssue] = useState('')
  const [busy, setBusy] = useState(false)
  useEffect(() => {
    const modal = dialog.current
    if (!modal) return
    modal.showModal()
    return () => modal.close()
  }, [choice])
  async function submitAccount(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const values = Object.fromEntries(new FormData(event.currentTarget))
    if (values.principal === session.principal) return setIssue('当前标签已使用该账号')
    setBusy(true)
    setIssue('')
    try {
      await authenticateAccount(values)
    } catch (e) {
      setIssue((e as Error).message)
    } finally {
      setBusy(false)
    }
  }
  return (
    <>
      {data?.accounts
        .filter((name) => name !== session.principal)
        .map((name) => (
          <button data-switch key={name} title={name} onClick={() => choose(name)}>
            <ArrowRightLeft size={16} />
            切换到 {name}
          </button>
        ))}
      {error && <p role="alert">{error.message}</p>}
      <button data-switch onClick={() => choose('')}>
        <UserPlus size={16} />
        添加账号
      </button>
      {choice !== undefined && (
        <dialog
          className="switchDialog"
          ref={dialog}
          aria-label="账号验证"
          onCancel={(e) => (busy ? e.preventDefault() : dismissMenu())}
        >
          <form onSubmit={submitAccount}>
            <h2>{choice ? '切换账号' : '添加账号'}</h2>
            <p>仅切换此标签。验证通过后将放弃 {session.principal} 的未保存内容，其他标签保持原账号。</p>
            <label>
              用户名
              <input
                name="principal"
                autoComplete="username"
                defaultValue={choice}
                readOnly={busy || !!choice}
                required
                autoFocus={!choice}
              />
            </label>
            <label>
              密码
              <input name="password" type="password" autoComplete="current-password" required autoFocus={!!choice} />
            </label>
            {issue && <p role="alert">{issue}</p>}
            <div className="buttons">
              <button data-switch type="button" disabled={busy} onClick={dismissMenu}>
                取消
              </button>
              <button data-switch className="primary" disabled={busy}>
                {choice ? '确认切换' : '登录并切换'}
              </button>
            </div>
          </form>
        </dialog>
      )}
    </>
  )
}
