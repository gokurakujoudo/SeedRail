import { afterEach, expect, it, vi } from 'vitest'
import { bindVariableLenses } from '../../src/config/variable_lenses'
import { indexVariables } from '../../src/config/variable_references'

const source = [
  'parameters.book.display_title: "Book"',
  'parameters.book.type: "str"',
  'id: f"account-{book}"',
  'unused: False',
  'tasks.load.argv: ["load", book, id, f"<b>{book}</b>"]',
  'tasks.save.argv: ["save", book, f"{book}", book]',
].join('\n')

function openLenses() {
  const zones = new Map<string, any>()
  let text = source
  let serial = 0
  let change: () => void
  const dispose = vi.fn()
  const editor = {
    revealLineInCenter: vi.fn(),
    focus: vi.fn(),
    changeViewZones: (handler) =>
      handler({
        addZone: (zone) => {
          const id = String(++serial)
          zones.set(id, zone)
          document.body.append(zone.domNode)
          return id
        },
        removeZone: (id) => {
          zones.get(id).domNode.remove()
          zones.delete(id)
        },
        layoutZone: vi.fn(),
      }),
  }
  const model = {
    getLineContent: (line) => text.split('\n')[line - 1],
    onDidChangeContent: (cb) => {
      change = cb
      return { dispose }
    },
  }
  const jump = vi.fn()
  const lenses = bindVariableLenses(editor as any, model as any, () => indexVariables(text), jump)
  const update = (next: string) => {
    text = next
    change()
  }
  const button = (name: string) => document.querySelector<HTMLButtonElement>('[data-symbol="' + name + '"] button')!
  const rows = () => Array.from(document.querySelectorAll<HTMLButtonElement>('button.variableUse'))
  return { button, rows, editor, zones, jump, dispose, lenses, update }
}

afterEach(() => {
  document.body.replaceChildren()
  vi.useRealTimers()
})

it('places one count above the first declaration, expands a bounded list, and follows an exact occurrence', () => {
  const { button, rows, editor, zones, jump, dispose, lenses } = openLenses()
  expect([...zones.values()].map((z) => z.afterLineNumber)).toEqual([0, 2, 3])
  expect(button('book').textContent).toBe('6 处引用')
  expect(button('unused').disabled).toBe(true)
  expect(lenses.showReferences(5, 1)).toBe(false)
  expect(lenses.showReferences(2, 1)).toBe(false)
  expect(lenses.showReferences(2, 13)).toBe(true)
  expect(rows()).toHaveLength(6)
  expect(lenses.showReferences(1, 2)).toBe(true)
  expect(rows().length).toBe(6)
  expect(rows()[2].querySelector('b')).toBeNull()
  expect(rows()[2].querySelector('mark')?.textContent).toBe('book')
  expect(document.activeElement).toBe(rows()[0])
  rows()[0].dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowDown', bubbles: true }))
  expect(document.activeElement).toBe(rows()[1])
  rows()[1].dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowUp', bubbles: true }))
  rows()[0].dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowUp', bubbles: true }))
  expect(document.activeElement).toBe(button('book'))
  button('book').dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowDown', bubbles: true }))
  expect(document.activeElement).toBe(rows()[0])
  expect(zones.get('1').heightInPx).toBe(17 + 5 * 23)
  button('id').click()
  expect(button('book').getAttribute('aria-expanded')).toBe('false')
  expect(rows()).toHaveLength(1)
  rows()[0].dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))
  expect(editor.focus).toHaveBeenCalledOnce()
  expect(rows()).toHaveLength(0)
  button('book').click()
  rows()[2].click()
  expect(jump).toHaveBeenCalledWith(
    expect.objectContaining({ line: 1 }),
    expect.objectContaining({ line: 5, start: source.split('\n')[4].lastIndexOf('book') }),
  )
  expect(rows()).toHaveLength(0)
  lenses.dispose()
  expect(dispose).toHaveBeenCalledOnce()
  expect(zones.size).toBe(0)
})

it('rebuilds counts after edits and refuses to jump to a stale line while typing', () => {
  vi.useFakeTimers()
  const { button, rows, zones, jump, lenses, update } = openLenses()
  expect(lenses.showReferences(3, source.split('\n')[2].indexOf('book') + 1)).toBe(true)
  button('book').click()
  expect(rows()).toHaveLength(0)
  button('book').click()
  update('parameters.book.type: "str"\ntasks.close.argv: ["close", book]')
  rows()[0].click()
  expect(lenses.showReferences(1, 1)).toBe(false)
  expect(jump).not.toHaveBeenCalled()
  vi.runAllTimers()
  expect(zones.size).toBe(1)
  expect(button('book').textContent).toBe('1 处引用')
  update('')
  lenses.dispose()
  vi.runAllTimers()
  expect(zones.size).toBe(0)
})
