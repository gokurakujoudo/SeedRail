import React, { useEffect, useImperativeHandle, useRef, useState } from 'react'
import type * as Monaco from 'monaco-editor'
import { createLclModel, getAnalysis } from './lcl_language'
import { bindNavigation } from './editor_navigation'
import type { ReferenceBridge } from './reference_links'
import type { SourceToken } from './lcl_scanner'
import { TemplateOutline } from './template_outline'
import { inspectReferences } from './reference_signatures'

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
export type FormatResult = { source: string } | { issue: 'duplicate' | 'external' | 'syntax' | 'unsafe'; line: number }
export type EditorActions = { formatSource: (submit: (source: string) => Promise<FormatResult>) => Promise<string> }
const formatWarnings = {
  duplicate: '重复定义，请先修正。',
  external: '包含外部引用，保留原顺序。',
  syntax: '请补全 LCL 语法后再格式化。',
  unsafe: '无法确认语义一致，保留原文。',
}

export function SourceEditor({
  value,
  original,
  mode,
  editable,
  update,
  actions,
  navigation,
  initialLine,
}: {
  value: string
  original: string
  mode: EditorMode
  editable: boolean
  update: (text: string) => void
  actions?: React.Ref<EditorActions>
  navigation?: ReferenceBridge
  initialLine?: number
}) {
  const bridge = useRef(navigation)
  bridge.current = navigation
  const host = useRef<HTMLDivElement>(null)
  const editorRef = useRef<Monaco.editor.IStandaloneCodeEditor | null>(null)
  const [keys, setKeys] = useState<SourceToken[]>([])
  const [line, setLine] = useState(1)
  const highlight = useRef<number>(0)
  const previousMark = useRef<Monaco.editor.IEditorDecorationsCollection | null>(null)
  const [failed, setFailed] = useState(false)
  const initial = useRef(value)
  initial.current = value
  const readOnly = useRef(!editable)
  readOnly.current = !editable
  useEffect(() => {
    // Preview requests lock the same model without discarding navigation or undo history.
    editorRef.current?.updateOptions({ readOnly: !editable })
  }, [editable])
  useEffect(() => {
    const model = editorRef.current?.getModel()
    const link = bridge.current
    if (!model || !link || !keys.length || !model.getValue().includes('groups')) {
      if (model && link) window.monaco.editor.setModelMarkers?.(model, 'seedrail-references', [])
      return
    }
    let cancelled = false
    const revision = model.getVersionId()
    void inspectReferences(link, getAnalysis(model)).then((issues) => {
      if (cancelled || model.isDisposed() || model.getVersionId() !== revision) return
      window.monaco.editor.setModelMarkers(
        model,
        'seedrail-references',
        issues.map((issue) => ({
          ...issue,
          source: 'SeedRail',
          severity: window.monaco.MarkerSeverity.Warning,
        })),
      )
    })
    return () => {
      cancelled = true
    }
  }, [keys, navigation?.desk.catalog])
  function revealKey(lineNumber: number, column: number) {
    const editor = editorRef.current
    if (!editor) return
    editor.revealLineInCenter(lineNumber)
    editor.setPosition({ lineNumber, column })
    editor.focus()
    setLine(lineNumber)
    window.clearTimeout(highlight.current)
    previousMark.current?.clear()
    previousMark.current = editor.createDecorationsCollection([
      {
        range: { startLineNumber: lineNumber, endLineNumber: lineNumber, startColumn: 1, endColumn: 1 },
        options: { isWholeLine: true, className: 'outlineTarget' },
      },
    ])
    highlight.current = window.setTimeout(() => {
      previousMark.current?.clear()
      previousMark.current = null
    }, 700)
  }
  useImperativeHandle(actions, () => ({
    async formatSource(submit) {
      const editor = editorRef.current
      const model = editor?.getModel()
      if (!editable || !editor || !model) return '编辑器尚未就绪。'
      const revision = model.getVersionId()
      const source = model.getValue()
      const result = await submit(source)
      if (editorRef.current !== editor || model.getVersionId() !== revision) return '编辑内容已变化，请重新格式化。'
      if ('issue' in result) {
        revealKey(result.line, 1)
        return '第 ' + result.line + ' 行 · ' + formatWarnings[result.issue]
      }
      if (source === result.source) return '已符合格式。'
      editor.pushUndoStop()
      editor.executeEdits('format-template', [{ range: model.getFullModelRange(), text: result.source }])
      editor.pushUndoStop()
      editor.focus()
      return ''
    },
  }))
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
          readOnly: readOnly.current,
          quickSuggestions: { other: true, strings: true, comments: false },
          renderValidationDecorations: 'on' as const,
          tabSize: 4,
          wordWrap: 'off' as const,
        }
        const model = createLclModel(monaco, initial.current, mode === '编辑' ? setKeys : undefined)
        if (mode === '编辑') {
          const control = editor.create(host.current!, { ...options, model })
          editorRef.current = control
          const unbind = bindNavigation(control, model, () => bridge.current, revealKey)
          if (initialLine) revealKey(initialLine, 1)
          control.onDidChangeCursorPosition(({ position }) => setLine(position.lineNumber))
          control.onDidScrollChange(({ scrollTopChanged }) => {
            const top = control.getVisibleRanges()[0]
            if (scrollTopChanged && top) setLine(top.startLineNumber)
          })
          control.onDidChangeModelContent(() => update(model.getValue()))
          release = () => {
            unbind()
            window.clearTimeout(highlight.current)
            previousMark.current = null
            editorRef.current = null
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
  }, [mode, original, update, mode === '编辑' ? null : value])
  return failed ? (
    <p role="alert">编辑器资源加载失败，请检查 Management 安装包。</p>
  ) : mode === '编辑' ? (
    <div className="editorBody">
      <TemplateOutline
        keys={keys}
        line={line}
        jump={(key) => {
          // The outline can briefly predate an edit. Never navigate using the previous line number.
          const model = editorRef.current?.getModel()
          const live = model && getAnalysis(model).keys.find((candidate) => candidate.text === key.text)
          if (live) revealKey(live.line, live.start + 1)
        }}
      />
      <div ref={host} className="codeSurface" />
    </div>
  ) : (
    <div ref={host} className="codeSurface" />
  )
}
