export function isDate(value: string) {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(value) || value.startsWith('0000')) return false
  const date = new Date(value + 'T00:00:00Z')
  return Number.isFinite(date.valueOf()) && date.toISOString().slice(0, 10) === value
}
export function shiftDay(day: string, delta: number) {
  const date = new Date(day)
  date.setUTCDate(date.getUTCDate() + delta)
  return date.getUTCFullYear() >= 1 && date.getUTCFullYear() <= 9999 ? date.toISOString().slice(0, 10) : day
}
export function localDate(at = new Date()) {
  return new Date(at.getTime() - at.getTimezoneOffset() * 60000).toISOString().slice(0, 10)
}
export function describeOffset(minutes: number) {
  const n = Math.abs(minutes)
  return (
    'UTC' +
    (minutes > 0 ? '-' : '+') +
    String(Math.floor(n / 60)).padStart(2, '0') +
    ':' +
    String(n % 60).padStart(2, '0')
  )
}
// A wall clock time can have zero, one or two valid offsets on a DST transition day.
export function localOptions(input: string, offsetAt = (date: Date) => date.getTimezoneOffset()) {
  if (!isDate(input.slice(0, 10)) || !/^[T ]([01]\d|2[0-3]):[0-5]\d(:[0-5]\d)?$/.test(input.slice(10))) return []
  const wall = Date.parse(input.replace(' ', 'T') + 'Z')
  const offsets = new Set([-1, 0, 1].map((day) => offsetAt(new Date(wall + day * 86400000))))
  return [...offsets].flatMap((offset) => {
    const at = new Date(wall + offset * 60000)
    if (at.getUTCFullYear() < 1 || at.getUTCFullYear() > 9999) return []
    return offsetAt(at) === offset ? [{ value: at.toISOString(), label: describeOffset(offset) }] : []
  })
}
