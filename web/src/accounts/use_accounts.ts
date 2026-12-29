import { useContext, useEffect, useMemo, useState } from 'react'
import { SessionContext, notifyTabs, sendRequest, useSnapshot } from '../desk_client'
import {
  checkPreview,
  directChanges,
  folderPaths,
  grantsOf,
  issueText,
  type Account,
  type Grants,
  type Listing,
  type Preview,
} from './access_model'
import type { Action, Intent } from './account_dialog'

type Draft = { base: Account; user: Grants }
type Failure = { status?: number; code?: string; message: string }
export type Snapshot = ReturnType<typeof useSnapshot<Listing>>
const partial = '未能核对全部目录，请刷新账号和目录后重试。'

export function useAccounts({ data, error, refetch }: Snapshot) {
  const session = useContext(SessionContext)
  const [selected, choose] = useState('')
  const [name, setName] = useState('')
  const [password, setPassword] = useState('')
  const [draft, setDraft] = useState<Draft>()
  const [focus, setFocus] = useState('')
  const [check, setCheck] = useState<Preview>()
  const [dialog, setDialog] = useState<Intent>()
  const [busy, setBusy] = useState(false)
  const [status, setStatus] = useState('')
  const admin = session.principal === 'admin'
  const tree = useMemo(() => folderPaths(data?.folders ?? []), [data?.folders])
  const active = tree.paths.has(focus) ? focus : ''
  const account = data?.accounts.find((row) => row.principal === selected)
  const duplicate = name === 'admin' || data?.accounts.some((row) => row.principal === name)
  const ready = !!data && !error && admin && !busy
  const stale = !!draft && draft.base.revision !== account?.revision
  const locked = !ready || !tree.complete || !account?.revision || stale
  const user = draft?.user ?? account
  const edits = draft ? directChanges(draft.base, draft.user) : []
  const preview = !locked && check?.revision === account?.revision ? check : undefined
  const outdated =
    dialog &&
    dialog.action !== 'switch' &&
    (error || dialog.revision !== account?.revision || (dialog.action === 'create' && duplicate))
  const intent = outdated ? undefined : dialog

  useEffect(() => {
    if (outdated || error || (check && check.revision !== account?.revision)) {
      setCheck(undefined)
      setDialog(undefined)
      if (!busy) setStatus('原核对已失效，请刷新视图后重新核对。')
    }
  }, [account?.revision, check, outdated, error, busy])

  function resetDraft() {
    setDraft(undefined)
    setCheck(undefined)
    setStatus('')
  }
  function rename(value: string) {
    setName(value)
    setPassword('')
    setStatus('')
  }
  function select(next: string) {
    choose(next)
    setFocus('')
    setDialog(undefined)
    resetDraft()
    rename('')
  }
  function switchTo(next: string) {
    if (draft || name || password) setDialog({ action: 'switch', destination: next })
    else select(next)
  }
  function focusOn(id: string) {
    setFocus(id)
    setCheck(undefined)
    setStatus('')
  }
  function update(next: Grants) {
    const base = draft?.base ?? account!
    setDraft(directChanges(base, next).length ? { user: next, base } : undefined)
    setCheck(undefined)
    setStatus('')
  }
  function cancel() {
    if (dialog?.action === 'grant') setCheck(undefined)
    setDialog(undefined)
  }
  function ask(action: Action) {
    setDialog({ action, revision: account?.revision, check: preview })
  }
  async function handleFailure(reason: Failure, write: boolean) {
    const { status, code, message } = reason
    const uncertain = status === 0 || (status && status >= 500)
    if (uncertain || status === 409 || status === 404) await refetch()
    setStatus(
      write && uncertain ? '提交结果未知，请核对账号现状和审计记录，勿重复提交。' : (issueText[code ?? ''] ?? message),
    )
  }
  async function inspect(enable: boolean) {
    if (locked || !account || !user) return
    setCheck(undefined)
    setStatus('')
    setBusy(true)
    try {
      const result = await sendRequest<Preview>('accounts/preview', session, {
        user: grantsOf(enable ? account : user),
        folder_id: active,
        revision: account.revision,
      })
      if (!checkPreview(result, account, active, tree)) setStatus(partial)
      else if (enable) setDialog({ action: 'enable', revision: account.revision, check: result })
      else setCheck(result)
    } catch (e) {
      if (e instanceof TypeError) setStatus(partial)
      else await handleFailure(e as Failure, false)
    } finally {
      setBusy(false)
    }
  }
  async function confirm(secret: string) {
    if (!intent || busy) return
    const { action } = intent
    if (action === 'switch') return select(intent.destination!)
    const create = action === 'create'
    if (!ready || (create ? duplicate : !account)) return
    const principal = create ? name : selected
    const target = { principal, rights: [], folders: {} }
    let body: object = { action, user: target, revision: intent.revision }
    if (action === 'grant') {
      if (!preview || preview !== intent.check || !draft) return
      body = { ...body, user: grantsOf(draft.user), folder_id: active, confirmation: preview.confirmation }
    }
    if (create || action === 'password') body = { ...body, password: create ? password : secret }
    setBusy(true)
    setDialog(undefined)
    setPassword('')
    setCheck(undefined)
    setStatus('')
    try {
      await sendRequest('accounts', session, body)
      notifyTabs('accounts')
      const latest = await refetch()
      const updated = latest.data?.accounts.find((row) => row.principal === principal)
      if (action === 'grant') resetDraft()
      else if (
        draft &&
        !stale &&
        updated &&
        !latest.error &&
        directChanges(draft.base, updated).length === 0 &&
        JSON.stringify(data?.folders) === JSON.stringify(latest.data?.folders)
      ) {
        setDraft({ base: updated, user: draft.user })
      }
      if (create) select(principal)
      setStatus(latest.error ? '已提交，未能读取最新状态，请刷新视图。' : '账号已更新')
    } catch (e) {
      await handleFailure(e as Failure, true)
    } finally {
      setBusy(false)
    }
  }
  return {
    data,
    error,
    selected,
    name,
    password,
    account,
    user,
    tree,
    active,
    ready,
    busy,
    admin,
    locked,
    stale,
    base: draft?.base,
    edits,
    preview,
    intent,
    duplicate,
    status,
    ask,
    cancel,
    confirm,
    inspect,
    focusOn,
    update,
    rename,
    setPassword,
    switchTo,
    resetDraft,
  }
}
