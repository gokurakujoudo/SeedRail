import { nativeCatalog } from './lcl_catalog'
import {
  bindArguments,
  describeParameters,
  makeLocals,
  readArguments,
  readHelper,
  readParameters,
  type ReportCall,
  type TemplateHelper,
} from './lcl_calls'
import { scanLine, type SourceToken } from './lcl_scanner'
import {
  findSymbol,
  inferArithmetic,
  inferContainer,
  inferNativeReturn,
  joinTypes,
  inferIndex,
  splitExpressions,
  splitTypes,
} from './lcl_types'

type ScopeContext = { local: Map<string, string>; helper?: TemplateHelper }
export type FieldDeclaration = { key: SourceToken; value: SourceToken[] }
const arithmetic = ['+', '-', '*', '/', '//', '%', '**', '&', '>>', '|']
const comparisons = ['==', '!=', '<=', '>=', '<', '>', 'in', 'is']

function findOpening(tokens: SourceToken[]) {
  let depth = 0
  for (let i = tokens.length - 1; i >= 0; i--) {
    if (')]}'.includes(tokens[i].text)) depth++
    if ('([{'.includes(tokens[i].text) && --depth === 0) return i
  }
  return -1
}

export function inferFields(
  definitions: Map<string, FieldDeclaration>,
  types: Map<string, string>,
  report: ReportCall,
) {
  const helpers = new Map<string, TemplateHelper>()
  const globalScope: ScopeContext = { local: new Map() }
  const active = new Set<string>()
  const constraints = new Map<TemplateHelper, Map<string, string>>()
  const hints = new Map<string, string>()
  const errors = new Set<string>()
  let checking = false
  let remaining = 0
  const warn: ReportCall = (token, message) => {
    const label = token.line + ':' + token.start + ':' + message
    if (!checking || errors.has(label)) return
    errors.add(label)
    report(token, message)
  }
  for (const [name, { value }] of definitions) {
    const helper = readHelper(value)
    if (helper) {
      helpers.set(name, helper)
      constraints.set(helper, new Map())
    }
  }

  function resolveType(name: string, depth: number): string {
    const cached = types.get(name)
    if (cached || depth > 24) return cached ?? 'unknown'
    const field = definitions.get(name)
    if (!field || active.has(name)) return 'unknown'
    active.add(name)
    const helper = helpers.get(name)
    const type = helper ? describeHelper(helper, depth) : inferTokens(field.value, globalScope, depth + 1)
    active.delete(name)
    types.set(name, type)
    return type
  }

  function describeHelper(helper: TemplateHelper, depth: number) {
    const local = makeLocals(helper.params)
    const result = inferTokens(helper.body, { local, helper }, depth + 1)
    return 'callable(' + describeParameters(helper.params) + ') → ' + result
  }

  function inferTokens(tokens: SourceToken[], scope: ScopeContext, depth: number): string {
    if (!tokens.length || depth > 24 || --remaining < 0) return 'unknown'
    // Nested tuple aliases can otherwise double the rendered type at each level.
    const result = readExpression(tokens, scope, depth)
    return result.length > 2048 ? 'unknown' : result
  }

  function readExpression(tokens: SourceToken[], scope: ScopeContext, depth: number): string {
    const [head, next] = tokens
    const word = head.text
    const tail = tokens.at(-1)!.text
    const inferChild = (part: SourceToken[]) => inferTokens(part, scope, depth + 1)
    const constrain = (name: string, kind: string) => {
      if (!checking && scope.helper && scope.local.has(name) && kind !== 'unknown') {
        constraints.get(scope.helper)!.set(name, kind)
        scope.local.set(name, kind)
      }
    }
    function getSymbol(path: string) {
      const i = path.lastIndexOf('.')
      if (i < 0) return nativeCatalog.get(path)
      const name = path.slice(0, i),
        member = path.slice(i)
      if (scope.local.has(name)) {
        if (nativeCatalog.has('BDCalendar' + member)) constrain(name, 'BDCalendar')
        return nativeCatalog.get(scope.local.get(name) + member)
      }
      resolveType(name, depth + 1)
      return findSymbol(path, types)
    }
    if (!next) {
      if (/^(?:f|fr|rf)["']/i.test(word)) {
        for (const match of word.matchAll(/\{\{|\}\}|\{([^{}]+)\}/g)) {
          if (match[1])
            inferChild(
              scanLine(match[1], head.line).map((t) => ({ ...t, start: head.start + match.index + 1 + t.start })),
            )
        }
      }
      if (head.type) return head.type
      if (/^tasks\.[^.]+$/.test(word)) return 'Dependency'
      if (scope.local.has(word)) return scope.local.get(word)!
      if (definitions.has(word) || types.has(word)) return resolveType(word, depth + 1)
      const item = getSymbol(word)
      return item?.args !== undefined ? 'callable(' + item.args + ') → ' + item.type : (item?.type ?? 'unknown')
    }
    const conditional = splitExpressions(tokens, ['if', 'else'])
    if (conditional.length > 1) {
      if (conditional.length !== 3) return 'unknown'
      inferChild(conditional[1])
      return joinTypes([inferChild(conditional[0]), inferChild(conditional[2])])
    }
    if (/^tasks\.[^.]+$/.test(word) || ['at_least', 'exactly'].includes(word)) return 'Dependency'
    if (word.startsWith('groups.') || word === 'groups') {
      if (tail === 'business_calendar') return 'BDCalendar'
      return tokens.some((token) => token.text === '.') ? 'Dependency' : 'GroupReference'
    }
    if (word === 'not') {
      inferChild(tokens.slice(1))
      return 'bool'
    }
    const compared = splitExpressions(tokens, comparisons)
    if (compared.length > 1) {
      compared.forEach(inferChild)
      return 'bool'
    }
    const fallback = splitExpressions(tokens, ['??'])
    if (fallback.length > 1)
      return joinTypes(
        fallback.flatMap((part, i) =>
          splitTypes(inferChild(part), ' | ').filter((t) => t !== 'None' || i === fallback.length - 1),
        ),
      )
    const logical = splitExpressions(tokens, ['and', 'or'])
    if (logical.length > 1) return joinTypes(logical.map(inferChild))
    const operands = splitExpressions(tokens, arithmetic)
    if (operands.length > 1) return inferArithmetic(operands.map(inferChild), tokens)
    if (['-', '+', '~'].includes(word)) return inferChild(tokens.slice(1))
    if (!')]}'.includes(tail)) return 'unknown'
    const open = findOpening(tokens)
    if (open === 0) {
      if (tokens.some((t) => t.text === 'for')) return 'unknown'
      return inferContainer(tokens, inferChild)
    }
    if (open < 1) return 'unknown'
    const inner = tokens.slice(open + 1, -1)
    if (tail === ']') {
      const type = inferChild(tokens.slice(0, open))
      return inferIndex(type, inner)
    }
    if (tail !== ')') return 'unknown'
    const callee = tokens[open - 1]
    const args = readArguments(inner, inferChild)
    const helper = helpers.get(callee.text)
    if (helper && open === 1) {
      if (active.has(word)) return 'unknown'
      const bound = bindArguments(callee, helper.params, args, warn, constrain)
      active.add(word)
      const result = inferTokens(helper.body, { local: makeLocals(helper.params, bound) }, depth + 1)
      active.delete(word)
      return result
    }
    const name =
      open > 2 && tokens[open - 2].text === '.' ? inferChild(tokens.slice(0, open - 2)) + '.' + callee.text : word
    const item = getSymbol(name)
    if (item?.args === undefined) {
      const actual = scope.local.get(word) ?? resolveType(word, depth + 1)
      if (item || (actual !== 'unknown' && !actual.startsWith('callable')))
        warn(callee, word + ' is a value. Call a function instead.')
      return 'unknown'
    }
    const params = readParameters(item.args)
    const bound = params && bindArguments(callee, params, args, warn, constrain)
    const values = bound ? params!.map((p) => bound.get(p.name)) : args.map((a) => a.type)
    return inferNativeReturn(name, item.type, values)
  }

  // First infer helper contracts from operations in the body. Call observations
  // refine the displayed signature but do not turn polymorphic inputs into fixed types.
  for (const pass of [0, 1, 2]) {
    remaining = 50000
    checking = pass === 2
    for (const name of definitions.keys()) types.delete(name)
    for (const [name, helper] of helpers) {
      for (const param of helper.params) {
        const fallback = param.defaults?.length ? inferTokens(param.defaults, globalScope, 0) : undefined
        if (fallback) {
          param.defaultType = fallback
          param.observed!.add(fallback)
        }
        const constraint = constraints.get(helper)!.get(param.name)
        param.type = constraint ?? joinTypes([...param.observed!])
        if (checking && constraint) param.constraint = constraint
      }
      if (checking) {
        const local = makeLocals(helper.params)
        for (const token of definitions.get(name)!.value) {
          const symbol = findSymbol(token.text, local)
          const kind =
            local.get(token.text) ??
            (symbol?.args !== undefined ? 'callable(' + symbol.args + ') → ' + symbol.type : symbol?.type)
          if (kind) hints.set(token.line + ':' + token.start, kind)
        }
      }
      resolveType(name, 0)
    }
    for (const name of definitions.keys()) resolveType(name, 0)
  }
  return hints
}
