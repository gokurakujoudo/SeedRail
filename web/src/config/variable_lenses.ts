import type * as Monaco from 'monaco-editor'
import type { SourceToken } from './lcl_scanner'
import type { VariableEntry, VariableIndex } from './variable_references'
import './variable_lenses.css'

type Editor = Monaco.editor.IStandaloneCodeEditor
type Jump = (from: SourceToken, to: SourceToken) => void
const countHeight = 17
const rowHeight = 23

function createRow(model: Monaco.editor.ITextModel, use: SourceToken) {
  const row = document.createElement('button')
  const location = document.createElement('span')
  const context = document.createElement('code')
  const symbol = document.createElement('mark')
  const line = model.getLineContent(use.line)
  row.type = 'button'
  row.className = 'variableUse'
  row.dataset.line = String(use.line)
  row.dataset.column = String(use.start + 1)
  location.textContent = use.line + ':' + (use.start + 1)
  symbol.textContent = use.text
  const before = line.slice(Math.max(0, use.start - 55), use.start).trimStart()
  const after = use.start + use.text.length
  context.append((use.start > 55 ? '…' : '') + before, symbol, line.slice(after, after + 120))
  row.append(location, context)
  return row
}

export function bindVariableLenses(
  control: Editor,
  model: Monaco.editor.ITextModel,
  readIndex: () => VariableIndex,
  jump: Jump,
) {
  const zones = new Map<string, () => void>()
  let active: (() => void) | undefined
  let timer: number
  let dirty = false
  function installZone(accessor: Monaco.editor.IViewZoneChangeAccessor, name: string, { key, uses }: VariableEntry) {
    const host = document.createElement('div')
    const toggle = document.createElement('button')
    const list = document.createElement('div')
    host.className = 'variableLens'
    host.onmousedown = (event) => event.stopPropagation()
    host.dataset.symbol = name
    toggle.type = 'button'
    toggle.className = 'variableCount'
    toggle.textContent = uses.length + ' 处引用'
    toggle.disabled = !uses.length
    toggle.title = name + ' · 当前文件 · Shift+F12'
    toggle.setAttribute('aria-label', name + ' · ' + toggle.textContent)
    toggle.setAttribute('aria-expanded', 'false')
    list.className = 'variableList'
    host.append(toggle, list)
    const zone: Monaco.editor.IViewZone = {
      afterLineNumber: key.line - 1,
      domNode: host,
      heightInPx: countHeight,
      suppressMouseDown: true,
    }
    const id = accessor.addZone(zone)
    // Monaco hides decorative zones from screen readers. Here the zone contains real buttons.
    host.closest('.view-zones')?.removeAttribute('aria-hidden')
    function resize(open: boolean) {
      toggle.setAttribute('aria-expanded', String(open))
      zone.heightInPx = countHeight + (open ? Math.min(uses.length, 5) * rowHeight : 0)
      control.changeViewZones((access) => access.layoutZone(id))
    }
    function closeList() {
      active = undefined
      list.replaceChildren()
      resize(false)
    }
    function showList() {
      if (dirty || !uses.length) return
      active?.()
      active = closeList
      for (const use of uses) {
        const row = createRow(model, use)
        row.onclick = () => {
          if (dirty) return
          closeList()
          jump(key, use)
        }
        list.append(row)
      }
      resize(true)
      control.revealLineInCenter(key.line)
      control.render?.(true)
      list.scrollTop = 0
      list.querySelector('button')!.focus({ preventScroll: true })
    }
    toggle.onclick = () => (active === closeList ? closeList() : showList())
    host.onkeydown = (event) => {
      event.stopPropagation()
      if (event.key === 'Escape') {
        if (active === closeList) closeList()
        control.focus()
      } else if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
        event.preventDefault()
        const item = event.target as HTMLElement
        const next = event.key === 'ArrowDown' ? item.nextElementSibling : item.previousElementSibling
        if (item === toggle) list.querySelector('button')?.focus()
        else if (next instanceof HTMLButtonElement) next.focus()
        else if (event.key === 'ArrowUp') toggle.focus()
      }
    }
    return { id, showList }
  }

  let ids: string[] = []
  function refreshLenses(dispose = false) {
    dirty = false
    zones.clear()
    active = undefined
    control.changeViewZones((access) => {
      for (const id of ids) access.removeZone(id)
      ids = []
      if (dispose) return
      for (const [name, entry] of readIndex().declarations) {
        const { id, showList } = installZone(access, name, entry)
        ids.push(id)
        zones.set(name, showList)
      }
    })
  }
  refreshLenses()
  const listener = model.onDidChangeContent((event) => {
    dirty = true
    window.clearTimeout(timer)
    if (event?.isFlush) return refreshLenses()
    timer = window.setTimeout(refreshLenses, 180)
  })
  return {
    showReferences(line: number, column: number) {
      if (dirty) return false
      const { declarations, findSite } = readIndex()
      const site = findSite(line, column)
      for (const [name, { key }] of declarations) {
        if (site ? key === site.target : key.line === line && column <= key.start + key.text.length) {
          zones.get(name)?.()
          return true
        }
      }
      return false
    },
    dispose() {
      window.clearTimeout(timer)
      listener.dispose()
      refreshLenses(true)
    },
  }
}
