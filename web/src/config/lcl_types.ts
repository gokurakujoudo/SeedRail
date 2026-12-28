import { nativeCatalog } from './lcl_catalog'
import type { SourceToken } from './lcl_scanner'

export function findSymbol(path: string, types: Map<string, string>) {
  const index = path.lastIndexOf('.')
  const parent = path.slice(0, index)
  const type = types.get(parent) ?? nativeCatalog.get(parent)?.type
  return (index >= 0 && type ? nativeCatalog.get(type + path.slice(index)) : undefined) ?? nativeCatalog.get(path)
}

// Separators inside a nested signature or generic belong to that inner type.
export function splitTypes(text: string, separator = ', ') {
  let depth = 0,
    start = 0
  const parts: string[] = []
  for (let i = 0; i < text.length; i++) {
    if ('[('.includes(text[i])) depth++
    else if ('])'.includes(text[i])) depth--
    else if (!depth && text.startsWith(separator, i)) {
      parts.push(text.slice(start, i))
      start = i + separator.length
    }
  }
  return parts.concat(text.slice(start))
}

export function joinTypes(types: string[]) {
  const values = new Set(types.flatMap((t) => splitTypes(t, ' | ')))
  return Array.from(values).join(' | ') || 'unknown'
}

export function memberType(type: string): string {
  const branches = splitTypes(type, ' | ')
  if (branches.length > 1) return joinTypes(branches.map(memberType))
  if (type === 'str') return 'str'
  if (type === 'range' || type === 'bytes') return 'int'
  const open = type.indexOf('[')
  if (open < 0) return 'unknown'
  const args = splitTypes(type.slice(open + 1, -1))
  if (type.startsWith('tuple[')) return joinTypes(args.filter((v) => v !== '...'))
  return args[0]
}

export function acceptsType(expected: string, actual: string): boolean {
  if (expected === actual || expected === 'unknown' || actual === 'unknown') return true
  const choices = splitTypes(expected, ' | ')
  return splitTypes(actual, ' | ').every((value) =>
    choices.some((choice) => {
      if (choice === value || value === 'unknown') return true
      if (choice === 'number') return ['int', 'float'].includes(value)
      if (choice === 'callable') return value.startsWith('callable(')
      if (choice.startsWith('Iterable['))
        return (
          /^(?:str|bytes|range|list|tuple|dict|set|frozenset|iterator)\b/.test(value) &&
          acceptsType(memberType(choice), memberType(value))
        )
      const outer = choice.split('[')[0]
      if (outer !== value.split('[')[0]) return false
      if (!choice.includes('[') || !value.includes('[')) return true
      const items = splitTypes(value.slice(outer.length + 1, -1))
      return splitTypes(choice.slice(outer.length + 1, -1)).every(
        (type, i) => i < items.length && acceptsType(type, items[i]),
      )
    }),
  )
}

export function splitExpressions(tokens: SourceToken[], operators: string[]) {
  const parts: SourceToken[][] = []
  let start = 0,
    depth = 0
  for (const [index, token] of tokens.entries()) {
    const word = token.text
    if ('([{'.includes(word)) depth++
    if (!depth && operators.includes(word) && index > start) {
      parts.push(tokens.slice(start, index))
      start = index + 1
    }
    if (')]}'.includes(word)) depth--
  }
  if (start < tokens.length) parts.push(tokens.slice(start))
  return parts
}

type ChildInference = (tokens: SourceToken[]) => string
export function inferContainer(tokens: SourceToken[], infer: ChildInference) {
  const head = tokens[0].text,
    inner = tokens.slice(1, -1)
  const parts = splitExpressions(inner, [','])
  if (head === '(') {
    if (!inner.length) return 'tuple[()]'
    if (parts.length === 1 && inner.at(-1)?.text !== ',') return infer(inner)
    return 'tuple[' + parts.map(infer).join(', ') + ']'
  }
  if (head === '{') {
    const pairs = parts.map((part) => splitExpressions(part, [':']))
    if (pairs.every((pair) => pair.length === 2)) {
      const keys = joinTypes(pairs.map((pair) => infer(pair[0])))
      const values = joinTypes(pairs.map((pair) => infer(pair[1])))
      return 'dict[' + keys + ', ' + values + ']'
    }
    if (parts.some((p) => p[0].text === '**')) return 'dict[unknown, unknown]'
  }
  const values = parts.map((part) => (part[0].text === '*' ? memberType(infer(part.slice(1))) : infer(part)))
  return (head === '[' ? 'list' : 'set') + '[' + joinTypes(values) + ']'
}

export function inferNativeReturn(name: string, type: string, args: (string | undefined)[]) {
  const first = args[0] ?? 'unknown'
  const member = memberType(first)
  if (['list', 'set', 'frozenset', 'sorted', 'iter.collect'].includes(name)) return type + '[' + member + ']'
  if (name === 'tuple') return 'tuple[' + member + ', ...]'
  if (name === 'dict') return first.startsWith('dict[') ? first : 'dict[unknown, unknown]'
  if (name === 'iter.first') return joinTypes([member, args[1] ?? 'None'])
  if (name === 'data.lookup' && first.startsWith('dict[')) return joinTypes([inferIndex(first, []), args[2] ?? 'None'])
  return type
}

export function inferIndex(type: string, inner: SourceToken[]): string {
  const branches = splitTypes(type, ' | ')
  if (branches.length > 1) return joinTypes(branches.map((t) => inferIndex(t, inner)))
  if (inner.some((t) => t.text === ':')) return type.startsWith('dict[') ? 'unknown' : type
  if (type.startsWith('dict[')) return splitTypes(type.slice(5, -1))[1] ?? 'unknown'
  if (type.startsWith('tuple[') && inner.length === 1 && /^\d+$/.test(inner[0].text)) {
    const args = splitTypes(type.slice(6, -1))
    if (args.at(-1) !== '...') return args[Number(inner[0].text)] ?? 'unknown'
  }
  return memberType(type)
}

export function inferArithmetic(types: string[], tokens: SourceToken[]) {
  const values = new Set(types)
  if (values.size === 1 && (values.has('BDCalendar') || values.has('str') || values.has('timedelta'))) return types[0]
  if (types.every((t) => t.startsWith('list['))) return 'list[' + joinTypes(types.map(memberType)) + ']'
  if (types.every((t) => t === 'int' || t === 'float'))
    return values.has('float') || tokens.some((t) => t.text === '/') ? 'float' : 'int'
  return 'unknown'
}
