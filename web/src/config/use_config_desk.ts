import { useCallback, useContext, useEffect, useState } from 'react'
import { SessionContext, canAccess, notifyTabs } from '../desk_client'
import {
  ConfigCatalog,
  ConfigRevision,
  PreviewReport,
  HistoryRows,
  CommitReceipt,
  FileMap,
  requestConfig,
} from './config_client'
import type { EditorMode } from './source_editor'

const empty: ConfigRevision = { original: {}, files: {}, revision: 0, parent: '', base: '', evidence: {} }

export function useConfigDesk() {
  const session = useContext(SessionContext),
    editable = canAccess(session, 'config_edit')
  const [catalog, setCatalog] = useState<ConfigCatalog>()
  const [revision, setRevision] = useState(empty),
    [draft, setDraft] = useState('')
  const [files, setFiles] = useState<FileMap>({}),
    [path, setPath] = useState('')
  const [comparison, setComparison] = useState<FileMap>({}),
    [against, setAgainst] = useState('')
  const [mode, setMode] = useState<EditorMode>('编辑'),
    [history, setHistory] = useState<HistoryRows>()
  const [report, setReport] = useState<PreviewReport>(),
    [message, setMessage] = useState(''),
    [pending, setPending] = useState('')
  const [busy, setBusy] = useState(false),
    [error, setError] = useState(''),
    [notice, setNotice] = useState('')
  const [filename, setFilename] = useState('')
  const dirty = JSON.stringify(files) !== JSON.stringify(revision.files)
  const changed = [...new Set([...Object.keys(revision.original), ...Object.keys(files)])].filter(
    (p) => revision.original[p] !== files[p],
  )
  const callConfig = <T>(action: string, body: object = {}) =>
    requestConfig<T>(session, action, { repo: catalog?.repo, ...body })
  const applyText = useCallback(
    (text: string) => {
      setFiles((old) => ({ ...old, [path]: text }))
      setReport(undefined)
    },
    [path],
  )
  const current = { draft, base: revision.base, revision: revision.revision, commit: revision.parent }
  const selected = catalog?.drafts.find((d) => d.id === draft)
  const stale = Boolean(draft && (catalog?.base !== revision.base || selected?.revision !== revision.revision))
  function selectFile(name: string) {
    setPath(name)
    setFilename(name)
    setMode('编辑')
    setHistory(undefined)
  }
  function showRevision(view: ConfigRevision, id: string) {
    setRevision(view)
    setFiles(view.files)
    setComparison(view.original)
    setAgainst('')
    setDraft(id)
    setMessage('')
    setReport(undefined)
    setPending('')
    selectFile(Object.keys(view.files)[0] || '')
  }
  async function performAction(action: () => Promise<void>) {
    setBusy(true)
    setError('')
    setNotice('')
    try {
      await action()
    } catch (e) {
      const issue = (e as Error).message
      if (issue === 'unknown_config_request') {
        setPending('')
        setReport(undefined)
        setError('没有提交记录，请重新验证后再确认。')
      } else setError(issue)
    } finally {
      setBusy(false)
    }
  }
  async function refreshCatalog() {
    const data = await callConfig<ConfigCatalog>('status')
    setCatalog(data)
    return data
  }
  async function browseVersion(commit: string, repo = catalog!.repo) {
    const { files } = await callConfig<{ files: FileMap }>('browse', { commit, repo })
    showRevision({ ...empty, files, original: files, parent: commit, base: commit }, '')
  }
  async function openDraft(id: string) {
    const view = await callConfig<ConfigRevision>('open', { draft: id })
    showRevision(view, id)
  }
  useEffect(() => {
    void performAction(async () => {
      const data = await refreshCatalog()
      await browseVersion(data.base, data.repo)
    })
  }, [])
  useEffect(() => {
    const refresh = () => void refreshCatalog().catch((e) => setError(e.message))
    const channel = typeof BroadcastChannel === 'undefined' ? undefined : new BroadcastChannel('seedrail')
    if (channel)
      channel.onmessage = (e) => {
        if (e.data === 'config') refresh()
      }
    window.addEventListener('refresh-config', refresh)
    const timer = setInterval(refresh, 30000)
    return () => {
      channel?.close()
      clearInterval(timer)
      window.removeEventListener('refresh-config', refresh)
    }
  }, [catalog?.repo])
  useEffect(() => {
    if (!dirty) return
    function warnUser(e: BeforeUnloadEvent) {
      e.preventDefault()
      e.returnValue = true
    }
    function guardLink(e: MouseEvent) {
      if ((e.target as Element).closest('a') && !confirm('离开将丢失未保存的修改，继续吗？')) e.preventDefault()
    }
    window.addEventListener('beforeunload', warnUser)
    document.addEventListener('click', guardLink)
    return () => {
      window.removeEventListener('beforeunload', warnUser)
      document.removeEventListener('click', guardLink)
    }
  }, [dirty])
  function switchVersion(action: () => Promise<void>) {
    if (!dirty || confirm('切换版本将丢失未保存的修改，继续吗？')) void performAction(action)
  }
  async function forkDraft() {
    const { draft } = await callConfig<{ draft: string }>('create', { commit: revision.parent, base: catalog!.base })
    await refreshCatalog()
    await openDraft(draft)
  }
  async function saveDraft(action: string) {
    const { revision: next } = await callConfig<{ revision: number }>(action, { ...current, files })
    const saved = action === 'save' ? files : revision.original
    setRevision({ ...revision, revision: next, files: saved, evidence: {} })
    setFiles(saved)
    setReport(undefined)
    setNotice(action === 'save' ? '草稿已保存，请重新验证' : '已放弃修改')
    if (!(path in saved)) selectFile(Object.keys(saved)[0] || '')
    await refreshCatalog()
    notifyTabs('config')
  }
  function editPath(create: boolean) {
    const name = filename.trim()
    if (!name || name in files) {
      setError('请填写未使用的配置路径')
      return
    }
    const updated = { ...files }
    if (!create) delete updated[path]
    updated[name] = create ? '__LCL_VERSION__: 1\n' : files[path]
    setFiles(updated)
    setReport(undefined)
    selectFile(name)
  }
  async function confirmCommit(id: string, lookup: boolean) {
    setPending(id)
    const receipt = await callConfig<CommitReceipt>(
      lookup ? 'receipt' : 'commit',
      lookup ? { request_id: id } : { ...current, request_id: id, proof: report!.proof, message },
    )
    if (receipt.status === 'committed') {
      await openDraft(receipt.draft)
      setNotice('已提交，未发布 · ' + receipt.target.slice(0, 12))
    } else if (receipt.status === 'not_committed') {
      setPending('')
      setNotice('确认未提交，请重新验证')
      setReport(undefined)
    } else setNotice('支线状态不明，已暂停提交')
    await refreshCatalog()
    notifyTabs('config')
  }
  const request = pending || selected?.pending
  const options = Object.entries(catalog?.branches || {})
  const compareVersion = async (commit: string) => {
    const other =
      commit === 'latest'
        ? (await callConfig<ConfigRevision>('open', { draft })).files
        : commit
          ? (await callConfig<{ files: FileMap }>('browse', { commit })).files
          : revision.original
    setComparison(other)
    setAgainst(commit)
    setMode('并排')
  }
  const content = mode === '追溯' ? revision.original : files
  return {
    draft,
    revision,
    mode,
    editable,
    update: applyText,
    report,
    current,
    selectFile,
    switchVersion,
    callConfig,
    options,
    stale,
    against,
    request,
    openDraft,
    catalog,
    dirty,
    changed,
    filename,
    setFilename,
    compareVersion,
    message,
    setMessage,
    showNotice: notice,
    busy,
    error,
    performAction,
    forkDraft,
    saveDraft,
    editPath,
    confirmCommit,
    files,
    path,
    comparison,
    setMode,
    history,
    setHistory,
    setReport,
    browseVersion,
    content,
  }
}
