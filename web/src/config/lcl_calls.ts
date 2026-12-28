import type { SourceToken } from './lcl_scanner'
import { acceptsType, joinTypes, splitExpressions, splitTypes } from './lcl_types'

export type ReportCall = (token: SourceToken, message: string) => void
export type CallParameter = {
  name: string
  prefix: string
  type: string
  optional: boolean
  named: boolean
  defaults?: SourceToken[]
  defaultType?: string
  observed?: Set<string>
  constraint?: string
}
export type TemplateHelper = { params: CallParameter[]; body: SourceToken[] }
export type CallArgument = { token: SourceToken; type: string; name?: string; spread: boolean; direct: boolean }

export function readHelper(tokens: SourceToken[]): TemplateHelper | undefined {
  const split = tokens.findIndex((t) => t.text === '->')
  if (split < 1 || (split > 1 && (tokens[0].text !== '(' || tokens[split - 1].text !== ')'))) return
  const terms = split === 1 ? [[tokens[0]]] : splitExpressions(tokens.slice(1, split - 1), [','])
  const params: CallParameter[] = []
  let named = false
  for (const term of terms) {
    const prefix = ['*', '**'].includes(term[0].text) ? term[0].text : ''
    const [name, equal, ...defaults] = term.slice(prefix ? 1 : 0)
    if (!name || (equal && equal.text !== '=')) return
    params.push({ name: name.text, type: 'unknown', prefix, optional: !!equal, defaults, named, observed: new Set() })
    if (prefix === '*') named = true
  }
  return { params, body: tokens.slice(split + 1) }
}

export function readParameters(args: string): CallParameter[] | undefined {
  if (args.includes('…')) return
  const params: CallParameter[] = []
  let named = false
  for (const raw of args ? splitTypes(args) : []) {
    if (raw === '*') {
      named = true
      continue
    }
    const prefix = raw.startsWith('*') ? '*' : ''
    const [name, type = 'unknown'] = raw.split('=')[0].slice(prefix.length).split(': ')
    params.push({ name, type, prefix, optional: raw.includes('='), named })
  }
  return params
}

export function describeParameters(params: CallParameter[]) {
  return params
    .map((p) => p.prefix + p.name + ': ' + p.type + (p.optional ? '=' + p.defaults!.map((t) => t.text).join('') : ''))
    .join(', ')
}

export function readArguments(tokens: SourceToken[], infer: (items: SourceToken[]) => string) {
  return splitExpressions(tokens, [',']).map((part) => {
    const name = part[1]?.text === '=' ? part[0].text : undefined
    const spread = part[0].text === '*' || part[0].text === '**'
    const value = part.slice(name ? 2 : spread ? 1 : 0)
    return { token: value[0] ?? part[0], type: infer(value), name, spread, direct: value.length === 1 }
  })
}

export function bindArguments(
  head: SourceToken,
  params: CallParameter[],
  args: CallArgument[],
  report: ReportCall,
  constrain: (name: string, type: string) => void,
) {
  const assigned = new Map<string, string>()
  if (args.some((arg) => arg.spread)) return assigned
  const positional = params.filter((p) => !p.named && !p.prefix)
  let index = 0
  for (const arg of args) {
    const param = arg.name
      ? (params.find((p) => p.name === arg.name && !p.prefix) ?? params.find((p) => p.prefix === '**'))
      : (positional[index++] ?? params.find((p) => p.prefix === '*'))
    if (!param) {
      report(
        arg.token,
        arg.name
          ? `${head.text} has no parameter named ${arg.name}.`
          : `${head.text} accepts at most ${positional.length} positional arguments. Remove the extra value.`,
      )
      continue
    }
    if (!param.prefix && assigned.has(param.name)) {
      report(arg.token, `Pass ${param.name} only once to ${head.text}.`)
      continue
    }
    if (!param.observed || param.constraint) {
      if (arg.direct) constrain(arg.token.text, param.type)
      if (!acceptsType(param.type, arg.type))
        report(arg.token, `${head.text} expects ${param.name}: ${param.type}. Found ${arg.type}.`)
    }
    if (arg.type !== 'unknown') param.observed?.add(arg.type)
    const previous = assigned.get(param.name)
    assigned.set(param.name, previous ? joinTypes([previous, arg.type]) : arg.type)
  }
  const missing = params.filter((p) => !p.prefix && !p.optional && !assigned.has(p.name))
  if (missing.length)
    report(head, `${head.text} is missing required arguments: ${missing.map((p) => p.name).join(', ')}.`)
  return assigned
}

export function makeLocals(params: CallParameter[], bound?: Map<string, string>) {
  return new Map(
    params.map((p) => {
      const type = bound?.get(p.name) ?? (bound && p.defaultType) ?? p.type
      const value = p.prefix === '*' ? 'tuple[' + type + ', ...]' : p.prefix === '**' ? 'dict[str, ' + type + ']' : type
      return [p.name, value]
    }),
  )
}
