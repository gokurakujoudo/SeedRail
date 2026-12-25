import React, { useContext, useState } from 'react'
import { SessionContext, sendRequest, useSnapshot, notifyTabs } from './desk_client'

type GrantRecord = { principal: string; rights: string[]; folders: Record<string, string[]>; enabled: boolean }
type AccountList = { accounts: GrantRecord[]; folders: { folder_id: string; parent_id: string; name: string }[] }
const labels: Record<string, string> = {
  task_group_config_view: '查看配置',
  task_group_config_edit: '编辑配置',
  task_group_config_approval: '审批与激活',
  task_view: '查看任务',
  task_execute: '执行任务',
  one_off_task_execute: '临时任务',
  audit: '全局审计',
}
export function AccountDesk() {
  const session = useContext(SessionContext),
    edit = session.principal === 'admin'
  const { data, error, refetch } = useSnapshot<AccountList>('accounts')
  const [principal, chooseAccount] = useState(''),
    [newName, setNewName] = useState(''),
    [password, setPassword] = useState(''),
    [busy, setBusy] = useState(false),
    [status, setStatus] = useState('')
  const [draft, setDraft] = useState<GrantRecord>()
  const record = data?.accounts.find((a) => a.principal === principal)
  const duplicate = newName === 'admin' || data?.accounts.some((a) => a.principal === newName)
  const current = draft ?? record
  const paths: Record<string, string> = { '': 'Task Group Root' }
  function getPath(key: string): string {
    const dir = data?.folders.find((f) => f.folder_id === key)
    return dir ? getPath(dir.parent_id) + ' / ' + dir.name : (paths[key] ?? '已移除 · ' + key)
  }
  const active = new Set(['', ...(data?.folders.map((f) => f.folder_id) ?? [])])
  const keys = [...new Set([...active, ...Object.keys(record?.folders ?? {})])]
  function selectUser(name: string) {
    chooseAccount(name)
    setNewName('')
    setDraft(undefined)
    setPassword('')
    setStatus('')
  }
  function changeRight(key: string, rights: string[]) {
    if (!current) return
    const folders = { ...current.folders }
    if (key && rights.length) folders[key] = rights
    else delete folders[key]
    setDraft({ ...current, folders, rights: key ? current.rights : rights })
  }
  async function postAction(action: string) {
    if (!edit || busy) return
    const creating = action === 'create'
    const user = {
      principal: creating ? newName : principal,
      rights: current?.rights ?? [],
      folders: current?.folders ?? {},
    }
    setBusy(true)
    try {
      await sendRequest('accounts', session, {
        action,
        user,
        password: creating || action === 'password' ? password : '',
      })
      setPassword('')
      setDraft(undefined)
      await refetch()
      if (creating) selectUser(user.principal)
      notifyTabs('accounts')
      setStatus('账号已更新')
    } catch (e) {
      const message = (e as Error).message
      setStatus(message === 'account_exists' ? '该账号已存在，请选择其他用户名' : message)
    } finally {
      setBusy(false)
    }
  }
  return (
    <section className="card accountDesk">
      <div className="buttons">
        <label>
          账号
          <select disabled={busy} value={record?.principal ?? ''} onChange={(e) => selectUser(e.target.value)}>
            <option value="">{edit ? '新建账号' : '选择账号'}</option>
            {data?.accounts.map((u) => (
              <option key={u.principal} value={u.principal}>
                {u.principal}
                {u.enabled ? '' : ' · 已停用'}
              </option>
            ))}
          </select>
        </label>
        {edit && (
          <>
            {!record && (
              <label>
                用户名
                <input
                  value={newName}
                  disabled={busy}
                  onChange={(e) => {
                    setNewName(e.target.value)
                    setPassword('')
                    setStatus('')
                  }}
                />
              </label>
            )}
            <label>
              初始密码
              <input
                autoComplete="new-password"
                type="password"
                value={password}
                disabled={busy}
                onChange={(e) => setPassword(e.target.value)}
              />
            </label>
            <button
              disabled={busy || !password || (!record && (!newName || duplicate))}
              onClick={() => postAction(record ? 'password' : 'create')}
            >
              {record ? '重置密码' : '开通账号'}
            </button>
            {record && (
              <>
                <button disabled={busy} onClick={() => postAction(record.enabled ? 'disable' : 'enable')}>
                  {record.enabled ? '停用账号' : '启用账号'}
                </button>
                <button disabled={busy || !record.enabled} onClick={() => postAction('revoke')}>
                  撤销 API 令牌
                </button>
              </>
            )}
          </>
        )}
      </div>
      <p role="status">{error?.message || (duplicate ? '该账号已存在，请选择其他用户名' : status)}</p>
      {current && (
        <>
          <h3>直接授权 · {current.principal}</h3>
          <p>父目录授权覆盖所有子目录。全局审计可读取全部业务数据。</p>
          <div className="accountTable">
            <table>
              <thead>
                <tr>
                  <th>目录</th>
                  {Object.values(labels).map((v) => (
                    <th key={v}>{v}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {keys.map((key) => {
                  const rights = (key ? current.folders[key] : current.rights) ?? []
                  return (
                    <tr key={key}>
                      <td>{getPath(key)}</td>
                      {Object.entries(labels).map(([right, label]) => (
                        <td key={right}>
                          {(!key || right !== 'audit') && (
                            <input
                              type="checkbox"
                              aria-label={getPath(key) + ' ' + label}
                              checked={rights.includes(right)}
                              disabled={!edit || busy || (!active.has(key) && !record?.folders[key]?.includes(right))}
                              onChange={(e) =>
                                changeRight(
                                  key,
                                  e.target.checked ? [...rights, right] : rights.filter((r) => r !== right),
                                )
                              }
                            />
                          )}
                        </td>
                      ))}
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
          {edit && (
            <button className="primary" disabled={!draft || busy} onClick={() => postAction('grant')}>
              保存授权
            </button>
          )}
        </>
      )}
    </section>
  )
}
