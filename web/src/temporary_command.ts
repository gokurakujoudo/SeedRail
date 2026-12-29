import { readExitCodes } from './exit_code_json'

const numbers = ['priority', 'retries']
export function buildTask(data: FormData, argv: string[]) {
  const result: Record<string, unknown> = { argv }
  for (const [name, value] of data) {
    const text = String(value).trim()
    if (!text) continue
    if (numbers.includes(name)) result[name] = Number(text)
    else if (['deadline', 'not_before'].includes(name)) result[name] = new Date(text).toISOString()
    else if (['timeout', 'retry_delay'].includes(name)) result[name] = 'PT' + text + 'S'
    else if (name === 'tags')
      result.tags = text
        .split(',')
        .map((v) => v.trim())
        .filter(Boolean)
    else if (['depends', 'env', 'expected_exit_codes'].includes(name)) {
      try {
        result[name] = name === 'expected_exit_codes' ? readExitCodes(text) : JSON.parse(text)
      } catch {
        throw Error(name + ' 的 JSON 格式有误')
      }
    } else result[name] = text
  }
  return result
}
