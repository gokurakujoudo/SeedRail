import { expect, it } from 'vitest'
import { layoutTasks, nodeHeight, nodeWidth } from '../../src/grid/dag_layout'
import { type GridCell } from '../../src/grid/grid_order'

type DiagramPlan = ReturnType<typeof layoutTasks>
type PointPair = [number, number]
function makeTask(task: string, ...parents: GridCell[]) {
  const keys = parents.map((p) => p.key)
  return {
    key: { task_instance_id: 'fund_nav("UK").' + task, as_of_date: '2026-12-14' },
    parents: keys,
    candidate_parents: keys,
    evidence_parents: keys,
  } as GridCell
}

function sampleCurve(path: string) {
  expect(path.replace(/[^A-Z]/g, '')).toMatch(/^MC+$/)
  const [first, ...spans] = path
    .slice(1)
    .split('C')
    .map((part) => part.trim().split(/\s+/).map(Number))
  const points: PointPair[] = [[first[0], first[1]]]
  for (const [a, b, c, d, x, y] of spans) {
    const [u, v] = points.at(-1)!
    for (let i = 1; i <= 32; i++) {
      const t = i / 32
      const s = 1 - t
      points.push([
        s ** 3 * u + 3 * s * s * t * a + 3 * s * t * t * c + t ** 3 * x,
        s ** 3 * v + 3 * s * s * t * b + 3 * s * t * t * d + t ** 3 * y,
      ])
    }
  }
  return points
}

function checkClearance(plan: DiagramPlan) {
  for (const { path, from, to } of plan.edges) {
    const samples = sampleCurve(path)
    expect(samples[0][0]).toBe(from.x + nodeWidth + 2)
    expect(samples.at(-1)![0]).toBe(to.x - 3)
    expect(samples[1][0]).toBeGreaterThan(samples[0][0])
    expect(samples.at(-2)![0]).toBeLessThan(samples.at(-1)![0])
    for (const [x, y] of samples) {
      if (x <= 0 || x >= plan.width || y <= 0 || y >= plan.height) throw new Error('Curve left the viewport')
      const hit = plan.nodes.find((n) => x >= n.x && x <= n.x + nodeWidth && y >= n.y && y <= n.y + nodeHeight)
      if (hit) throw new Error('Curve intersects ' + hit.id + ' at ' + x + ', ' + y)
    }
  }
}

// All forward spans in a column use the same x coordinates. A change in
// vertical order at shared samples counts exactly one passing point.
function countCrossings(plan: DiagramPlan) {
  let count = 0
  const curves = plan.edges.map((edge) => new Map(sampleCurve(edge.path)))
  for (let i = 0; i < curves.length; i++) {
    for (const other of curves.slice(i + 1)) {
      let side = 0
      for (const [x, y] of curves[i]) {
        const target = other.get(x)
        if (target == null || y === target) continue
        const order = Math.sign(y - target)
        if (side && side !== order) count++
        side = order
      }
    }
  }
  return count
}

it('separates the prior NAV shortcut from the universe, valuation and limits pipeline', () => {
  const carry = makeTask('carry_nav')
  const custody = makeTask('custody_positions')
  const shadow = makeTask('shadow_positions')
  const universe = makeTask('universe', custody, shadow, carry)
  const prices = makeTask('load_prices')
  const nav = makeTask('calculate_nav', universe, prices)
  const limits = makeTask('check_limits', nav, carry)
  const plan = layoutTasks([carry, prices, custody, nav, universe, shadow, limits])
  checkClearance(plan)
  expect(countCrossings(plan)).toBe(0)
  for (const node of plan.nodes) {
    const left = node.inputs.map((e) => sampleCurve(e.path).at(-1)![1])
    const right = node.outputs.map((e) => sampleCurve(e.path)[0][1])
    for (const ports of [left, right]) {
      if (!ports.length) continue
      ports.sort((a, b) => a - b)
      expect((ports[0] + ports.at(-1)!) / 2).toBeCloseTo(node.y + nodeHeight / 2)
      for (let i = 1; i < ports.length; i++) {
        expect(ports[i] - ports[i - 1]).toBeGreaterThan(6)
        expect(ports[i] - ports[i - 1]).toBeCloseTo(ports[1] - ports[0])
      }
    }
  }
})

it('keeps the price-validation shortcut and the end-of-day archive on opposite sides of the NAV chain', () => {
  const securities = makeTask('security_master')
  const primary = makeTask('primary_quotes', securities)
  const backup = makeTask('backup_quotes', securities)
  const choose = makeTask('choose_quotes', backup, primary)
  const validate = makeTask('validate_prices', choose)
  const prices = makeTask('publish_prices', validate)
  const positions = makeTask('mark_positions', prices)
  const nav = makeTask('calculate_nav', positions)
  const limits = makeTask('check_limits', nav)
  const publish = makeTask('publish_nav', limits, validate)
  const archive = makeTask('archive_prices', publish, prices)
  const plan = layoutTasks([
    nav,
    makeTask('carry_nav', publish),
    limits,
    positions,
    publish,
    archive,
    backup,
    makeTask('carry_close', prices),
    choose,
    primary,
    prices,
    securities,
    validate,
    makeTask('seeder.nav', publish),
    makeTask('seeder.quotes', archive),
  ])
  checkClearance(plan)
  expect(countCrossings(plan)).toBe(0)
})

it('makes only one unavoidable crossing when two checks each require both books', () => {
  const cash = makeTask('cash')
  const stock = makeTask('stock')
  const check = makeTask('reconcile', stock, cash)
  const report = makeTask('report', cash, stock)
  const plan = layoutTasks([stock, check, report, cash])
  expect(countCrossings(plan)).toBe(1)
  checkClearance(plan)
  const wide = layoutTasks([stock, check, report, cash, makeTask('fx'), makeTask('rates'), makeTask('bonds')])
  expect(countCrossings(wide)).toBe(1)
  checkClearance(wide)
})

it('routes a prior-revision edge above the cards while preserving its original direction', () => {
  const book = makeTask('ledger')
  const audit = makeTask('audit', book)
  const current = { ...book, parents: [audit.key], evidence_parents: [audit.key] }
  const plan = layoutTasks([current, audit])
  checkClearance(plan)
  expect(plan.edges.filter((e) => e.back).map((e) => e.from.cell)).toEqual([audit])
})
