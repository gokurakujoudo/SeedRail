import type { ConfigCatalog } from './config_client'
import { analyzeTemplate, readString } from './lcl_analysis'
import type { SourceToken } from './lcl_scanner'
import { splitExpressions } from './lcl_types'
import type { ReferenceBridge } from './reference_links'

type Analysis = ReturnType<typeof analyzeTemplate>
type GroupCall = { token: SourceToken; name?: string; values: SourceToken[][]; task?: string }
type Signature = { types: string[]; fields: string[]; tasks: Set<string>; version: number }
type Notice = {
  message: string
  startLineNumber: number
  endLineNumber: number
  startColumn: number
  endColumn: number
}
const signatures = new WeakMap<ConfigCatalog, Map<string, Promise<Signature | undefined>>>()

function findCalls(tokens: SourceToken[]) {
  const calls: GroupCall[] = []
  for (const [start, token] of tokens.entries()) {
    const word = token.text
    if (!word.startsWith('groups.') && word !== 'groups') continue
    const indexed = word === 'groups'
    const name = indexed ? readString(tokens.slice(start + 2, start + 3)) : word.split('.')[1]
    const open = start + (indexed ? 4 : 1)
    if (tokens[open]?.text !== '(') continue
    let depth = 1
    let end = open + 1
    for (; end < tokens.length; end++) {
      depth += Number(tokens[end].text === '(') - Number(tokens[end].text === ')')
      if (!depth) break
    }
    if (depth) continue
    const task = ['.', '?.'].includes(tokens[end + 1]?.text) ? tokens[end + 2]?.text.split('.')[0] : undefined
    calls.push({ token, name, values: splitExpressions(tokens.slice(open + 1, end), [',']), task })
  }
  return calls
}

export function getSignature({ desk }: ReferenceBridge, name: string) {
  const { catalog } = desk
  let cache = signatures.get(catalog)
  if (!cache) {
    cache = new Map()
    signatures.set(catalog, cache)
  }
  const published = catalog.files.find((f) => f.template === name)?.published
  const row = catalog.versions.find((v) => v.template === name && v.version === published)
  if (!row?.official) return
  if (!cache.has(name)) {
    cache.set(
      name,
      desk
        .readVersion(row)
        .then((file) => {
          const target = analyzeTemplate(file.source)
          if (target.disabled) return
          const keys = target.definitions.get('identity_parameters')?.value
          if (keys && keys[0].text !== '[') return
          const fields: string[] = []
          for (const literal of splitExpressions(keys?.slice(1, -1) ?? [], [','])) {
            const field = readString(literal)
            if (!field) return
            fields.push(field)
          }
          return {
            fields,
            types: fields.map((k) => target.types.get(k) || 'unknown'),
            tasks: new Set(
              [...target.definitions.keys()]
                .filter((k) => k.startsWith('tasks.'))
                .map((k) => k.split('.')[1])
                .concat('seeder'),
            ),
            version: row.official!,
          }
        })
        .catch(() => {
          cache.delete(name)
          return undefined
        }),
    )
  }
  return cache.get(name)
}

function inferValue(tokens: SourceToken[], analysis: Analysis) {
  const token = tokens[0]
  if (tokens.length !== 1) return 'unknown'
  if (['False', 'True'].includes(token.text)) return 'bool'
  return token.type ?? analysis.hints.get(token.line + ':' + token.start) ?? analysis.types.get(token.text) ?? 'unknown'
}

export async function inspectReferences(link: ReferenceBridge, source: string | Analysis) {
  const notices: Notice[] = []
  function report(token: SourceToken, message: string) {
    notices.push({
      message,
      startLineNumber: token.line,
      endLineNumber: token.line,
      startColumn: token.start + 1,
      endColumn: token.start + 1 + token.text.length,
    })
  }
  const analysis = typeof source === 'string' ? analyzeTemplate(source) : source
  const { desk } = link
  const historical =
    link.historical || (!link.template && desk.opened?.official && desk.file?.published !== desk.opened.version)
  for (const { value } of analysis.definitions.values()) {
    for (const { token, name, values, task } of findCalls(value)) {
      if (historical || !name) {
        report(token, 'No verified upstream version for this historical or dynamic reference.')
        continue
      }
      const signature = await getSignature(link, name)
      if (!signature) {
        report(token, 'Cannot verify the active identity of ' + name + '. The dependency keeps its declared key.')
        continue
      }
      const { fields, types, tasks, version } = signature
      const expected = name + '(' + fields.map((k, i) => k + ': ' + types[i]).join(', ') + ') v' + version
      const actual = values.map((tokens) => inferValue(tokens, analysis))
      if (
        values.length !== fields.length ||
        actual.some((t, i) => t !== 'unknown' && types[i] !== 'unknown' && types[i] !== t)
      ) {
        report(
          token,
          'Active identity is ' + expected + '. Received (' + actual.join(', ') + '). Check the order and types.',
        )
      }
      if (task && !tasks.has(task))
        report(token, expected + ' has no task named ' + task + '. Existing references retain the old key.')
    }
  }
  return notices
}
