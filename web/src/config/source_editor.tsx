import React, { useEffect, useRef, useState } from 'react'
import type * as Monaco from 'monaco-editor'
import { HistoryRows } from './config_client'

type MonacoLoader = { config: (options: object) => void; (deps: string[], success: () => void, failure: () => void): void }
declare global {
  interface Window {
    monaco: typeof Monaco
    require: MonacoLoader
  }
}
let loading: Promise<typeof Monaco> | undefined
function loadEditor() {
  if (window.monaco?.editor) return Promise.resolve(window.monaco)
  if (!loading)
    loading = new Promise((resolve, reject) => {
      const script = document.createElement('script')
      script.src = '/assets/vs/loader.js'
      script.onerror = () => {
        loading = undefined
        reject()
      }
      script.onload = () => {
        Object.assign(window, { MonacoEnvironment: { getWorkerUrl: () => '/assets/editor_worker.js' } })
        window.require.config({ paths: { vs: '/assets/vs' } })
        window.require(
          ['vs/editor/editor.main'],
          () => resolve(window.monaco),
          () => {
            loading = undefined
            reject()
          },
        )
      }
      document.head.append(script)
    })
  return loading
}
export type EditorMode = '编辑' | '并排' | '统一' | '追溯'

export function SourceEditor({
  value,
  original,
  mode,
  editable,
  update,
  history,
}: {
  value: string
  original: string
  mode: EditorMode
  editable: boolean
  update: (text: string) => void
  history?: HistoryRows
}) {
  const host = useRef<HTMLDivElement>(null)
  const [failed, setFailed] = useState(false)
  const initial = useRef(value)
  initial.current = value
  useEffect(() => {
    if (mode === '追溯') return
    let cancelled = false,
      release = () => {}
    loadEditor()
      .then(({ editor }) => {
        if (cancelled) return
        const options = {
          automaticLayout: true,
          minimap: { enabled: false },
          fontSize: 14,
          occurrencesHighlight: 'off' as const,
          scrollBeyondLastLine: false,
          ariaLabel: '模板源码',
          readOnly: !editable,
          tabSize: 2,
          wordWrap: 'off' as const,
        }
        const model = editor.createModel(initial.current, 'plaintext')
        if (mode === '编辑') {
          const control = editor.create(host.current!, { ...options, model })
          control.onDidChangeModelContent(() => update(model.getValue()))
          release = () => {
            control.dispose()
            model.dispose()
          }
        } else {
          const before = editor.createModel(original, 'plaintext')
          const diff = editor.createDiffEditor(host.current!, {
            ...options,
            readOnly: true,
            renderSideBySide: mode === '并排',
            ignoreTrimWhitespace: false,
          })
          diff.setModel({ original: before, modified: model })
          release = () => {
            diff.setModel(null)
            diff.dispose()
            before.dispose()
            model.dispose()
          }
        }
      })
      .catch(() => setFailed(true))
    return () => {
      cancelled = true
      release()
    }
  }, [mode, original, editable && mode === '编辑', update, mode === '编辑' ? null : value])
  if (mode === '追溯')
    return (
      <div className="lineHistory">
        {value.split(/\r?\n/).map((text, i) => (
          <pre key={i}>
            <b>
              {history?.commits[i]?.slice(0, 8)}　{history?.blame[i]}
            </b>
            {i + 1}　{text}
          </pre>
        ))}
      </div>
    )
  return failed ? (
    <p role="alert">编辑器资源加载失败，请检查 Management 安装包。</p>
  ) : (
    <div ref={host} className="codeSurface" />
  )
}
