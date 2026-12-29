import { readDeclarations } from './lcl_analysis'
import { fieldCatalog } from './lcl_catalog'
import { isNamedArgument, scanLine, type SourceToken } from './lcl_scanner'
import { splitExpressions } from './lcl_types'
import { readInterpolations } from './interpolation_fields'

export type VariableEntry = { key: SourceToken; uses: SourceToken[] }
type BindingScope = Map<string, SourceToken>
type VariableSite = { use: SourceToken; target: SourceToken }

function findOperator(tokens: SourceToken[], name: string) {
  let depth = 0
  return tokens.findIndex(({ text }) => {
    if ('([{'.includes(text)) depth++
    if (')]}'.includes(text)) depth--
    return !depth && text === name
  })
}

export function indexVariables(source: string) {
  const { declarations: fields } = readDeclarations(source, () => {})
  const declarations = new Map<string, VariableEntry>()
  const ambiguous = new Set<string>()
  const sites = new Map<number, VariableSite[]>()
  for (const { key } of fields) {
    const [root, member] = key.text.split('.')
    const name = root === 'parameters' ? member : key.text
    if (!name || (root !== 'parameters' && fieldCatalog.has(root))) continue
    const prior = declarations.get(name)
    if (prior) {
      if (root !== 'parameters' || !prior.key.text.startsWith('parameters.')) ambiguous.add(name)
    } else declarations.set(name, { key, uses: [] })
  }
  for (const name of ambiguous) declarations.delete(name)

  function recordUse(token: SourceToken, locals: BindingScope) {
    const root = token.text.split('.')[0]
    const local = locals.get(root)
    const name = !local && declarations.has(token.text) ? token.text : root
    const entry = declarations.get(name)
    const target = local ?? entry?.key
    if (!target) return
    const use = { ...token, text: name }
    if (!local) entry!.uses.push(use)
    const links = sites.get(use.line) ?? []
    links.push({ use, target })
    sites.set(use.line, links)
  }

  function visitExpression(tokens: SourceToken[], locals: BindingScope, level: number) {
    if (level > 40 || !tokens.length) return
    const visit = (part: SourceToken[], scope = locals) => visitExpression(part, scope, level + 1)
    const loop = findOperator(tokens, 'for')
    if (loop > 0) {
      // The iterable belongs to the outer scope. The result and condition see the loop binding.
      const terms = splitExpressions(tokens, ['for'])
      const nested = new Map(locals)
      for (const term of terms.slice(1)) {
        const start = findOperator(term, 'in')
        if (start < 1) return
        const [items, ...conditions] = splitExpressions(term.slice(start + 1), ['if'])
        visit(items ?? [], nested)
        for (const key of term.slice(0, start)) if (key.scope === 'identifier') nested.set(key.text, key)
        for (const condition of conditions) visit(condition, nested)
      }
      visit(terms[0], nested)
      return
    }
    const parts = splitExpressions(tokens, [','])
    if (parts.length > 1) {
      for (const part of parts) visit(part)
      return
    }
    const arrow = findOperator(tokens, '->')
    if (arrow > 0) {
      const nested = new Map(locals)
      const args = tokens[0].text === '(' ? tokens.slice(1, arrow - 1) : tokens.slice(0, arrow)
      for (const arg of splitExpressions(args, [','])) {
        const key = arg.find((t) => !['*', '**'].includes(t.text))
        if (key) nested.set(key.text, key)
        const equal = findOperator(arg, '=')
        if (equal > 0) visit(arg.slice(equal + 1))
      }
      visit(tokens.slice(arrow + 1), nested)
      return
    }
    // Do not guess the extent of a context binding in an unfinished draft.
    if (findOperator(tokens, 'as') !== -1) return
    for (let i = 0; i < tokens.length; i++) {
      const token = tokens[i]
      if ('([{'.includes(token.text)) {
        const start = i + 1
        let depth = 1
        while (++i < tokens.length) {
          if ('([{'.includes(tokens[i].text)) depth++
          if (')]}'.includes(tokens[i].text) && --depth === 0) break
        }
        visit(tokens.slice(start, i))
      } else if (token.scope === 'string') {
        for (const field of readInterpolations(token.text))
          visit(scanLine(field.text, token.line).map((t) => ({ ...t, start: token.start + field.start + t.start })))
      } else if (!['.', '?.'].includes(tokens[i - 1]?.text) && !isNamedArgument(tokens, i)) {
        recordUse(token, locals)
      }
    }
  }

  for (const { key, value } of fields) {
    const [root, name] = key.text.split('.')
    const target = root === 'parameters' && declarations.get(name)?.key
    // Later parameter fields link to the first declaration without adding a use.
    if (target && target !== key)
      sites.set(key.line, [{ use: { ...key, text: name, start: key.start + root.length + 1 }, target }])
    visitExpression(value, new Map(), 0)
  }
  for (const { uses } of declarations.values()) uses.sort((a, b) => a.line - b.line || a.start - b.start)
  function findSite(line: number, column: number) {
    return sites.get(line)?.find(({ use }) => use.start < column && column <= use.start + use.text.length)
  }
  return { declarations, findSite }
}

export type VariableIndex = ReturnType<typeof indexVariables>
