import type * as Monaco from 'monaco-editor'
import { analyzeTemplate } from './lcl_analysis'
import { readInterpolations } from './interpolation_fields'
import { completeLinks, describeGroup } from './reference_links'
import {
  fieldCatalog,
  getField,
  initialStates,
  languageKeywords,
  LclCatalog,
  nativeCatalog,
  scalarTypes,
} from './lcl_catalog'
import { highlightLine, scanLine } from './lcl_scanner'
import { findSymbol } from './lcl_types'

type MonacoApi = typeof Monaco
type LclModel = Monaco.editor.ITextModel
type TemplateAnalysis = ReturnType<typeof analyzeTemplate>
const registered = new WeakSet<MonacoApi>()
const results = new WeakMap<LclModel, TemplateAnalysis>()
const tokenState: Monaco.languages.IState = {
  clone: () => tokenState,
  equals: (other) => other === tokenState,
}

function getSuggestions(prefix: string, types: Map<string, string>) {
  const entries: LclCatalog = new Map()
  const [path, ...parts] = prefix.split(':')
  const key = path.trim()
  const left = parts.length === 0
  const parent = /([_\p{ID_Start}][\p{ID_Continue}.]*)\.[\p{ID_Continue}]*$/u.exec(prefix)?.[1]
  const addMembers = (catalog: LclCatalog, owner: string) => {
    for (const [name, item] of catalog) {
      const label = name.slice(owner.length + 1)
      if (name.startsWith(owner + '.') && !label.includes('.')) entries.set(label, item)
    }
  }
  if (scanLine(prefix).at(-1)?.scope === 'comment') return entries
  if (left) {
    if (!parent) {
      for (const [name, item] of fieldCatalog) if (!name.includes('.')) entries.set(name, item)
    } else if (['tasks', 'parameters'].includes(parent)) {
      for (const path of types.keys()) {
        const [root, name] = path.split('.')
        if (root === parent) entries.set(name, { type: 'section', description: '本模板已声明的名称。' })
      }
    } else addMembers(fieldCatalog, parent.split('.')[0])
  } else if (parent) {
    addMembers(nativeCatalog, parent)
    addMembers(nativeCatalog, types.get(parent) ?? nativeCatalog.get(parent)?.type ?? '')
    addMembers(fieldCatalog, parent.split('.')[0])
  } else {
    if (key === 'seeder.business_calendar' || key.endsWith('.argv') || key.endsWith('.not_before')) {
      for (const [name, item] of nativeCatalog)
        if (name.startsWith('calendars.') && item.type === 'BDCalendar') entries.set(name, item)
    }
    const field = getField(key)
    if (field && (key.endsWith('.type') || key.endsWith('.initial_state'))) {
      const choices = key.endsWith('.type') ? scalarTypes : initialStates
      const quoted = /["'][\w]*$/.test(prefix)
      for (const name of choices)
        entries.set(quoted ? name : JSON.stringify(name), { type: 'str', description: field.description })
      return entries
    }
    for (const [name, type] of types)
      if (!name.includes('.') && name !== key) entries.set(name, { type, description: '当前模板中的推断类型。' })
    for (const [name, item] of nativeCatalog) if (!name.includes('.') && !entries.has(name)) entries.set(name, item)
    for (const name of languageKeywords)
      if (!entries.has(name)) entries.set(name, { type: 'keyword', description: 'LCL 关键字。' })
  }
  if (!key.startsWith('tasks.') && !key.startsWith('seeder.')) {
    entries.delete('as_of_date')
  }
  if (!key.startsWith('seeder.')) {
    entries.delete('business_calendar')
    entries.delete('next_seeder_date')
    entries.delete('seed_next')
  }
  return entries
}

function readPrefix(model: LclModel, line: number, prefix: string) {
  for (let i = line - 1; i > 0; i--) {
    const text = model.getLineContent(i)
    const end = scanLine(text)
      .filter((t) => t.scope !== 'comment')
      .at(-1)
    if (end?.text !== '\\') break
    prefix = text.slice(0, end.start) + ' ' + prefix
  }
  return prefix
}

function readHoverToken(line: string, column: number) {
  const target = column - 1
  const token = scanLine(line).find((t) => t.start <= target && target < t.start + t.text.length)
  if (token && /^(?:f|fr|rf)["']/i.test(token.text)) {
    for (const field of readInterpolations(token.text)) {
      const offset = token.start + field.start
      const inner = scanLine(field.text).find(
        (t) => offset + t.start <= target && target < offset + t.start + t.text.length,
      )
      if (inner) return { ...inner, start: offset + inner.start }
    }
  }
  return token
}

export function getAnalysis(model: LclModel) {
  return results.get(model) ?? analyzeTemplate(model.getValue())
}

function registerLanguage(api: MonacoApi) {
  const { languages } = api
  api.editor.defineTheme('seedrail-lcl', {
    base: 'vs',
    inherit: true,
    rules: [
      { token: 'attribute.name', foreground: '1A4E77' },
      { token: 'argument.name', foreground: '81521E' },
      { token: 'task.name', foreground: '1A4E77', fontStyle: 'bold' },
      { token: 'string', foreground: '006A4C' },
      { token: 'type', foreground: '71439D', fontStyle: 'bold' },
      { token: 'number', foreground: '92490C' },
      { token: 'keyword', foreground: '6040A1' },
      { token: 'predefined', foreground: '0B6880' },
      { token: 'identifier', foreground: '24374D' },
      { token: 'delimiter', foreground: '566977' },
      { token: 'comment', foreground: '65756E', fontStyle: 'italic' },
      { token: 'invalid', foreground: 'B42318' },
    ],
    colors: {
      'editor.lineHighlightBackground': '#F2F8F5',
      'editor.lineHighlightBorder': '#F2F8F5',
      'editorLineNumber.foreground': '#74847F',
      'editorLineNumber.activeForeground': '#00553D',
      'editorError.foreground': '#B42318',
    },
  })
  languages.register({ id: 'lcl', extensions: ['.lclcfg'] })
  languages.setLanguageConfiguration('lcl', {
    comments: { lineComment: '#' },
    wordPattern: /[_\p{ID_Start}][\p{ID_Continue}]*/gu,
    brackets: [
      ['(', ')'],
      ['[', ']'],
      ['{', '}'],
    ],
    autoClosingPairs: ['()', '[]', '{}', '""', "''"].map((pair) => ({ open: pair[0], close: pair[1] })),
  })
  languages.setTokensProvider('lcl', {
    getInitialState: () => tokenState,
    tokenize: (line) => ({ endState: tokenState, tokens: highlightLine(line) }),
  })
  languages.registerSignatureHelpProvider?.('lcl', {
    signatureHelpTriggerCharacters: ['(', ','],
    provideSignatureHelp(model, position) {
      const prefix = model.getLineContent(position.lineNumber).slice(0, position.column - 1)
      return describeGroup(model, readPrefix(model, position.lineNumber, prefix))
    },
  })
  languages.registerCompletionItemProvider('lcl', {
    triggerCharacters: ['.', ':', '{', '"'],
    provideCompletionItems(model, position) {
      const line = model.getLineContent(position.lineNumber)
      const prefix = line.slice(0, position.column - 1)
      const word = model.getWordUntilPosition(position)
      const range = {
        startLineNumber: position.lineNumber,
        endLineNumber: position.lineNumber,
        startColumn: word.startColumn,
        endColumn: word.endColumn,
      }
      const fullPrefix = readPrefix(model, position.lineNumber, prefix)
      const options = getSuggestions(fullPrefix, getAnalysis(model).types)
      const pending = completeLinks(model, fullPrefix, options)
      function buildSuggestions() {
        const kinds = languages.CompletionItemKind
        const suggestions = Array.from(options, ([label, item], index) => {
          const callable = item.args !== undefined || item.type.startsWith('callable(')
          const suffix =
            callable && line[position.column - 1] !== '('
              ? item.args === '' || item.type.startsWith('callable()')
                ? '()'
                : '($0)'
              : ''
          return {
            label,
            range,
            insertText: label + suffix,
            insertTextRules: languages.CompletionItemInsertTextRule.InsertAsSnippet,
            sortText: String(index).padStart(5, '0'),
            kind: callable ? kinds.Function : item.type === 'keyword' ? kinds.Keyword : kinds.Field,
            detail: item.args !== undefined ? `${label}(${item.args}) → ${item.type}` : item.type,
            documentation: item.description,
          }
        })
        return { suggestions }
      }
      return pending ? pending.then(buildSuggestions) : buildSuggestions()
    },
  })
  languages.registerHoverProvider('lcl', {
    provideHover(model, position) {
      const line = model.getLineContent(position.lineNumber)
      const token = readHoverToken(line, position.column)
      if (!token || token.scope === 'comment' || token.scope === 'argument.name') return
      const { types, hints } = getAnalysis(model)
      const name = token.text
      const field = getField(name)
      const item = field ?? findSymbol(name, types)
      const type =
        hints.get(position.lineNumber + ':' + token.start) ??
        types.get(name) ??
        (item?.args !== undefined ? 'callable(' + item.args + ') → ' + item.type : item?.type) ??
        token.type
      if (!type) return
      const title = token.type ? type : name + ' · ' + type
      const contents = [{ value: '`' + title + '`' }]
      if (field && field.type !== type) {
        const expected = name.endsWith('.default') ? (types.get(name.split('.')[1]) ?? field.type) : field.type
        contents.push({ value: '字段类型 `' + expected + '`' })
      }
      if (item) contents.push({ value: item.description })
      return { contents }
    },
  })
}

export function createLclModel(api: MonacoApi, source: string, publish?: (keys: TemplateAnalysis['keys']) => void) {
  if (!registered.has(api)) {
    registerLanguage(api)
    registered.add(api)
  }
  const model = api.editor.createModel(source, 'lcl')
  function refreshDiagnostics() {
    const analysis = analyzeTemplate(model.getValue())
    results.set(model, analysis)
    publish?.(analysis.keys)
    api.editor.setModelMarkers(
      model,
      'seedrail-lcl',
      analysis.issues.map(({ first, ...issue }) => ({
        ...issue,
        relatedInformation: first && [
          {
            resource: model.uri,
            message: 'First declaration of ' + first.text,
            startLineNumber: first.line,
            endLineNumber: first.line,
            startColumn: first.start + 1,
            endColumn: first.start + first.text.length + 1,
          },
        ],
        source: 'SeedRail LCL',
        severity: api.MarkerSeverity.Error,
      })),
    )
  }
  refreshDiagnostics()
  let timer: number
  const change = model.onDidChangeContent((event) => {
    results.delete(model)
    window.clearTimeout(timer)
    if (event?.isFlush) return refreshDiagnostics()
    timer = window.setTimeout(refreshDiagnostics, 200)
  })
  model.onWillDispose(() => {
    window.clearTimeout(timer)
    results.delete(model)
    change.dispose()
  })
  return model
}
