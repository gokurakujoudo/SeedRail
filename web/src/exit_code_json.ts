// The service accepts integers wider than a JavaScript number. Only definitions
// carry these lists; operation receipts, logs and rule replies use normal JSON.
const definitionPaths = new Set([
  'config/review',
  'config/simulate_review',
  'config/preview',
  'seeders/history',
  'temporary-tasks/preview',
])
export function readReply(path: string, reply: Response) {
  const endpoint = path.split('?', 1)[0]
  if (
    !reply.ok ||
    !(definitionPaths.has(endpoint) || /^(?:executions(?:\/\d+)?|temporary-tasks\/previews\/[^/]+)$/.test(endpoint))
  )
    return reply.json()
  return reply.text().then((source) => readDocument(source))
}

// Match complete JSON tokens so a number in an argument, a string escape,
// a fraction or an exponent never becomes an exit code.
const tokens = /"(?:[^"\\]|\\.)*"|-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?/g
function readDocument(source: string, rootCodes = false) {
  const data = JSON.parse(source)
  if ((!rootCodes && !source.includes('expected_exit_codes')) || !/\d{16}/.test(source)) return data
  // A second parse supplies the spelling of long integers on ES2022 browsers.
  // Walk both trees by key, never by token order or by the rounded value.
  const quoted = source.replace(tokens, (token) => (/^-?\d{16,}$/.test(token) ? JSON.stringify(token) : token))
  function restore(item: unknown, raw: unknown, codes: boolean) {
    if (!item || typeof item !== 'object') return
    if (codes && Array.isArray(item)) {
      const values = raw as unknown[]
      item.forEach((value, index) => {
        const literal = values[index]
        if (typeof value === 'number' && !Number.isSafeInteger(value) && typeof literal === 'string')
          item[index] = BigInt(literal)
      })
    } else {
      for (const [key, child] of Object.entries(item))
        restore(child, (raw as Record<string, unknown>)[key], key === 'expected_exit_codes')
    }
  }
  restore(data, JSON.parse(quoted), rootCodes)
  return data
}

export function readExitCodes(text: string) {
  return readDocument(text, true)
}

// Insert only decimal digits produced from bigint values. A marker absent from
// the serialized document protects all existing string values and object keys.
export function definitionJSON(value: unknown, indent?: number) {
  const integers: string[] = []
  const text = JSON.stringify(
    value,
    (_, item) => {
      if (typeof item !== 'bigint') return item
      integers.push(String(item))
      return null
    },
    indent,
  )
  if (!integers.length) return text
  let marker = '__seedrail_integer__'
  while (text.includes(marker)) marker += marker
  let index = 0
  return JSON.stringify(value, (_, item) => (typeof item === 'bigint' ? marker : item), indent).replaceAll(
    JSON.stringify(marker),
    () => integers[index++],
  )
}
