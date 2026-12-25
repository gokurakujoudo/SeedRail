import { fieldCatalog, hostNames, languageKeywords, nativeCatalog } from './lcl_catalog'

export type SourceToken = { text: string; start: number; line: number; scope: string; type?: string }

// Preserve UTF-16 offsets for Monaco. Dotted names stay together for member lookup.
const tokenPattern =
  /#.*|(?:[brf]|br|rb|fr|rf)?(?:"""(?:\\.|(?!""")[^\\])*?(?:"""|$)|'''(?:\\.|(?!''')[^\\])*?(?:'''|$)|"(?:\\.|[^"\\])*(?:"|$)|'(?:\\.|[^'\\])*(?:'|$))|(?:[_\p{ID_Start}][\p{ID_Continue}]*)(?:\.[_\p{ID_Start}][\p{ID_Continue}]*)*|(?:0x[_\da-f]+|0o[_0-7]+|0b[_01]+|(?:\d[\d_]*(?:\.[\d_]*)?|\.\d[\d_]*)(?:e[+-]?[\d_]+)?)|\*\*|\/\/|<<|>>|<=|>=|==|!=|\?\.|\?\?|->|\S/giu
const numericPattern =
  /^(?:0x(?:_?[0-9a-f])+|0b(?:_?[01])+|0o(?:_?[0-7])+|(?:\d(?:_?\d)*)?(?:\.(?:\d(?:_?\d)*)?)?(?:e[+-]?\d(?:_?\d)*)?)$/i

export function scanLine(text: string, line = 1): SourceToken[] {
  return Array.from(text.matchAll(tokenPattern), ({ 0: word, index: start }) => {
    const token = { text: word, start, line }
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
      else if (entry) scope = entry.type === word || entry.type === 'BDCalendar' ? 'type' : 'predefined'
      else if (fieldCatalog.has(word) || /^(tasks|parameters|seeder)\./.test(word)) scope = 'attribute.name'
      else if (/^(?:FRAME_PROXY|NEED_OVERRIDE|RUNTIME_OVERRIDE)$/.test(word)) scope = 'constant'
      return { ...token, scope }
    }
    return { ...token, scope: /^[()[\]{}:,.\\+*/%=!@<>&|^~?-]/.test(word) ? 'delimiter' : 'invalid' }
  })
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
      for (const match of word.matchAll(/\{\{|\}\}|\{([^{}]+)\}/g)) {
        if (!match[1]) continue
        const offset = start + match.index
        colors.push({ startIndex: offset, scopes: 'delimiter' })
        for (const inner of scanLine(match[1]))
          colors.push({ startIndex: offset + 1 + inner.start, scopes: inner.scope })
        colors.push({ startIndex: offset + match[0].length - 1, scopes: 'delimiter' })
        colors.push({ startIndex: offset + match[0].length, scopes: 'string' })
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
