import React, { useEffect, useRef } from 'react'
import { abilities, rights, type Account, type Edit, type Preview, type Tree } from './access_model'
import { Edits } from './grant_matrix'

const actions = {
  create: '开通账号',
  password: '重置密码',
  enable: '启用账号',
  disable: '停用账号',
  revoke: '撤销 API 令牌',
  grant: '保存授权',
  switch: '放弃草稿',
}
export type Action = keyof typeof actions
export type Intent = { action: Action; revision?: string; check?: Preview; destination?: string }
const effects = {
  create: '首次登录需修改密码。新账号没有业务授权或个人令牌，开通后再单独授权。',
  password: '所有网页会话失效，下次登录需修改密码。保留个人令牌、启用状态和已保存的直接授权。',
  enable: '重新启用后按已保存的授权核权。不恢复旧会话和已撤销的令牌。',
  disable: '注销网页会话并撤销个人令牌。账号不能再登录，已保存的直接授权仍保留。',
  revoke: '使用此个人令牌的脚本将无法继续调用接口。网页会话和直接授权不变。本机重新签发令牌时会替换整组授权。',
  grant: '替换全部目录的直接授权。保留网页会话和个人令牌，后续请求按新权限核验。',
  switch: '离开后会清除本页未保存的内容。',
}

function SavedAccess({ account, tree, check }: { account: Account; tree: Tree; check: Preview }) {
  const effective = Object.keys(abilities).filter((key) => check.before[key].length)
  return (
    <>
      <strong>{tree.name(check.folder_id)} · 启用后可用</strong>
      <p>{effective.length ? effective.map((key) => abilities[key]).join('、') : '此目录无业务权限'}</p>
      <details>
        <summary>查看各目录已保存的直接授权</summary>
        {Object.entries({ '': account.rights, ...account.folders }).map(([id, grants]) => (
          <p key={id}>
            {tree.name(id)} · {grants.map((key) => rights[key]).join('、') || '无'}
          </p>
        ))}
      </details>
    </>
  )
}

type Props = {
  intent: Intent
  principal: string
  account?: Account
  tree: Tree
  edits: Edit[]
  busy: boolean
  cancel: () => void
  confirm: (secret: string) => void
}

export function AccountDialog({ intent, principal, account, tree, edits, busy, cancel, confirm }: Props) {
  const box = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    box.current!.showModal()
  }, [])
  const { action, check } = intent
  const title = actions[action] + ' · ' + principal
  const switching = action === 'switch'
  return (
    <dialog
      ref={box}
      className="accountDialog"
      aria-label={title}
      onCancel={(event) => (busy ? event.preventDefault() : cancel())}
    >
      <form
        onSubmit={(e) => {
          e.preventDefault()
          const input = new FormData(e.currentTarget)
          confirm(String(input.get('password') ?? ''))
        }}
      >
        <h2>{title}</h2>
        <p>{effects[action]}</p>
        {switching ? (
          <strong>切换至 {intent.destination || '新建账号'}</strong>
        ) : (
          <>
            {action === 'password' && (
              <label>
                初始密码
                <input
                  name="password"
                  type="password"
                  autoComplete="new-password"
                  disabled={busy}
                  required
                  minLength={12}
                  maxLength={256}
                  placeholder="12 至 256 个字符"
                />
              </label>
            )}
            {action === 'grant' && check && (
              <>
                <strong>
                  直接变更 {edits.length} 项，影响 {check.changes.length} 个现存目录的实际权限
                </strong>
                <Edits tree={tree} edits={edits} />
              </>
            )}
            {action === 'enable' && account && check && <SavedAccess account={account} tree={tree} check={check} />}
            {action !== 'grant' && edits.length > 0 && <p className="notice">不提交本页的授权草稿。</p>}
            <small>已受理的任务不会因此中断。</small>
          </>
        )}
        <div className="buttons">
          <button type="button" disabled={busy} onClick={cancel}>
            {switching ? '留在此处' : '取消'}
          </button>
          <button
            type="submit"
            className={['disable', 'revoke', 'switch'].includes(action) ? 'accountDanger' : 'primary'}
            disabled={busy}
          >
            {switching ? '放弃草稿' : '确认' + actions[action]}
          </button>
        </div>
      </form>
    </dialog>
  )
}
