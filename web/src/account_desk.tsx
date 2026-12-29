import React, { useEffect, useRef } from 'react'
import { ShieldCheck } from 'lucide-react'
import { AccountDialog } from './accounts/account_dialog'
import { directChanges, issueText, type Listing } from './accounts/access_model'
import { Edits, EffectiveRights, GrantMatrix, ReviewScope } from './accounts/grant_matrix'
import { useAccounts, type Snapshot } from './accounts/use_accounts'
import { useSnapshot } from './desk_client'
import './accounts/grant_layout.css'

type Desk = ReturnType<typeof useAccounts>

function CredentialActions({ desk }: { desk: Desk }) {
  const { account, ask, ready, inspect } = desk
  if (!account) return null
  const lock = !ready || !account.revision
  return (
    <div className="buttons credentialActions">
      <button disabled={lock} onClick={() => ask('password')}>
        重置密码
      </button>
      <button disabled={lock || !account.enabled || !account.has_token} onClick={() => ask('revoke')}>
        撤销 API 令牌
      </button>
      {account.enabled ? (
        <button disabled={lock} onClick={() => ask('disable')}>
          停用账号
        </button>
      ) : (
        <button disabled={desk.locked} onClick={() => inspect(true)}>
          启用账号
        </button>
      )}
    </div>
  )
}

function AccountBanner({ desk }: { desk: Desk }) {
  const { account, admin, data, selected, busy, switchTo } = desk
  function credential(flag?: boolean) {
    return flag == null ? '未提供' : flag ? '已配置' : '未配置'
  }
  return (
    <div className="buttons">
      <label>
        账号
        <select value={selected} disabled={busy || !data} onChange={(e) => switchTo(e.target.value)}>
          <option value="">{admin ? '新建账号' : '选择账号'}</option>
          {data?.accounts.map((row) => (
            <option key={row.principal} value={row.principal}>
              {row.principal}
              {row.enabled ? '' : ' · 已停用'}
            </option>
          ))}
        </select>
      </label>
      {account && (
        <>
          <span className="badge" data-state={account.enabled ? 'available' : 'Paused'}>
            {account.enabled ? '已启用' : '已停用'}
          </span>
          <span>网页密码 · {credential(account.has_password)}</span>
          <span>个人令牌 · {credential(account.has_token)}</span>
          {admin && <CredentialActions desk={desk} />}
        </>
      )}
    </div>
  )
}

function NewAccount({ desk }: { desk: Desk }) {
  const { name, password, ready, duplicate, rename, setPassword, ask } = desk
  return (
    <div className="buttons createAccount">
      <label>
        用户名
        <input value={name} disabled={!ready} onChange={(e) => rename(e.target.value)} />
      </label>
      <label>
        初始密码
        <input
          autoComplete="new-password"
          type="password"
          placeholder="12 至 256 个字符"
          value={password}
          disabled={!ready}
          onChange={(e) => setPassword(e.target.value)}
        />
      </label>
      <button
        className="primary"
        disabled={!ready || !name || duplicate || [...password].length < 12 || [...password].length > 256}
        onClick={() => ask('create')}
      >
        开通账号
      </button>
    </div>
  )
}

function Grants({ desk }: { desk: Desk }) {
  const { account, active, admin, base, edits, locked, preview, stale, tree, user } = desk
  const panel = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (preview) panel.current?.querySelector<HTMLElement>('.effectivePanel')?.focus()
  }, [preview])
  if (!account || !user) return null
  return (
    <>
      {!account.enabled && <p className="notice">账号已停用。保留的授权目前不可使用。</p>}
      {admin && <small>个人令牌在本机发放。重新签发时会替换整组授权。</small>}
      {!account.revision && admin && <p role="alert">服务未提供授权版本，请使用同版服务核对后再修改。</p>}
      {!tree.complete && <p role="alert">{issueText.incomplete_scope}</p>}
      {stale && base && (
        <div role="alert">
          <strong>草稿依据已变化。请核对最新账号状态、目录和下列直接授权变化，重新编辑。</strong>
          <Edits edits={directChanges(base, account)} tree={tree} />
          <button onClick={desk.resetDraft}>放弃草稿，载入最新授权</button>
        </div>
      )}
      <header className="grantHeader">
        <div>
          <h3>直接授权 · {account.principal}</h3>
          {admin && <p>{tree.name(active)}</p>}
        </div>
        {admin && (
          <div className="buttons">
            <strong>直接变更 {edits.length} 项</strong>
            {edits.length > 0 && !stale && (
              <button disabled={desk.busy} onClick={desk.resetDraft}>
                撤销编辑
              </button>
            )}
            {preview ? (
              <button onClick={() => desk.focusOn(active)}>取消核对</button>
            ) : (
              <button className="primary" disabled={locked} onClick={() => desk.inspect(false)}>
                <ShieldCheck size={15} />
                核对变更
              </button>
            )}
          </div>
        )}
      </header>
      <p>父目录授权覆盖所有子目录。全局审计只授予读取权，其他授权仍可允许操作。</p>
      <div className={admin ? 'grantLayout' : ''} ref={panel}>
        <GrantMatrix
          account={account}
          user={user}
          tree={tree}
          active={active}
          admin={admin}
          locked={locked}
          select={desk.focusOn}
          update={desk.update}
        />
        {admin &&
          (preview ? (
            <EffectiveRights preview={preview} tree={tree} />
          ) : (
            <div className="effectivePanel">
              <h3>在此目录实际可做什么</h3>
              <p>{tree.name(active)}</p>
              <p>选择目录名称，再点“核对变更”查看授权来源。勾选框只修改直接授权。</p>
              <small>即使没有改动，也可以核对现有权限。</small>
            </div>
          ))}
      </div>
      {preview && (
        <>
          <ReviewScope preview={preview} tree={tree} edits={edits} />
          {edits.length > 0 && (
            <div className="buttons grantFooter">
              <span>保存将替换 {account.principal} 在所有目录的直接授权。</span>
              <button className="primary" disabled={locked} onClick={() => desk.ask('grant')}>
                保存授权
              </button>
            </div>
          )}
        </>
      )}
    </>
  )
}

function AccountPanel({ snapshot }: { snapshot: Snapshot }) {
  const desk = useAccounts(snapshot)
  const { intent, admin, selected, name, account, status, error } = desk
  return (
    <section className="card accountDesk" aria-busy={desk.busy}>
      <AccountBanner desk={desk} />
      {admin && !selected && <NewAccount desk={desk} />}
      {!!selected && !account && <p role="alert">{issueText.unknown_account}</p>}
      {error && <p role="alert">{error.message}</p>}
      <p role="status">{desk.duplicate ? issueText.account_exists : status}</p>
      <Grants desk={desk} />
      {intent && (
        <AccountDialog
          intent={intent}
          principal={selected || name || '新建账号'}
          account={account}
          tree={desk.tree}
          edits={desk.edits}
          busy={desk.busy}
          cancel={desk.cancel}
          confirm={desk.confirm}
        />
      )}
    </section>
  )
}

export function AccountDesk() {
  const snapshot = useSnapshot<Listing>('accounts')
  const status = (snapshot.error as { status?: number } | null)?.status
  if (!snapshot.data || status === 401 || status === 403) {
    return snapshot.error ? <p role="alert">{snapshot.error.message}</p> : <p role="status">正在读取账号…</p>
  }
  return <AccountPanel snapshot={snapshot} />
}
