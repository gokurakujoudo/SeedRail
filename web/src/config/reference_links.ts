import type * as Monaco from 'monaco-editor'
import type { LclCatalog } from './lcl_catalog'
import { scanLine } from './lcl_scanner'
import type { ConfigDesk } from './use_config_desk'
import type { ConfigCatalog } from './config_client'
import { getSignature } from './reference_signatures'

export type TaskLink = { template: string; task: string; line?: number }
export type ReferenceBridge = {
  desk: ConfigDesk
  template?: string
  historical?: boolean
  jump: (target: TaskLink, reverse: boolean) => void
}
export const bridges = new WeakMap<Monaco.editor.ITextModel, () => ReferenceBridge | undefined>()

function parseGroup(text: string) {
  const literal = /^groups\s*(?:\.\s*([\p{ID_Continue}]+)|\[\s*["']([^"']+)["']\s*\])\s*\(/u.exec(text)
  return literal?.[1] || literal?.[2] || ''
}

export function resolveLink(source: string, line: number, column: number, template: string): TaskLink | undefined {
  const rows = source.split(/\r?\n/)
  let row = rows[line - 1] || ''
  for (let i = line - 2; i >= 0 && /\\\s*$/.test(rows[i]); i--) {
    const previous = rows[i].replace(/\\\s*$/, ' ')
    row = previous + row
    column += previous.length
  }
  const tokens = scanLine(row)
  const index = tokens.findIndex((t) => t.start < column && column <= t.start + t.text.length)
  if (index < 0) return
  const token = tokens[index]
  if (
    token.text.startsWith('groups.') ||
    token.text === 'groups' ||
    (tokens[index - 2]?.text === 'groups' && tokens[index - 1]?.text === '[')
  ) {
    const start = token.text.startsWith('groups') ? token.start : tokens[index - 2].start
    const group = parseGroup(row.slice(start))
    if (group) return { template: group, task: '' }
  }
  if (token.scope === 'comment' || token.scope === 'string') return
  const [owner, task] = token.text.split('.')
  if (tokens[index - 1]?.text === '.' && tokens[index - 2]?.text === ')') {
    let depth = 1
    for (let i = index - 3; i >= 0; i--) {
      depth += Number(tokens[i].text === ')') - Number(tokens[i].text === '(')
      if (depth === 0) {
        const start = i - (tokens[i - 1]?.text === ']' ? 4 : 1)
        const name = parseGroup(row.slice(tokens[start]?.start))
        if (name) return { template: name, task: owner }
        break
      }
    }
  }
  if (owner === 'tasks' && task) return { template, task }
  if (owner === 'seeder') return { template, task: 'seeder' }
  if (task && /^[\p{ID_Continue}]+$/u.test(owner)) {
    const lines = source
      .split(/\r?\n/)
      .map((s) => s.split(':'))
      .filter(([k]) => k.trim() === owner)
    if (lines.length === 1) {
      const name = parseGroup(lines[0].slice(1).join(':').trim())
      if (name) return { template: name, task }
    }
  }
}

export function locateTask(source: string, name: string) {
  const index = source
    .split(/\r?\n/)
    .findIndex((line) => line.trimStart().startsWith(name === 'seeder' ? 'seeder.' : 'tasks.' + name + '.'))
  return index + 1
}

export async function readActive(desk: ConfigDesk, template: string) {
  const catalog = await desk.callConfig<ConfigCatalog>('status')
  const file = catalog.files.find((f) => f.template === template)
  const version = catalog.versions.find((v) => v.template === template && v.version === file?.published)
  if (!version?.official || file?.disabled) throw Error('未找到可查看的激活版本，无法定位。')
  return desk.readVersion(version)
}

export function listTasks(source: string) {
  return [
    ...new Set(
      source
        .split(/\r?\n/)
        .map((s) => /^\s*tasks\.([^.:\s]+)\./.exec(s)?.[1])
        .filter(Boolean) as string[],
    ),
  ]
}

export function completeLinks(model: Monaco.editor.ITextModel, prefix: string, entries: LclCatalog) {
  const bridge = bridges.get(model)?.()
  if (!bridge) return
  const { desk } = bridge
  if (/:\s*.*\btasks\.[\p{ID_Continue}]*$/u.test(prefix)) {
    entries.clear()
    for (const name of listTasks(model.getValue()))
      entries.set(name, { type: 'Dependency', description: '本组依赖 · F12 查看定义' })
  }
  if (bridge.historical) return
  if (/\bgroups\.[\p{ID_Continue}]*$/u.test(prefix)) {
    entries.clear()
    for (const file of desk.catalog.files)
      if (/^[_\p{ID_Start}][\p{ID_Continue}]*$/u.test(file.template))
        entries.set(file.template, {
          type: 'GroupReference',
          description:
            file.published && !file.disabled
              ? '已激活的任务组，按身份参数顺序传值。'
              : '无可用的激活版本，仅按声明的键建立依赖。',
        })
  }
  if (/\bgroups\[\s*["']?[^"'\]]*$/.test(prefix)) {
    entries.clear()
    for (const file of desk.catalog.files)
      entries.set(/["'][^"']*$/.test(prefix) ? file.template : JSON.stringify(file.template), {
        type: 'GroupReference',
        description: '按已登记模板 ID 引用。',
      })
  }
  const name = parseGroup(prefix.slice(prefix.lastIndexOf('groups')))
  if (name && /\)\s*\.[\p{ID_Continue}]*$/u.test(prefix)) {
    return readActive(desk, name)
      .then((row) => {
        entries.clear()
        for (const task of [...listTasks(row.source), 'seeder'])
          entries.set(task, { type: 'Dependency', description: name + ' · v' + row.official + ' · F12 查看定义' })
      })
      .catch(() => entries.clear())
  }
}

export async function describeGroup(model: Monaco.editor.ITextModel, prefix: string) {
  const link = bridges.get(model)?.()
  if (!link || link.historical) return
  const expression = prefix.slice(prefix.lastIndexOf('groups'))
  const name = parseGroup(expression)
  if (!name) return
  const signature = await getSignature(link, name)
  if (!signature) return
  const { fields, types, version } = signature
  const parameters = fields.map((field, i) => ({ label: field + ': ' + types[i] }))
  const owner = expression.slice(0, expression.indexOf('('))
  const label = owner + '(' + parameters.map((p) => p.label).join(', ') + ')'
  const args = scanLine(expression.slice(owner.length + 1))
  let depth = 0,
    activeParameter = 0
  for (const token of args) {
    if ('([{'.includes(token.text)) depth++
    if (')]}'.includes(token.text)) depth--
    if (depth < 0) return
    if (depth === 0 && token.text === ',') activeParameter++
  }
  return {
    value: {
      signatures: [{ label, parameters, documentation: '已激活 main · v' + version }],
      activeParameter,
      activeSignature: 0,
    },
    dispose: () => {},
  }
}

export function bindNavigation(
  control: Monaco.editor.IStandaloneCodeEditor,
  model: Monaco.editor.ITextModel,
  current: () => ReferenceBridge | undefined,
) {
  bridges.set(model, current)
  function navigate(position: Monaco.IPosition | null, reverse: boolean) {
    const bridge = current()
    if (!bridge || !position) return
    const target = resolveLink(
      model.getValue(),
      position.lineNumber,
      position.column,
      bridge.template || bridge.desk.template,
    )
    bridge.jump(target ?? { template: '', task: '' }, reverse)
  }
  control.onKeyDown?.((event) => {
    if (event.browserEvent.key === 'F12') {
      event.preventDefault()
      event.stopPropagation()
      navigate(control.getPosition(), event.shiftKey)
    }
  })
  control.onMouseDown?.((event) => {
    if (event.event.ctrlKey || event.event.metaKey) navigate(event.target.position, false)
  })
}
