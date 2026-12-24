import { nativeCatalog } from './lcl_catalog'
import type { SourceToken } from './lcl_scanner'

export function findSymbol(path: string, types: Map<string, string>) {
  const index = path.lastIndexOf('.')
  const parent = path.slice(0, index)
  const type = types.get(parent) ?? nativeCatalog.get(parent)?.type
  if (type && index >= 0) {
    const member = nativeCatalog.get(type + path.slice(index))
    if (member) return member
  }
  return nativeCatalog.get(path)
}

// Only operators at the current depth divide an expression or a list element.
function splitExpressions(tokens: SourceToken[], operators: string[]) {
  const parts: SourceToken[][] = []
  let start = 0,
    depth = 0
  for (const [index, token] of tokens.entries()) {
    const word = token.text
    if ('([{'.includes(word)) depth++
    if (depth === 0 && operators.includes(word) && index > start) {
      parts.push(tokens.slice(start, index))
      start = index + 1
    }
    if (')]}'.includes(word)) depth--
  }
  if (start < tokens.length) parts.push(tokens.slice(start))
  return parts
}

const arithmetic = ['+', '-', '*', '/', '//', '%', '**', '&', '>>', '|']
const comparisons = ['==', '!=', '<=', '>=', '<', '>', 'in', 'is']

export function inferExpression(tokens: SourceToken[], types: Map<string, string>, depth = 0): string {
  if (!tokens.length || depth > 24) return 'unknown'
  const [head, next] = tokens
  const word = head.text
  const inferChild = (items: SourceToken[]) => inferExpression(items, types, depth + 1)
  if (!next) {
    const entry = findSymbol(word, types)
    const kind = entry?.args !== undefined ? 'callable' : entry?.type
    return head.type ?? types.get(word) ?? kind ?? 'unknown'
  }
  if (word === '(' && splitExpressions(tokens, ['->']).length > 1) return 'callable'
  // A comparison in the condition does not determine the type of either result.
  const conditional = splitExpressions(tokens, ['if', 'else'])
  if (conditional.length > 1) {
    if (conditional.length !== 3) return 'unknown'
    const branches = new Set([inferChild(conditional[0]), inferChild(conditional[2])])
    if (branches.has('unknown')) return 'unknown'
    return [...branches].join(' | ')
  }
  if (word === 'not' || splitExpressions(tokens, comparisons).length > 1) return 'bool'
  if (tokens.some((token) => ['if', 'for', 'and', 'or', '??'].includes(token.text))) return 'unknown'
  const operands = splitExpressions(tokens, arithmetic)
  if (operands.length > 1) {
    const values = new Set(operands.map(inferChild))
    if (values.size === 1 && (values.has('BDCalendar') || values.has('str') || values.has('timedelta')))
      return [...values][0]
    if ([...values].every((type) => type === 'int' || type === 'float'))
      return values.has('float') || tokens.some((t) => t.text === '/') ? 'float' : 'int'
    return 'unknown'
  }
  const tail = tokens.at(-1)!.text
  if (['-', '+', '~'].includes(word)) return inferChild(tokens.slice(1))
  if (word === '[' && tail === ']') {
    const members = splitExpressions(tokens.slice(1, -1), [',']).map(inferChild)
    if (!members.length || members.includes('unknown')) return 'list'
    return new Set(members).size === 1 ? 'list[' + members[0] + ']' : 'list[mixed]'
  }
  if (word === '{' && tail === '}') return tokens.length === 2 || tokens.some((t) => t.text === ':') ? 'dict' : 'set'
  if (word === '(' && tail === ')') return tokens.length === 2 ? 'tuple' : inferChild(tokens.slice(1, -1))
  if (next.text === '(' && tail === ')') {
    const method = tokens.map((token) => token.text).lastIndexOf('.')
    if (method > 0 && tokens[method - 1].text === ')') {
      const receiver = inferChild(tokens.slice(0, method))
      return nativeCatalog.get(receiver + '.' + tokens[method + 1].text)?.type ?? 'unknown'
    }
    return findSymbol(word, types)?.type ?? 'unknown'
  }
  return 'unknown'
}
