import { expect, it } from 'vitest'
import { indexVariables } from '../../src/config/variable_references'
import { resolveLink } from '../../src/config/reference_links'
import { readInterpolations } from '../../src/config/interpolation_fields'
import { scanLine, highlightLine } from '../../src/config/lcl_scanner'
import { analyzeTemplate } from '../../src/config/lcl_analysis'

const lines = [
  'parameters.book.display_title: "Book"',
  'parameters.book.type: "str"',
  'parameters.book.default: "book"',
  'identity_parameters: ["book"]',
  'width: 4',
  'label: (book) -> f"{{book}} / {book!s:>{width}}"',
  'close: (day) -> f"{book}-{day}"',
  'tasks.book.argv: ["book", f"📌{book}/{label(book)}", \\',
  '  close(as_of_date), "book", f"{{book}}"]  # book',
  'tasks.nav.depends: groups.fx(book).book',
  'tasks.export.argv: [label(book="UK"), obj.book, other().book]',
  'alias: book',
  'unused: calendars.ALL_DAYS',
]
const source = lines.join('\n')
const locate = (line: number, text: string, offset = 0) =>
  resolveLink(source, line, lines[line - 1].indexOf(text) + offset + 1, 'quotes')

it('counts each local occurrence once, keeping field names, strings and shadowed arguments out', () => {
  const { declarations } = indexVariables(source)
  expect([...declarations.keys()]).toEqual(['book', 'width', 'label', 'close', 'alias', 'unused'])
  const book = declarations.get('book')!
  expect(book.key.line).toBe(1)
  expect(book.uses.map((u) => u.line)).toEqual([7, 8, 8, 10, 12])
  expect(book.uses[1].start).toBe(lines[7].indexOf('{book}') + 1)
  expect(book.uses[2].start).toBe(lines[7].indexOf('(book)') + 1)
  expect(declarations.get('label')?.uses.map((u) => u.line)).toEqual([8, 11])
  expect(declarations.get('close')?.uses.map((u) => u.line)).toEqual([9])
  expect(declarations.get('width')?.uses.map((u) => u.line)).toEqual([6])
  expect(declarations.get('unused')?.uses).toEqual([])
})

it('opens the lexical declaration from a formatted expression and ignores its literal text', () => {
  expect(locate(6, '{{book}}', 3)).toBeUndefined()
  expect(locate(6, '{book!', 2)).toMatchObject({ line: 6 })
  expect(locate(6, '{width}', 3)).toMatchObject({ line: 5 })
  expect(locate(7, '{book}', 2)).toMatchObject({ line: 1 })
  expect(locate(8, 'label', 2)).toMatchObject({ line: 6 })
  expect(locate(9, '"book"', 1)).toBeUndefined()
  expect(locate(9, '# book', 3)).toBeUndefined()
  expect(locate(11, 'book=')).toBeUndefined()
})

it('handles nested expressions, escaped braces, default arguments and comprehension bindings', () => {
  const raw = [
    'parameters.book.type: "str"',
    'books: ["EU", "UK"]',
    'route: (book=book) -> f"{book}"',
    'tasks.prices.argv: [f"{book}" for book in books]',
    'tasks.nav.argv: [rf"{{book}}:{route(book)}", f"{book.upper()}"]',
    "tasks.quote.argv: [f\"{data.lookup({'value': book}, 'value')}\"]",
    'tasks.send.argv: [f"{{{book}}}"]',
  ]
  const { declarations } = indexVariables(raw.join('\r\n'))
  expect(declarations.get('book')!.uses.map((s) => s.line)).toEqual([3, 5, 5, 6, 7])
  expect(declarations.get('books')!.uses.map((s) => s.line)).toEqual([4])
  expect(declarations.get('route')!.uses.map((s) => s.line)).toEqual([5])
})

it('distinguishes argument names from their values and group aliases from their upstream task', () => {
  const raw = [
    'parameters.book.type: "str"',
    'market: groups.prices(book)',
    'tasks.calc.depends: market.book',
    'tasks.calc.argv: [f"{lookup(book=book)}", text(seeder=book)]',
    'tasks.nav.depends: tasks.calc(as_of_date=previous_day(book, as_of_date))',
  ]
  const text = raw.join('\n')
  const { declarations } = indexVariables(text)
  expect(declarations.get('book')!.uses.map((s) => s.line)).toEqual([2, 4, 4, 5])
  expect(resolveLink(text, 3, raw[2].indexOf('market') + 1, 'nav')).toMatchObject({ line: 2 })
  expect(resolveLink(text, 3, raw[2].indexOf('book') + 1, 'nav')).toEqual({ template: 'prices', task: 'book' })
  for (const label of ['book=', 'seeder='])
    expect(resolveLink(text, 4, raw[3].indexOf(label) + 1, 'nav')).toBeUndefined()
  expect(resolveLink(text, 4, raw[3].indexOf('=book') + 2, 'nav')).toMatchObject({ line: 1 })
  expect(resolveLink(text, 5, raw[4].indexOf('as_of_date=') + 1, 'nav')).toBeUndefined()
})

it('does not guess when an incomplete draft defines the same helper twice', () => {
  const draft = [
    'parameters.组合.type: "str"',
    'load: ["main"]',
    'load: ["backup"]',
    'tasks.prices.argv: [load, f"{{组合}} {组合}", "组合"]',
    'tasks.nav.argv: [f"{组合"]',
    'tasks.skip.argv: # incomplete',
  ]
  const { declarations } = indexVariables(draft.join('\n'))
  expect([...declarations.keys()]).toEqual(['组合'])
  expect(declarations.get('组合')!.uses.map((use) => use.line)).toEqual([4])
  expect(resolveLink(draft.join('\n'), 4, draft[3].indexOf('load') + 2, 'nav')).toBeUndefined()
})

it('retains comparisons, handles conversion, and excludes literal format options and quoted braces', () => {
  const source = 'f"{rate != fallback!r} {label=} {rate:>{width}} {lookup(\'}\', book)}"'
  const fields = readInterpolations(source)
  expect(fields.map(({ text }) => text)).toEqual(['rate != fallback', 'label', 'rate', 'width', "lookup('}', book)"])
  for (const { start, text } of fields) expect(source.slice(start, start + text.length)).toBe(text)
  expect(readInterpolations('f"\\{book\\} {{ignored}}"')).toEqual([])
  expect(readInterpolations('f"{unterminated"')).toEqual([])
})

it.each(['"', "'", '"""', "'''"])('preserves quoted arguments using the outer %s delimiter', (quote) => {
  const expression = 'label(book=' + quote + 'UK' + quote + ')'
  const literal = 'f' + quote + '{' + expression + '}/{portfolio}' + quote
  const line = 'tasks.close.argv: [' + literal + ', portfolio] # note'
  const text = [
    'parameters.portfolio.type: "str"',
    'UK: "not a variable in the label call"',
    'label: (book) -> book',
    line,
  ].join('\n')
  const { declarations } = indexVariables(text)
  expect(scanLine(line).map((t) => t.text)).toEqual([
    'tasks.close.argv',
    ':',
    '[',
    literal,
    ',',
    'portfolio',
    ']',
    '# note',
  ])
  expect(declarations.get('UK')?.uses).toEqual([])
  expect(declarations.get('label')?.uses.map((u) => u.start)).toEqual([line.indexOf('label')])
  expect(declarations.get('portfolio')?.uses.map((u) => u.start)).toEqual([
    line.indexOf('portfolio'),
    line.lastIndexOf('portfolio'),
  ])
  expect(resolveLink(text, 4, line.indexOf('UK') + 1, 'nav')).toBeUndefined()
  expect(resolveLink(text, 4, line.indexOf('label') + 1, 'nav')).toMatchObject({ line: 3 })
  expect(highlightLine(line)).toContainEqual({ startIndex: line.indexOf('book'), scopes: 'argument.name' })
})

it('keeps malformed strings bounded by their line while typing and does not reinterpret quoted fields', () => {
  const literal = 'fr"{label(book="{unused}")}/{portfolio}"'
  for (let i = 3; i < literal.length; i++) {
    const prefix = literal.slice(0, i)
    expect(scanLine(prefix)).toEqual([expect.objectContaining({ text: prefix, scope: 'invalid' })])
  }
  const text = [
    'label: (book) -> book',
    'parameters.portfolio.type: "str"',
    'tasks.close.argv: [' + literal + ', f"{label(book=\'{other}\')}", f"{missing}"]',
  ].join('\n')
  const result = analyzeTemplate(text)
  const unknown = result.issues.filter((issue) => issue.message.includes('Unknown name in this f-string'))
  expect(unknown.map((issue) => issue.startColumn)).toEqual([text.split('\n')[2].indexOf('missing') + 1])
  expect(result.types.get('label')).toContain('book: str')
  expect(scanLine('f"{data.lookup({"k": "}"}, "k")}" # prices').at(-1)?.text).toBe('# prices')
  expect(scanLine('f"{x:' + '{x:'.repeat(1000))).toHaveLength(1)
})
