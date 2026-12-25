import { it, expect } from 'vitest'
import { connectCells, placeCells, width, height, left, top, square } from '../../src/grid/grid_geometry'
import { GridCell, getId } from '../../src/grid/grid_order'

const days = ['2026-12-11', '2026-12-14', '2026-12-15', '2026-12-16']
const rows = ['carry', 'fx', 'primary', 'backup', 'choose', 'validate', 'publish', 'archive']
const prices = days.map((as_of_date) =>
  rows.map((id) => ({ key: { task_instance_id: 'market.UK.' + id, as_of_date } }) as GridCell),
)
const coords = placeCells(prices.flat(), days, prices[0])
const getKey = (id: string, day = 1) => getId(prices[day][rows.indexOf(id)].key)
const getPoints = (path: string) =>
  [...path.matchAll(/(-?[\d.]+) (-?[\d.]+)/g)].map(([, x, y]) => [Number(x), Number(y)])

it('separates competing feeds and sends different arrows from the chosen feed to three subscribers', () => {
  const focus = getKey('choose')
  const links = [
    ...['fx', 'backup', 'primary'].map((id) => ({ a: getKey(id), b: focus, used: id !== 'primary' })),
    ...['publish', 'validate', 'archive'].map((id) => ({ a: focus, b: getKey(id), used: true })),
  ]
  const result = connectCells(coords, focus, links)
  expect(result.map(({ path, ...link }) => link)).toEqual(links)
  const ports = new Set<string>()
  const lanes = new Set<number>()
  for (const { a, b, path } of result) {
    const points = getPoints(path)
    const start = points[0]
    const end = points.at(-1)!
    const from = coords.get(a)!
    const to = coords.get(b)!
    const side = b === focus ? -1 : 1
    if (Math.abs(from.y - to.y) === height) {
      expect(start[0]).toBe(from.x + width / 2)
      expect(end[0]).toBe(start[0])
      expect(Math.abs(start[1] - end[1])).toBe(height - square - 4)
      ports.add((b === focus ? end : start).join(','))
      continue
    }
    expect(start[0]).toBe(from.x + width / 2 + side * (square / 2 + (a === focus ? 3 : 1)))
    expect(end[0]).toBe(to.x + width / 2 + side * (square / 2 + (b === focus ? 3 : 1)))
    expect(Math.abs(start[1] - from.y - height / 2)).toBeLessThan(square / 2)
    expect(Math.abs(end[1] - to.y - height / 2)).toBeLessThan(square / 2)
    ports.add((b === focus ? end : start).join(','))
    lanes.add((side === -1 ? Math.min : Math.max)(...points.map(([x]) => x)))
  }
  expect(ports.size).toBe(6)
  expect(lanes.size).toBe(4)
})

it('routes weekend carries, long corrections and earlier dates through clear gutters', () => {
  const focus = getKey('carry', 0)
  const links = [
    { a: getKey('publish'), b: focus },
    { a: focus, b: getKey('carry') },
    { a: getKey('carry', 2), b: focus },
    { a: focus, b: getKey('carry', 3) },
    { a: focus, b: getKey('archive', 3) },
  ]
  const routes = connectCells(coords, focus, links)
  expect(routes).toHaveLength(links.length)
  expect(coords.get(focus)).toMatchObject({ x: left, y: top })
  for (const { path, a, b } of routes) {
    const points = getPoints(path)
    const first = coords.get(a)!
    const last = coords.get(b)!
    const direction = Math.sign(last.x - first.x)
    expect(points[0][0]).toBe(first.x + width / 2 + direction * (square / 2 + (a === focus ? 3 : 1)))
    expect(points.at(-1)![0]).toBe(last.x + width / 2 - direction * (square / 2 + (b === focus ? 3 : 1)))
    for (let i = 1; i < points.length; i++) {
      const [x, y] = points[i - 1]
      const [xx, yy] = points[i]
      expect(y).toBeGreaterThan(top)
      expect(y).toBeLessThan(top + rows.length * height)
      for (const position of coords.values()) {
        const cx = position.x + width / 2
        const cy = position.y + height / 2
        const dx = Math.max(cx - Math.max(x, xx), Math.min(x, xx) - cx)
        const dy = Math.max(cy - Math.max(y, yy), Math.min(y, yy) - cy)
        expect(Math.max(dx, dy)).toBeGreaterThan(square / 2)
      }
    }
  }
})

it('uses opposite row gutters for two historical prices consumed by one closing task', () => {
  const focus = getKey('archive', 3)
  const links = [0, 1].map((day) => ({ a: getKey('publish', day), b: focus }))
  const gutters = connectCells(coords, focus, links).map(({ path }) => {
    const points = getPoints(path)
    return points.find(([x], i) => i > 0 && Math.abs(points[i - 1][0] - x) > width / 2)![1]
  })
  expect(gutters[0]).not.toBe(gutters[1])
})

it('fits three separate feed routes beside the first date without going under the sticky task names', () => {
  const focus = getKey('choose', 0)
  const positions = placeCells(prices.flat(), days, prices[0], 8)
  const inputs = ['carry', 'fx', 'primary'].map((id) => ({ a: getKey(id, 0), b: focus }))
  const lanes = connectCells(positions, focus, inputs)
    .map(({ path }) => Math.min(...getPoints(path).map(([x]) => x)))
    .sort((a, b) => a - b)
  expect(width).toBe(48)
  expect(lanes[0]).toBeGreaterThanOrEqual(left + 2)
  expect(lanes[1] - lanes[0]).toBeGreaterThanOrEqual(3.5)
  expect(lanes[2] - lanes[1]).toBeGreaterThanOrEqual(3.5)
})

it('omits missing or filtered endpoints without changing the other dates', () => {
  const focus = getKey('carry')
  const link = { a: getKey('publish', 0), b: focus }
  expect(connectCells(coords, focus, [link])[0].path).toBeTruthy()
  expect(connectCells(coords, 'restricted', [{ a: 'restricted', b: focus }])).toEqual([])
  expect(connectCells(coords, focus, [{ a: 'restricted', b: focus }])).toEqual([])
})
