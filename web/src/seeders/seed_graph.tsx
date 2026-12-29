import React, { useContext, useEffect, useState } from 'react'
import { Network } from 'lucide-react'
import { sendRequest, SessionContext, type TaskKey } from '../desk_client'
import { InteractiveDag, type DiagramItem } from '../grid/interactive_dag'
import { openInstance } from '../document_navigation'

type GraphResult = {
  source: string
  items: { key: TaskKey; parents: TaskKey[]; name: string | null; version: number | null }[]
  restricted: boolean
  incomplete: string[]
}

type GraphProps = {
  query?: string
  hint: string
  source?: string
  picked: Set<string>
  toggle: (name: string) => void
  reject?: (error: unknown) => void
}

export function SeedGraph({ query, hint, picked, toggle, source, reject }: GraphProps) {
  const session = useContext(SessionContext)
  const invalidate = React.useEffectEvent((error: unknown) => reject?.(error))
  const [result, setResult] = useState<{ query: string; graph?: GraphResult; error?: string }>()
  const [refresh, reload] = useState(0)
  // The binding survives idle-time updates, but is replaced on logout or a grant change.
  useEffect(() => {
    setResult(undefined)
    if (!query) return
    const controller = new AbortController()
    const { signal } = controller
    // Let a date or expression edit settle before starting the isolated evaluator.
    const timer = setTimeout(async () => {
      try {
        const body = { ...JSON.parse(query), request_id: crypto.randomUUID() }
        const graph = await sendRequest<GraphResult>('seeders/graph', session, body, signal)
        if (signal.aborted) return
        if (source && graph.source !== source) {
          const message = '运行库已更换，请返回列表重新选择'
          session.access?.invalidate(message, true)
          throw Error(message)
        }
        setResult({ query, graph })
      } catch (error) {
        if (signal.aborted) return
        const { code, message } = error as Error & { code?: string }
        if (code === 'series_changed' || code === 'folder_conflict') invalidate(error)
        else setResult({ query, error: message })
      }
    }, 400)
    return () => {
      clearTimeout(timer)
      controller.abort()
    }
  }, [query, source, session.tab, session.lifetime, refresh])

  const current = query === result?.query ? result : undefined
  const graph = current?.graph
  if (!graph?.items.length)
    return (
      <div className="seedGraphHint" aria-live="polite">
        <Network size={22} />
        {current?.error ? (
          <>
            <b>暂时无法显示依赖图，仍可在列表中选择任务</b>
            <span>{current.error}</span>
            <button type="button" onClick={() => reload(refresh + 1)}>
              重试加载
            </button>
          </>
        ) : (
          <span>{hint || '正在读取依赖关系…'}</span>
        )}
      </div>
    )
  const nodes: DiagramItem[] = graph.items.map(({ name, key, parents, version }) => {
    const onOpen = version != null ? () => openInstance(key, graph.source, version) : undefined
    if (!name) return { key, parents, onOpen, caption: parents.length ? '直接下游 · 只读' : '直接上游 · 只读' }
    const selected = picked.has(name)
    return {
      key,
      parents,
      selected,
      onOpen,
      caption: graph.incomplete.includes(name) ? '依赖未完整解析' : selected ? '已选' : '未选',
      onSelect: () => toggle(name),
    }
  })
  return (
    <div className="seedGraphFrame">
      {(graph.restricted || !!graph.incomplete.length) && (
        <small className="seedGraphWarning">
          {graph.restricted && '部分依赖超出可见范围。'}
          {!!graph.incomplete.length && '依赖未完整解析 · ' + graph.incomplete.join('、')}
        </small>
      )}
      <InteractiveDag nodes={nodes} label="选择登记任务" className="seedDag" fitInitially />
    </div>
  )
}
