import type { IRange } from 'monaco-editor'
import { getField, hostNames, initialStates, nativeCatalog, scalarTypes } from './lcl_catalog'
import { checkBinding, scanLine, SourceToken } from './lcl_scanner'
import { findSymbol, inferExpression } from './lcl_types'

type StaticIssue = IRange & { message: string; first?: SourceToken }
type FieldDeclaration = { key: SourceToken; value: SourceToken[] }
type ReportIssue = (token: SourceToken, reason: string, first?: SourceToken) => void
const closer = new Map([
  ['(', ')'],
  ['[', ']'],
  ['{', '}'],
])

function checkExpression(tokens: SourceToken[], report: ReportIssue) {
  const open: SourceToken[] = []
  for (const token of tokens) {
    const word = token.text
    if (token.scope === 'invalid') report(token, 'Check this literal or character and close any open quotes.')
    if (closer.has(word)) open.push(token)
    if (')]}'.includes(word) && closer.get(open.pop()?.text ?? '') !== word)
      report(token, 'This closing bracket does not match its opening bracket.')
  }
  for (const token of open) report(token, 'Close this bracket with ' + closer.get(token.text) + '.')
  const tail = tokens.at(-1)!
  if (/^(?:\.|\?\.|\?\?|->|[+*/%=&|^-]|and|or|if|else)$/.test(tail.text)) report(tail, 'Finish this LCL expression.')
}

function readDeclarations(source: string, report: ReportIssue) {
  const declarations: FieldDeclaration[] = []
  const imports: SourceToken[] = []
  let pending: SourceToken[] = []
  for (const [index, text] of source.split(/\r\n?|\n/).entries()) {
    const tokens = scanLine(text, index + 1).filter((token) => token.scope !== 'comment')
    if (pending.length && !tokens.length) report(pending.at(-1)!, 'Supply a value on the continuation line.')
    for (const token of tokens) pending.push(token)
    if (!pending.length) continue
    if (pending.at(-1)!.text === '\\' && pending.length > 1) {
      pending.pop()
      continue
    }
    const [key, ...rest] = pending
    pending = []
    if (['using', 'import'].includes(key.text) && rest[0]?.text !== ':') {
      imports.push(key)
      continue
    }
    if (rest[0]?.text === '!') rest.shift()
    if (rest.shift()?.text !== ':' || !rest.length) {
      report(key, 'Write a field name, a colon and an LCL expression.')
      continue
    }
    if (key.text === '__LCL_VERSION__') {
      if (declarations.length || rest.length !== 1 || rest[0].text !== '1')
        report(key, 'Use __LCL_VERSION__: 1 as the first declaration.')
    } else if (!/^[_\p{ID_Start}]/u.test(key.text) || !checkBinding(key.text))
      report(key, 'Choose a valid name outside the reserved LCL and task bindings.')
    checkExpression(rest, report)
    declarations.push({ key, value: rest })
  }
  if (pending.length) report(pending[0], 'Supply the next line after the continuation marker.')
  return { declarations, imports }
}

function readString(value: SourceToken[]) {
  if (value.length === 1) return /^(['"])([^'"\\]*)\1$/.exec(value[0].text)?.[2]
}

function checkPlaceholders(token: SourceToken, types: Map<string, string>, report: ReportIssue, section: string) {
  // Only simple replacement fields have unambiguous names without evaluating LCL.
  for (const match of token.text.matchAll(/\{\{|\}\}|\{\s*([_\p{ID_Start}][\p{ID_Continue}]*)\s*\}/gu)) {
    const name = match[1]
    if (!name) continue
    checkScope(section, name, token, report)
    if (!types.has(name) && !nativeCatalog.has(name)) {
      const start = token.start + match.index + match[0].indexOf(name)
      report({ ...token, start, text: name }, 'Unknown name in this f-string. Check the parameter or helper name.')
    }
  }
}

const scopeMessage = 'Use as_of_date in a task field or seeder field. Pass dates to helpers as arguments.'

function checkScope(section: string, name: string, token: SourceToken, report: ReportIssue) {
  if (section !== 'seeder' && ['business_calendar', 'next_seeder_date', 'seed_next'].includes(name))
    report(token, 'Only seeder fields can use ' + name + '. Pass a calendar and date to helpers from a task field.')
  else if (section !== 'tasks' && section !== 'seeder' && name === 'as_of_date') report(token, scopeMessage)
}

function validateField({ key, value }: FieldDeclaration, types: Map<string, string>, report: ReportIssue) {
  const path = key.text
  const [section, name, local] = path.split('.')
  const field = section === 'seeder' ? name : local
  const inTask = section === 'tasks' || section === 'seeder'
  if (section === 'seeder' && (!name || !getField(path))) report(key, 'Use seeder.<field> once per group.')
  if (section === 'tasks' && ['next_day_seeder', 'seeder'].includes(name))
    report(key, 'Move the continuation to seeder.argv.')
  const literal = value.map((t) => t.text).join('')
  if (path === 'seeder.argv' && literal !== 'seed_next(next_seeder_date)')
    report(key, 'Use seed_next(next_seeder_date) for seeder.argv.')
  if (
    path === 'seeder.expected_exit_codes' &&
    /^(?:None|none|\[(?:-?\d+,)*-?\d*,?\])$/.test(literal) &&
    !/^\[0,?\]$/.test(literal)
  )
    report(key, 'Omit seeder.expected_exit_codes or set it to [0].')
  const metadata = getField(path)
  const choice = readString(value)
  const first = value[0]
  const actual = types.get(path)
  if (
    section === 'parameters' &&
    (['default', 'parameters', 'tasks', 'calendars', 'calendar_tables'].includes(name) || hostNames.has(name))
  )
    report(key, 'Choose a distinct parameter name. Shared defaults and reserved bindings are unavailable.')
  if (section === 'tasks' && field === 'business_calendar')
    report(
      key,
      'Remove ' +
        path +
        '. Use seeder.business_calendar for the next Seed date. In ordinary tasks, use the calendar directly in not_before or skip_when.',
    )
  else if (['tasks', 'parameters'].includes(section) && (!field || !metadata))
    report(key, 'Unknown field. Use ' + section + '.<name>.<field>.')
  if (path === 'task_instance_id_template') report(key, 'Use tasks.<name>.task_instance_id_template for each task.')
  if (section === 'calendars' || section === 'calendar_tables')
    report(key, 'Use calendars.ALL_WEEKDAYS or a derived calendar directly in task expressions.')
  if (path === 'enabled' && (value.length !== 1 || !['true', 'false'].includes(first.text.toLowerCase())))
    report(first, 'Set enabled to the literal True or False.')
  if (path === 'task_group_template_id' && (choice?.trim() === '' || /^[rf]*f[r]?["']/i.test(first.text)))
    report(first, 'Use a fixed, non-empty string for task_group_template_id.')
  if (section === 'parameters' && choice !== undefined && field === 'type' && !scalarTypes.includes(choice))
    report(first, 'Choose "str", "int", "bool" or "float" for ' + path + '.')
  if (inTask && choice !== undefined && field === 'initial_state' && !initialStates.includes(choice))
    report(first, 'Set ' + path + ' to "Initialized" or "Paused".')
  if (inTask && field === 'retries' && /^-\d+$/.test(literal))
    report(first, 'Set ' + path + ' to zero or a positive integer.')
  if (inTask && field === 'priority') {
    const digits = literal.replace(/[()_]/g, '')
    const n = (digits.startsWith('-') ? -1 : 1) * Number(digits.replace(/^[+-]/, ''))
    if ((n < 0 || n > 9999) && actual === 'int')
      report(first, 'Set ' + path + ' to an integer from 0 to 9999. Higher values dispatch first.')
  }
  if (inTask && field === 'argv' && first.text === '[' && value.length === 2)
    report(first, 'Provide a command in ' + path + '.')
  const scoped = value.some((token) => ['for', 'as', '->'].includes(token.text))
  for (const [index, token] of value.entries()) {
    if (
      field === 'task_instance_id_template' &&
      /\bas_of_date\b/.test(token.text) &&
      (token.scope === 'identifier' || /^(?:f|fr|rf)["']/i.test(token.text))
    )
      report(token, 'Keep the task ID stable. Use as_of_date in scheduling fields only.')
    if (!scoped && /^(?:f|fr|rf)["']/i.test(token.text)) checkPlaceholders(token, types, report, section)
    const [parent, member] = token.text.split('.')
    if (!scoped && value[index - 1]?.text !== '.') checkScope(section, parent, token, report)
    const receiver = types.get(parent) ?? nativeCatalog.get(parent)?.type
    if (member && (parent === 'calendars' || receiver === 'BDCalendar') && !findSymbol(token.text, types))
      report(token, 'Unknown calendar member. Try calendars.ALL_WEEKDAYS or choose a calendar from completion.')
    else if (
      !scoped &&
      !receiver &&
      token.scope === 'identifier' &&
      !member &&
      value[index - 1]?.text !== '.' &&
      value[index + 1]?.text !== '=' &&
      !['env', 'use_calendar_manager', 'read_text_file', 'use_file_system_hardcoded_calendar_loader'].includes(parent)
    )
      report(
        token,
        'Unknown name in ' +
          path +
          '. Declare a helper or parameter.' +
          (field === 'business_calendar' ? ' Try calendars.ALL_WEEKDAYS.' : ''),
      )
  }
  const expected = field === 'default' && section === 'parameters' ? types.get(name) : metadata?.type
  if (!expected || !actual || actual === 'unknown' || expected === 'unknown') return
  if (actual === 'list' && expected.startsWith('list[')) return
  if (!actual.split(' | ').every((type) => expected.split(' | ').includes(type)))
    report(
      first,
      `${path} expects ${expected}. Found ${actual}.` +
        (field === 'business_calendar' ? ' Use calendars.ALL_WEEKDAYS without quotes.' : ''),
    )
}

export function analyzeTemplate(source: string) {
  const issues: StaticIssue[] = []
  const report: ReportIssue = ({ start, line, text }, message, first) => {
    if (issues.length < 100)
      issues.push({
        message,
        first,
        startLineNumber: line,
        endLineNumber: line,
        startColumn: start + 1,
        endColumn: start + 1 + text.length,
      })
  }
  const { declarations, imports } = readDeclarations(source, report)
  const types = new Map<string, string>()
  const definitions = new Map<string, FieldDeclaration>()
  const sections = new Map<string, SourceToken>()
  const keys = new Map<string, SourceToken>()
  const disabled = declarations.some(
    ({ key, value }) => key.text === 'enabled' && value[0].text.toLowerCase() === 'false',
  )
  for (const row of declarations) {
    const { key, value } = row
    const [root, name, field] = key.text.split('.')
    const first = keys.get(key.text)
    if (first) {
      report(key, `Declare ${key.text} only once. Its first definition is on line ${first.line}.`, first)
      continue
    }
    keys.set(key.text, key)
    if (disabled && !['enabled', 'task_group_template_id'].includes(root)) continue
    definitions.set(key.text, row)
    if (name && ['parameters', 'tasks'].includes(root)) sections.set(root + '.' + name, key)
    if (root === 'parameters' && field === 'type') {
      const kind = readString(value)
      types.set(name, kind && scalarTypes.includes(kind) ? kind : 'unknown')
    }
  }

  // Bound work on cyclic references and deep helper chains. Dynamic values stay unknown.
  for (let pass = 0; pass < 12; pass++) {
    let changed = false
    for (const [name, { value }] of definitions) {
      if (types.has(name) && types.get(name) !== 'unknown') continue
      const kind = inferExpression(value, types)
      types.set(name, kind)
      if (kind !== 'unknown') changed = true
    }
    if (!changed) break
  }

  const origin = { line: 1, start: 0, text: ' ', scope: '' }
  if (!definitions.has('task_group_template_id')) report(origin, 'Declare task_group_template_id as a string.')
  if (!disabled) {
    for (const token of imports) report(token, 'Keep the template in one file. Remove external imports.')
    if (!definitions.has('task_group_id_template')) report(origin, 'Define task_group_id_template for the group.')
    if (![...sections.keys()].some((key) => key.startsWith('tasks.'))) report(origin, 'Define at least one task.')
    for (const field of ['seeder.argv', 'seeder.not_before', 'seeder.business_calendar'])
      if (!definitions.has(field)) report(origin, 'Define ' + field + '.')
    for (const [prefix, token] of sections) {
      const required = prefix.startsWith('tasks.') ? ['task_instance_id_template', 'argv'] : ['type']
      for (const field of required) {
        const path = prefix + '.' + field
        if (!definitions.has(path)) report(token, 'Define ' + path + '.')
      }
    }
  }
  for (const row of definitions.values()) validateField(row, types, report)
  return { issues, types, keys: declarations.map((row) => row.key) }
}
