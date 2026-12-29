import assert from 'node:assert/strict'
import { createHash } from 'node:crypto'
import { writeFile } from 'node:fs/promises'
import { installHistoryProbe } from './browser_history_probe.mjs'

const group = 'fund_nav("UK")'
const task = group + '.custody_positions'
const day = '2026-12-14'
const target = task + ' ' + day + ' Success'
const sourceTag = (source) => createHash('sha256').update(source).digest('hex').slice(0, 12)

async function snapshot(name, locator) {
  // Only test fixture labels and status controls. Never capture the shell, logs,
  // account, arguments, session identifiers, raw requests or database location.
  if (process.env.SEEDRAIL_GRID_SCREENSHOTS === '1') {
    await locator.screenshot({ path: name + '.png', animations: 'disabled' })
  }
}

async function response(page, path, params) {
  const reply = await page.waitForResponse((r) => {
    const url = new URL(r.url())
    return (
      url.pathname === '/v1/' + path &&
      Object.entries(params).every(([key, value]) => url.searchParams.get(key) === value)
    )
  })
  assert.equal(reply.status(), 200)
  return reply.json()
}

function verifyKey(record) {
  assert.equal(record.key.task_instance_id, task)
  assert.equal(record.key.as_of_date, day)
  assert.equal(record.version, 0)
}

function describeRun(record) {
  verifyKey(record)
  assert.equal(record.definition.deadline, null)
  assert.equal(record.definition.registered_deadline, null)
  return {
    id: record.execution_id,
    attempt: record.execution_number,
    version: record.version,
    state: record.state,
    exitCode: record.exit_code,
    dispatchedAt: record.dispatched_at,
    deadline: record.definition.deadline,
  }
}

async function review(page, mode, open, execution, current, source) {
  const path = 'executions/' + execution.id + '/dispatch'
  const [data] = await Promise.all([response(page, path, { mode }), open.click()])
  verifyKey(data)
  assert.equal(sourceTag(data.source), source)
  assert.equal(data.latest_id, current.id)
  assert.equal(data.execution_id, execution.id)
  assert.equal(data.execution_number, execution.attempt)
  assert.equal(data.total, 0)
  const dag = page.getByRole('dialog', { name: '任务 DAG' })
  const historical = mode === 'dispatch'
  const name = historical ? '首次派发时' : '当前判定'
  await dag.getByRole('button', { name, pressed: true }).waitFor()
  const summary = dag.locator('.decisionSummary')
  await summary.getByText('v0 #' + execution.attempt + ' · ID ' + execution.id, { exact: true }).waitFor()
  if (historical) {
    assert.ok(data.dispatched && Number.isInteger(data.frame))
    assert.equal(data.dispatched_at, execution.dispatchedAt)
    await summary.getByText(new RegExp('首次派发 .*帧 ' + data.frame + '$')).waitFor()
    await dag.getByText('本次派发无依赖').waitFor()
  } else {
    assert.equal(data.frame, null)
    await summary.getByText(/核对时刻/).waitFor()
    await dag.getByText('当前无依赖').waitFor()
  }
  await snapshot(mode, dag.locator('.decisionPanel'))
  return {
    path,
    mode,
    revision: data.revision,
    observedAt: data.observed_at,
    frame: data.frame,
    dispatchedAt: data.dispatched_at,
    conditions: data.total,
  }
}

export async function verifyHistoryBaseline(page, button) {
  const range = { start: '2026-12-07', end: '2026-12-16' }
  const route = new URLSearchParams({ page: 'tasks', grid: 'group', target: group, ...range })
  await page.evaluate(installHistoryProbe, target)
  const parts = ['current', 'history', 'plan']
  const [grid, previous, plan] = await Promise.all([
    ...parts.map((part) => response(page, 'grid', { group, ...range, part })),
    page.evaluate((hash) => (location.hash = hash), route.toString()),
  ])
  const source = sourceTag(grid.source)
  assert.ok(grid.access_stamp && Number.isInteger(grid.revision))
  for (const part of [previous, plan]) {
    assert.equal(sourceTag(part.source), source)
    assert.equal(part.revision, grid.revision)
    assert.equal(part.access_stamp, grid.access_stamp)
  }
  const cell = button(target)
  await cell.waitFor()
  await page.locator('.matrixCell').nth(79).waitFor()
  await page.getByRole('status').filter({ hasText: '正在读取' }).waitFor({ state: 'hidden' })
  const params = new URLSearchParams(new URL(page.url()).hash.slice(1))
  for (const key of ['id', 'date', 'run', 'focus', 'dayKey']) assert.ok(!params.get(key))
  assert.equal(await page.locator('.matrixCell[aria-pressed=true]').count(), 0)
  await snapshot('grid', page.locator('.matrixPane'))
  await cell.hover()
  await page
    .getByRole('tooltip')
    .getByText(/本版 2 次/)
    .waitFor()
  await page.mouse.move(1, 1)

  const key = { task_instance_id: task, as_of_date: day }
  const runs = page.locator('.detail .runs button')
  const selected = page.locator('.detail .runs button[aria-pressed=true]')
  await page.evaluate(() => window.historyProbe.arm())
  const [detail, history] = await Promise.all([
    response(page, 'instances/detail', key),
    response(page, 'executions', key),
    (async () => {
      await cell.click()
      await button('查看实例详情').click()
      await selected.filter({ hasText: /#2 · v0\s+Success/ }).waitFor()
      await runs.filter({ hasText: /#1 · v0\s+Failure/ }).click()
    })(),
  ])
  await page.getByText(/退出码 2/).waitFor()
  const timing = await (await page.waitForFunction(() => window.historyProbe.read())).jsonValue()
  assert.deepEqual(timing.actions, ['cell', 'details', 'failure'])
  assert.ok(timing.requests.endpoints['instances/detail'] && timing.requests.endpoints.executions)
  assert.equal(await runs.count(), 2)
  assert.match(await runs.first().innerText(), /#2 · v0.*Success/)
  assert.match(await runs.last().innerText(), /#1 · v0.*Failure/)
  assert.equal(await selected.filter({ hasText: 'Failure' }).count(), 1)
  verifyKey(detail)
  assert.equal(detail.state, 'Success')
  assert.equal(history.items.length, 2)
  const [viewed, current] = history.items.map(describeRun)
  assert.deepEqual([viewed.attempt, viewed.state, viewed.exitCode], [1, 'Failure', 2])
  assert.deepEqual([current.attempt, current.state, current.exitCode], [2, 'Success', 0])
  assert.equal(detail.latest_id, current.id)
  assert.equal(detail.deadline, null)
  assert.equal(await selected.getAttribute('title'), '全局执行 ID：' + viewed.id)
  assert.equal(await page.locator('.detail .executionSummary').getAttribute('title'), '全局执行 ID：' + current.id)
  const pinned = new URLSearchParams(new URL(page.url()).hash.slice(1))
  assert.equal(pinned.get('run'), String(viewed.id))
  assert.equal(sourceTag(detail.source), source)
  assert.equal(sourceTag(pinned.get('source')), source)
  assert.equal(sourceTag(history.source), source)
  await snapshot('runs', page.locator('.detail .runs'))

  // Keep the two follow-up checks outside the measured lookup. The current
  // decision belongs to the successful retry, even from a failed run's dialog.
  const dispatch = await review(page, 'dispatch', button('复盘本次派发'), viewed, current, source)
  const decision = await review(page, 'current', button('当前判定'), current, current, source)
  await button('关闭任务 DAG').click()
  assert.equal(await selected.getAttribute('title'), '全局执行 ID：' + viewed.id)
  const report = {
    browser: page.context().browser().version(),
    viewport: page.viewportSize(),
    group,
    task,
    day,
    range,
    source,
    grid: { parts, observedAt: grid.observed_at, revision: grid.revision },
    observedAt: history.observed_at,
    revision: history.revision,
    deadline: detail.deadline,
    timing,
    current,
    viewed,
    dispatch,
    decision,
  }
  await writeFile('grid-history.json', JSON.stringify(report))
}
