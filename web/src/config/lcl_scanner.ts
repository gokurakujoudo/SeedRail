import { fieldCatalog, hostNames, languageKeywords, nativeCatalog } from './lcl_catalog'
import { readInterpolations, scanInterpolation } from './interpolation_fields'

export type SourceToken = { text: string; start: number; line: number; scope: string; type?: string }

// Preserve UTF-16 offsets for Monaco. Dotted names stay together for member lookup.
const tokenPattern =
  /#.*|((?:f|fr|rf)(?:"""|'''|"|'))|(?:[br]|br|rb)?(?:"""(?:\\.|(?!""")[^\\])*?(?:"""|$)|'''(?:\\.|(?!''')[^\\])*?(?:'''|$)|"(?:\\.|[^"\\])*(?:"|$)|'(?:\\.|[^'\\])*(?:'|$))|(?:[_\p{ID_Start}][\p{ID_Continue}]*)(?:\.[_\p{ID_Start}][\p{ID_Continue}]*)*|(?:0x[_\da-f]+|0o[_0-7]+|0b[_01]+|(?:\d[\d_]*(?:\.[\d_]*)?|\.\d[\d_]*)(?:e[+-]?[\d_]+)?)|\*\*|\/\/|<<|>>|<=|>=|==|!=|\?\.|\?\?|->|\S/giu
const numericPattern =
  /^(?:0x(?:_?[0-9a-f])+|0b(?:_?[01])+|0o(?:_?[0-7])+|(?:\d(?:_?\d)*)?(?:\.(?:\d(?:_?\d)*)?)?(?:e[+-]?\d(?:_?\d)*)?)$/i

export function isNamedArgument(tokens: SourceToken[], index: number) {
  // The scanner keeps equality and comparison operators as whole tokens.
  return tokens[index + 1]?.text === '=' && /^[_\p{ID_Start}][\p{ID_Continue}]*$/u.test(tokens[index].text)
}

function* readWords(text: string) {
  const matcher = new RegExp(tokenPattern)
  for (let match = matcher.exec(text); match; match = matcher.exec(text)) {
    const start = match.index
    if (match[1]) {
      const { end, closed } = scanInterpolation(text, start, match[1])
      matcher.lastIndex = end
      yield { word: text.slice(start, end), start, closed }
    } else yield { word: match[0], start, closed: undefined }
  }
}

export function scanLine(text: string, line = 1): SourceToken[] {
  const tokens = Array.from(readWords(text), ({ word, start, closed }) => {
    const token = { text: word, start, line }
    if (closed !== undefined) return { ...token, scope: closed ? 'string' : 'invalid', type: 'str' }
    if (word.startsWith('#')) return { ...token, scope: 'comment' }
    const quoted = /^([rbf]*?)("""|'''|"|')/i.exec(word)
    if (quoted) {
      const [, prefix, quote] = quoted
      const closed = word.length >= prefix.length + quote.length * 2 && word.endsWith(quote)
      const scope = closed ? 'string' : 'invalid'
      return { ...token, scope, type: /b/i.test(prefix) ? 'bytes' : 'str' }
    }
    if (/^\d|^\.\d/.test(word)) {
      const type = /^0x/i.test(word) || !/[.e]/i.test(word) ? 'int' : 'float'
      return { ...token, scope: numericPattern.test(word) ? 'number' : 'invalid', type }
    }
    if (/^[_\p{ID_Start}]/u.test(word)) {
      const entry = nativeCatalog.get(word)
      let scope = 'identifier'
      if (languageKeywords.has(word) || ['using', 'import'].includes(word)) scope = 'keyword'
      else if (entry) scope = entry.type === word ? 'type' : 'predefined'
      else if (fieldCatalog.has(word) || /^(tasks|parameters|seeder)\./.test(word)) scope = 'attribute.name'
      else if (/^(?:FRAME_PROXY|NEED_OVERRIDE|RUNTIME_OVERRIDE)$/.test(word)) scope = 'constant'
      return { ...token, scope }
    }
    return { ...token, scope: /^[()[\]{}:,.\\+*/%=!@<>&|^~?-]/.test(word) ? 'delimiter' : 'invalid' }
  })
  for (const [i, token] of tokens.entries()) if (isNamedArgument(tokens, i)) token.scope = 'argument.name'
  return tokens
}

export function highlightLine(text: string) {
  const colors: { startIndex: number; scopes: string }[] = []
  const tokens = scanLine(text)
  const typed = /^parameters\.[^.]+\.type$/.test(tokens[0]?.text)
  for (const { scope, start, text: word } of tokens) {
    colors.push({ startIndex: start, scopes: typed && scope === 'string' ? 'type' : scope })
    if (
      start === tokens[0].start &&
      /^tasks\.[^.]+\./.test(word) &&
      (tokens[1]?.text === ':' || (tokens[1]?.text === '!' && tokens[2]?.text === ':'))
    ) {
      colors.push({ startIndex: start + 6, scopes: 'task.name' })
      colors.push({ startIndex: start + word.indexOf('.', 6), scopes: scope })
    }
    if (scope === 'string' && /^(?:f|fr|rf)["']/i.test(word)) {
      for (const field of readInterpolations(word)) {
        const offset = start + field.start
        colors.push({ startIndex: offset - 1, scopes: 'delimiter' })
        for (const inner of scanLine(field.text)) colors.push({ startIndex: offset + inner.start, scopes: inner.scope })
        colors.push({ startIndex: offset + field.text.length, scopes: 'delimiter' })
        colors.push({ startIndex: offset + field.text.length + 1, scopes: 'string' })
      }
    }
  }
  return colors
}

export function checkBinding(name: string) {
  return (
    !name.startsWith('__') &&
    !hostNames.has(name.split('.')[0]) &&
    name
      .split('.')
      .every((part) => !languageKeywords.has(part) && !/^(FRAME_PROXY|NEED_OVERRIDE|RUNTIME_OVERRIDE)$/.test(part))
  )
}
