type FormatField = { start: number; text: string }

// Offsets stay in UTF-16 code units, like Monaco's columns. A format spec may contain its own fields.
export function readInterpolations(literal: string) {
  const fields: FormatField[] = []
  const head = /^(?:f|rf|fr)("""|'''|"|')/i.exec(literal)
  if (!head) return fields
  return scanInterpolation(literal, 0, head[0], fields).closed ? fields : []
}

// At the top level only the outer delimiter closes the token. Inside a replacement
// field the same delimiter can open a string argument, even one containing braces.
export function scanInterpolation(literal: string, offset: number, opening: string, fields?: FormatField[]) {
  const closing = opening.replace(/^[fr]+/i, '')
  const end = literal.length
  let cursor = offset + opening.length
  let closed = false
  function skipString(quote: string) {
    const delimiter = literal.startsWith(quote.repeat(3), cursor) ? quote.repeat(3) : quote
    cursor += delimiter.length
    while (cursor < end && !literal.startsWith(delimiter, cursor)) cursor += literal[cursor] === '\\' ? 2 : 1
    cursor += delimiter.length
  }
  function scanText(level: number) {
    if (level > 32) {
      cursor = end
      return
    }
    while (cursor < end) {
      if (!level && literal.startsWith(closing, cursor)) {
        cursor += closing.length
        closed = true
        return
      }
      const ch = literal[cursor++]
      if (level && ch === '}') return
      if (ch === '\\' || (ch === '{' && literal[cursor] === '{')) {
        cursor++
        continue
      }
      if (ch !== '{') continue
      const start = cursor
      let depth = 0
      while (cursor < end) {
        const next = literal[cursor]
        if (next === '"' || next === "'") {
          skipString(next)
          continue
        }
        if (!depth && (next === '}' || next === ':' || (next === '!' && literal[cursor + 1] !== '='))) break
        if ('([{'.includes(next)) depth++
        if (')]}'.includes(next)) depth--
        cursor++
      }
      if (cursor >= end) return
      fields?.push({ start: start - offset, text: literal.slice(start, cursor).replace(/=\s*$/, '') })
      if (literal[cursor] === '!') cursor += 2
      if (literal[cursor++] === ':') scanText(level + 1)
    }
  }
  scanText(0)
  return { end: Math.min(cursor, end), closed }
}
