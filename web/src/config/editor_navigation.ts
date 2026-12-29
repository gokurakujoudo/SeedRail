import type * as Monaco from 'monaco-editor'
import { scanLine } from './lcl_scanner'
import { bridges, locateTask, resolveLink, type ReferenceBridge } from './reference_links'

type Position = Monaco.IPosition
type Reveal = (line: number, column: number) => void
type Mark = Monaco.editor.IEditorDecorationsCollection

export function bindNavigation(
  control: Monaco.editor.IStandaloneCodeEditor,
  model: Monaco.editor.ITextModel,
  current: () => ReferenceBridge | undefined,
  reveal: Reveal,
) {
  bridges.set(model, current)
  const back: Mark[] = []
  const forward: Mark[] = []
  let hovered: Position | undefined
  let mark: Mark | undefined
  let markedRange: Monaco.IRange | undefined
  // Empty decorations move with their text when the user edits a definition above the reference.
  function remember({ lineNumber, column }: Position) {
    return control.createDecorationsCollection([
      {
        range: { startLineNumber: lineNumber, endLineNumber: lineNumber, startColumn: column, endColumn: column },
        options: {},
      },
    ])
  }
  function discard(history: Mark[]) {
    for (const point of history) point.clear()
    history.length = 0
  }
  function resolve(position: Position) {
    const bridge = current()
    if (!bridge) return
    const template = bridge.template || bridge.desk.template
    const source = model.getValue()
    const link = resolveLink(source, position.lineNumber, position.column, template)
    if (!link) return
    const local = link.template === template
    const line = local ? (link.line ?? locateTask(source, link.task)) : 0
    const file = !local && bridge.desk.catalog.files.find((f) => f.template === link.template)
    const allowed = local ? !!line : !bridge.historical && file && file.published && !file.disabled
    return { bridge, link, line, allowed }
  }
  function navigate(position: Position, reverse: boolean, mouse = false) {
    const match = resolve(position)
    if (mouse && !match?.allowed) return false
    if (!match || (reverse && match.link.line)) {
      if (!mouse) current()?.jump({ template: '', task: '' }, reverse)
      return false
    }
    if (match.line && !reverse) {
      match.bridge.cancelPending?.()
      back.push(remember(position))
      if (back.length > 100) back.shift()?.clear()
      discard(forward)
      reveal(match.line, 1)
    } else match.bridge.jump(match.link, reverse)
    return true
  }
  function revisit(from: Mark[], to: Mark[]) {
    const here = control.getPosition()
    if (!here || !from.length) return
    const previous = from.pop()!
    const destination = previous.getRange(0)?.getStartPosition()
    previous.clear()
    if (!destination) return
    current()?.cancelPending?.()
    to.push(remember(here))
    reveal(destination.lineNumber, destination.column)
  }
  control.onKeyDown?.((event) => {
    const key = event.browserEvent.key
    if (key === 'F12') {
      const position = control.getPosition()
      if (position) navigate(position, event.shiftKey)
    } else if (event.altKey && key === 'ArrowLeft') {
      revisit(back, forward)
    } else if (event.altKey && key === 'ArrowRight') {
      revisit(forward, back)
    } else return
    event.preventDefault()
    event.stopPropagation()
  })

  function clearMark() {
    mark?.clear()
    mark = undefined
    markedRange = undefined
  }
  function resetPointer() {
    clearMark()
    hovered = undefined
  }
  function highlight(modifier: boolean) {
    if (!modifier || !hovered) return clearMark()
    const { lineNumber, column } = hovered
    if (
      markedRange &&
      lineNumber === markedRange.startLineNumber &&
      column >= markedRange.startColumn &&
      column < markedRange.endColumn
    )
      return
    clearMark()
    if (!resolve(hovered)?.allowed) return
    const token = scanLine(model.getLineContent(lineNumber)).find(
      (t) => t.start < column && column <= t.start + t.text.length,
    )
    if (!token) return
    const startColumn = token.start + 1
    markedRange = {
      startLineNumber: lineNumber,
      endLineNumber: lineNumber,
      startColumn,
      endColumn: startColumn + token.text.length,
    }
    mark = control.createDecorationsCollection([
      {
        range: markedRange,
        options: { inlineClassName: 'definitionLink' },
      },
    ])
  }
  function modifier(event: KeyboardEvent) {
    if (event.key === 'Control' || event.key === 'Meta') highlight(event.ctrlKey || event.metaKey)
  }
  function textPosition(target: Monaco.editor.IMouseTarget | null) {
    if (target?.type === window.monaco.editor.MouseTargetType.CONTENT_TEXT) return target.position
  }
  function follow(event: MouseEvent) {
    if (event.button || !(event.ctrlKey || event.metaKey)) return
    const position = textPosition(control.getTargetAtClientPoint(event.clientX, event.clientY))
    if (!position || !navigate(position, false, true)) return
    event.preventDefault()
    event.stopPropagation()
    resetPointer()
  }
  const node = control.getDomNode?.()
  if (node) {
    // Intercept Ctrl-click before Monaco can add a second cursor or move the source selection.
    node.addEventListener('mousedown', follow, true)
    control.onMouseMove(({ target, event }) => {
      hovered = textPosition(target)
      highlight(event.ctrlKey || event.metaKey)
    })
    control.onMouseLeave(resetPointer)
    control.onDidScrollChange(resetPointer)
    control.onDidChangeModelContent(resetPointer)
    window.addEventListener('keydown', modifier, true)
    window.addEventListener('keyup', modifier, true)
    window.addEventListener('blur', resetPointer)
  }
  return () => {
    resetPointer()
    discard(back)
    discard(forward)
    bridges.delete(model)
    node?.removeEventListener('mousedown', follow, true)
    window.removeEventListener('keydown', modifier, true)
    window.removeEventListener('keyup', modifier, true)
    window.removeEventListener('blur', resetPointer)
  }
}
