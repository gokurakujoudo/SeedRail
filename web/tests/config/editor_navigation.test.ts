import { afterEach, expect, it, vi } from 'vitest'
import { bindNavigation } from '../../src/config/editor_navigation'

const lines = [
  'parameters.book.type: "str"',
  'demo: (a) -> [a]',
  'tasks.check.argv: demo(book)',
  'tasks.close.depends: tasks.check',
  'tasks.close.depends: groups.market(book).prices',
  '# tasks.check',
  'tasks.old.depends: tasks.gone',
  'tasks.early.depends: groups.hidden().prices',
  'tasks.ask.argv: [f"Run {book} with {demo(book)}"]',
  'describe: (book) -> f"value: {book}"',
]

function openEditor(historical = false) {
  const node = document.createElement('div')
  const jump = vi.fn()
  const cancelPending = vi.fn()
  const show = vi.fn()
  const clear = vi.fn()
  const events: Record<string, Function> = {}
  const position = { lineNumber: 4, column: 25 }
  const move = (lineNumber: number, word: string, ctrlKey = false, type = 6) => {
    const column = lines[lineNumber - 1].indexOf(word) + 1
    const target = { type, position: { lineNumber, column } }
    events.move({ target, event: { ctrlKey } })
    return target
  }
  const desk = { template: 'nav', catalog: { files: [{ template: 'market', published: 'active' }] } }
  const tracked: { lineNumber: number; column: number }[] = []
  const editor = {
    getPosition: () => position,
    getDomNode: () => node,
    getTargetAtClientPoint: vi.fn(),
    onMouseMove: (cb) => (events.move = cb),
    onMouseLeave: (cb) => (events.leave = cb),
    onKeyDown: (cb) => (events.key = cb),
    onDidScrollChange: (cb) => (events.scroll = cb),
    onDidChangeModelContent: (cb) => (events.edit = cb),
    createDecorationsCollection: show.mockImplementation(([{ range }]) => {
      const point = { lineNumber: range.startLineNumber, column: range.startColumn }
      tracked.push(point)
      return { clear, getRange: () => ({ getStartPosition: () => point }) }
    }),
  }
  const reveal = vi.fn((lineNumber, column) => Object.assign(position, { lineNumber, column }))
  const model = {
    getValue: () => lines.join('\n'),
    getLineContent: (n: number) => lines[n - 1],
  }
  vi.stubGlobal('monaco', { editor: { MouseTargetType: { CONTENT_TEXT: 6 } } })
  const dispose = bindNavigation(
    editor as any,
    model as any,
    () => ({ desk: desk as any, jump, historical, cancelPending }),
    reveal,
  )
  const press = (key: string, altKey = false) => {
    const preventDefault = vi.fn()
    events.key({ browserEvent: { key, altKey }, altKey, preventDefault, stopPropagation: vi.fn(), shiftKey: false })
    return preventDefault
  }
  const click = (target, options: MouseEventInit = { ctrlKey: true }) => {
    editor.getTargetAtClientPoint.mockReturnValue(target)
    return node.dispatchEvent(new MouseEvent('mousedown', { cancelable: true, ...options }))
  }
  return { click, dispose, events, jump, move, position, press, reveal, show, clear, tracked, cancelPending }
}
afterEach(() => vi.unstubAllGlobals())

it('tracks the hovered token even if Ctrl is pressed after the mouse stopped', () => {
  const { move, show, clear, events, dispose } = openEditor()
  move(4, 'check')
  expect(show).not.toHaveBeenCalled()
  window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Control', ctrlKey: true }))
  const mark = show.mock.calls[0][0][0]
  expect(mark.options.inlineClassName).toBe('definitionLink')
  expect(mark.range).toMatchObject({ startLineNumber: 4, startColumn: 22, endColumn: 33 })
  move(4, 'heck', true)
  expect(show).toHaveBeenCalledOnce()
  window.dispatchEvent(new KeyboardEvent('keyup', { key: 'Control' }))
  expect(clear).toHaveBeenCalledOnce()
  move(5, 'prices', true)
  events.leave()
  expect(clear).toHaveBeenCalledTimes(2)
  move(6, 'check', true)
  move(7, 'gone', true)
  move(8, 'prices', true)
  move(4, 'check', true, 2)
  expect(show).toHaveBeenCalledTimes(2)
  move(4, 'check', true)
  window.dispatchEvent(new Event('blur'))
  expect(clear).toHaveBeenCalledTimes(3)
  dispose()
})

it('follows local variables, parameters and tasks in one model and branches from a previous position', () => {
  const { press, click, move, position, reveal, jump, dispose } = openEditor()
  expect(press('ArrowLeft', true)).toHaveBeenCalledOnce()
  press('F12')
  expect(position).toEqual({ lineNumber: 3, column: 1 })
  expect(press('ArrowLeft', true)).toHaveBeenCalledOnce()
  expect(position).toEqual({ lineNumber: 4, column: 25 })
  press('ArrowRight', true)
  expect(position.lineNumber).toBe(3)
  expect(click(move(3, 'demo'))).toBe(false)
  expect(position.lineNumber).toBe(2)
  press('ArrowLeft', true)
  expect(position.lineNumber).toBe(3)
  expect(click(move(3, 'book'), { metaKey: true })).toBe(false)
  expect(position.lineNumber).toBe(1)
  expect(press('ArrowRight', true)).toHaveBeenCalledOnce()
  expect(click(move(5, 'prices'), {})).toBe(true)
  expect(click(move(6, 'check'))).toBe(true)
  expect(jump).not.toHaveBeenCalled()
  click(move(5, 'prices'))
  expect(jump).toHaveBeenCalledWith({ template: 'market', task: 'prices' }, false)
  expect(reveal).toHaveBeenCalledTimes(6)
  dispose()
})

it('withholds active links from a historical file', () => {
  const { move, show, dispose, click, jump } = openEditor(true)
  move(5, 'prices', true)
  expect(show).not.toHaveBeenCalled()
  expect(click(move(5, 'prices'))).toBe(true)
  expect(jump).not.toHaveBeenCalled()
  dispose()
})

it('underlines only the f-string symbol and restores the exact reference with Alt-left', () => {
  const { move, show, position, dispose, press, click } = openEditor()
  const ref = move(9, 'book', true)
  const column = lines[8].indexOf('book') + 1
  expect(show.mock.calls[0][0][0].range).toMatchObject({ startColumn: column, endColumn: column + 4 })
  expect(click(ref)).toBe(false)
  expect(position).toEqual({ lineNumber: 1, column: 1 })
  press('ArrowLeft', true)
  expect(position).toEqual({ lineNumber: 9, column })
  const label = move(10, 'book}', true)
  click(label)
  expect(position).toEqual({ lineNumber: 10, column: lines[9].indexOf('book') + 1 })
  dispose()
})

it('follows the moved reference after editing above it and cancels pending reverse lookups', () => {
  const { press, position, tracked, cancelPending, dispose } = openEditor()
  press('F12')
  expect(cancelPending).toHaveBeenCalledOnce()
  tracked[0].lineNumber++
  press('ArrowLeft', true)
  expect(position).toEqual({ lineNumber: 5, column: 25 })
  expect(cancelPending).toHaveBeenCalledTimes(2)
  dispose()
})
