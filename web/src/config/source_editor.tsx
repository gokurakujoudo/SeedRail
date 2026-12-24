import React, { useEffect, useRef, useState } from 'react'
import type * as Monaco from 'monaco-editor'
import { createLclModel } from './lcl_language'

type MonacoLoader = {
  config: (options: object) => void
  (deps: string[], success: () => void, failure: () => void): void
}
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
export type EditorMode = '编辑' | '并排' | '统一'

export function SourceEditor({
  value,
  original,
  mode,
  editable,
  update,
}: {
  value: string
  original: string
  mode: EditorMode
  editable: boolean
  update: (text: string) => void
}) {
  const host = useRef<HTMLDivElement>(null)
  const [failed, setFailed] = useState(false)
  const initial = useRef(value)
  initial.current = value
  useEffect(() => {
    let cancelled = false,
      release = () => {}
    loadEditor()
      .then((monaco) => {
        if (cancelled) return
        const { editor } = monaco
        const options = {
          theme: 'seedrail-lcl',
          automaticLayout: true,
          minimap: { enabled: false },
          fontSize: 13,
          lineHeight: 20,
          lineNumbersMinChars: 3,
          occurrencesHighlight: 'off' as const,
          scrollBeyondLastLine: false,
          ariaLabel: '模板源码',
          readOnly: !editable,
          quickSuggestions: { other: true, strings: true, comments: false },
          renderValidationDecorations: 'on' as const,
          tabSize: 2,
          wordWrap: 'off' as const,
        }
        const model = createLclModel(monaco, initial.current)
        if (mode === '编辑') {
          const control = editor.create(host.current!, { ...options, model })
          control.onDidChangeModelContent(() => update(model.getValue()))
          release = () => {
            control.dispose()
            model.dispose()
          }
        } else {
          const before = createLclModel(monaco, original)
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
  return failed ? (
    <p role="alert">编辑器资源加载失败，请检查 Management 安装包。</p>
  ) : (
    <div ref={host} className="codeSurface" />
  )
}
