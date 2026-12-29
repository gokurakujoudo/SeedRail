import assert from 'node:assert/strict'
import { createHash } from 'node:crypto'
import { chromium } from 'playwright-core'
import { collect, observe } from './browser_form_evidence.mjs'
import { inspectWait } from './browser_single.mjs'

const day = '2026-12-11'
const quote = 'primary_quotes.UK'
const missed = 'missed_prices.UK'
const key = (task_instance_id) => ({ task_instance_id, as_of_date: day })
const tag = (value) => createHash('sha256').update(value).digest('hex').slice(0, 12)
const button = (page, name) => page.getByRole('button', { name, exact: true })
const target = (page, id) => page.locator('.executionTarget [data-execution="' + id + '"]')
const focused = (node) => node.evaluate((n) => document.activeElement === n)
const errors = []
const writes = []

async function read(page, path, params = {}) {
  const response = await page.waitForResponse((r) => {
    const url = new URL(r.url())
    return (
      r.request().method() === 'GET' &&
      url.pathname === '/v1/' + path &&
      Object.entries(params).every(([k, v]) => url.searchParams.get(k) === v)
    )
  })
  assert.equal(response.status(), 200)
  return response.json()
}

async function signIn(browser, name) {
  const page = await browser.newPage({ viewport: { width: 1440, height: 940 }, timezoneId: 'UTC' })
  page.setDefaultTimeout(20000)
  page.on('pageerror', (e) => errors.push(e.message))
  page.on('request', (r) => {
    const path = new URL(r.url()).pathname
    if (r.method() === 'POST' && /^\/v1\/(operations|cascades\/run)/.test(path)) writes.push(path)
  })
  await page.clock.install()
  await page.goto(process.argv[2])
  await page.getByLabel('用户名', { exact: true }).fill(name)
  await page.getByLabel('密码', { exact: true }).fill('QuoteCheck2026')
  const [list] = await Promise.all([read(page, 'instances'), button(page, '登录').click()])
  assert.ok(list.source)
  return { page, source: list.source }
}

async function go(page, source, id, run) {
  const route = new URLSearchParams({ page: 'tasks', id, date: day, source, run, start: day, end: day })
  await page.evaluate((hash) => (location.hash = hash), route.toString())
}

async function enter(page, node) {
  await node.and(page.locator(':enabled')).focus()
  await page.keyboard.press('Enter')
}

async function inspectRetry(page, source, trigger) {
  const [detail, runs] = await Promise.all([
    read(page, 'instances/detail', key(quote)),
    read(page, 'executions', key(quote)),
    trigger(),
  ])
  assert.ok(detail.source === source && runs.source === source)
  assert.equal(detail.latest_id, 42)
  assert.equal(detail.active_id, 42)
  assert.equal(detail.version, 3)
  assert.equal(detail.state, 'WaitTime')
  assert.equal(detail.normal_retries, 2)
  assert.equal(detail.remaining_retries, 1)
  assert.equal(Date.parse(detail.retry_at), Date.parse(day + 'T09:05:00Z'))
  assert.deepEqual(
    runs.items.slice(-2).map((r) => [r.execution_id, r.version, r.execution_number, r.state]),
    [
      [41, 3, 1, 'Failure'],
      [42, 3, 2, 'WaitTime'],
    ],
  )
  assert.equal(runs.items.at(-2).exit_code, 2)
}

async function verifyHistory(page, source, browser) {
  assert.equal(await button(page, '新建临时任务').count(), 0)
  await go(page, source, quote, 41)
  const logs = page.locator('.logs pre')
  await logs.filter({ hasText: '伦敦行情 · 标准输出' }).waitFor()
  assert.match(await target(page, 41).innerText(), /正在查看当前执行.*v3 #1 · ID 41 · Running/)
  const stderr = button(page, 'stderr')
  // The scenario reports 41's exit after serving the first stderr read.
  const [chunk] = await Promise.all([
    read(page, 'executions/41/logs', { source, stream: 'stderr', offset: '0' }),
    enter(page, stderr),
  ])
  assert.equal(chunk.execution_id, 41)
  assert.ok(chunk.source === source && chunk.stream === 'stderr')
  await logs.filter({ hasText: '伦敦行情 · 缺少收盘价' }).waitFor()
  await inspectRetry(page, source, () => page.clock.runFor(4100))
  const jump = button(page, '转到当前')
  await jump.waitFor()
  assert.ok(await focused(stderr))
  assert.equal(await stderr.getAttribute('aria-pressed'), 'true')
  assert.equal(await logs.textContent(), '伦敦行情 · 缺少收盘价\n'.repeat(100))
  assert.match(await target(page, 41).innerText(), /正在查看.*v3 #1 · ID 41 · Failure/)
  assert.match(await target(page, 42).innerText(), /当前目标.*v3 #2 · ID 42 · WaitTime/)
  assert.match(await target(page, 42).innerText(), /重试.*09:05/)
  assert.equal(await page.locator('.executionControls button').count(), 0)
  for (const action of ['取消执行', '直接放行', '强制一次', '核对本项等待', '级联重跑']) {
    assert.equal(await button(page, action).count(), 0)
  }
  const fields = { browser: browser.version(), source: tag(source), viewing: 41, current: 42, stream: 'stderr' }
  await collect(page, 'target', '.executionTarget', [], fields)
  await page.setViewportSize({ width: 390, height: 844 })
  await logs.scrollIntoViewIfNeeded()
  const offset = await logs.evaluate((n) => {
    n.scrollTop = n.scrollHeight
    return n.scrollTop
  })
  assert.ok(offset > 0)
  await inspectRetry(page, source, () => page.clock.runFor(4100))
  assert.ok(await focused(stderr))
  assert.equal(await logs.evaluate((n) => n.scrollTop), offset)
  for (const node of [target(page, 41), target(page, 42), jump]) {
    const box = await node.boundingBox()
    assert.ok(box && box.x >= 0 && box.x + box.width <= 390 && box.y >= 0 && box.y + box.height <= 844)
  }
  await collect(page, 'target-narrow', '.executionTarget', [], { ...fields, offset, focus: 'stderr' })
  await inspectRetry(page, source, () => enter(page, jump))
  await button(page, '直接放行').waitFor()
  assert.ok(await focused(target(page, 42)))
  assert.equal(await logs.count(), 0)
  await button(page, '核对本项等待').waitFor()
  await button(page, '级联重跑').waitFor()
  await enter(page, button(page, '回看 ID 41'))
  await logs.filter({ hasText: '伦敦行情 · 标准输出' }).waitFor()
  assert.doesNotMatch(await logs.innerText(), /缺少收盘价/)
  assert.ok(await focused(target(page, 41)))
  const returned = new URLSearchParams(new URL(page.url()).hash.slice(1))
  assert.equal(returned.get('run'), '41')
  assert.equal(returned.get('start'), day)
  assert.equal(returned.get('end'), day)
  // Versions 2 and 3 both have an attempt #1. Only ID 41 owns these logs.
  await go(page, source, quote, 40)
  await target(page, 40).filter({ hasText: 'v2 #1 · ID 40' }).waitFor()
  assert.equal(await logs.count(), 0)
  assert.equal(await page.locator('.executionControls button').count(), 0)
  await inspectRetry(page, source, () => enter(page, jump))
  await button(page, '直接放行').waitFor()
  assert.deepEqual(writes, [])
}

async function confirm(page, source, expected, result, title, name) {
  const [call] = await Promise.all([observe(page, 'operations'), button(page, '确认' + title).click()])
  const { expected_source, request_id, ...body } = call.input
  assert.ok(expected_source === source && request_id)
  assert.deepEqual(body, { ...expected, reason: '', expected_correction: 0 })
  const { execution_id, status, remaining_retries, priority, version, state } = call.result
  assert.ok(call.result.request_id === request_id && call.result.source === source)
  assert.equal(call.result.previous_state, expected.expected_state)
  assert.equal(status, 'accepted')
  assert.deepEqual([version, execution_id, remaining_retries], result)
  assert.equal(priority, expected.priority ?? 3000)
  assert.equal(state, 'Ready')
  await button(page, '查看本次执行').waitFor()
  const receipt = '.controlReceipt .receiptFacts'
  const summary = await page.locator(receipt).innerText()
  assert.ok(summary.includes('ID ' + execution_id) && summary.includes('剩余自动重试 ' + remaining_retries + ' 次'))
  assert.ok(summary.includes(title) && summary.includes('优先级 ' + priority) && !summary.includes('Ready优先级'))
  await collect(page, name, receipt, [call], {
    ...body,
    source: tag(source),
    request: tag(request_id),
    received: { priority, version, state, execution_id, status, remaining_retries },
  })
}

async function verifyRelease(page, source) {
  await button(page, '直接放行').click()
  const dialog = page.locator('.controlDialog')
  assert.match(await dialog.innerText(), /最多再自动重试 1 次/)
  assert.match(await dialog.innerText(), /保留执行 ID 42/)
  const release = {
    key: key(quote),
    action: 'mark_as_ready',
    expected_execution_id: 42,
    expected_version: 3,
    expected_state: 'WaitTime',
  }
  await confirm(page, source, release, [3, 42, 1], '直接放行', 'release-direct')
}

async function verifyForce(page, source) {
  await go(page, source, missed, 43)
  const opener = button(page, '强制一次')
  await enter(page, opener)
  const dialog = page.locator('.controlDialog')
  const submit = button(page, '确认强制一次')
  const risk = page.getByLabel('已核对重复写入风险')
  const priority = dialog.locator('[name=priority]')
  assert.ok(await submit.isDisabled())
  assert.equal(await priority.getAttribute('min'), '0')
  assert.equal(await priority.getAttribute('max'), '9999')
  assert.match(await dialog.innerText(), /原执行已过最晚启动时间/)
  await risk.check()
  await priority.fill('9000')
  assert.ok(!(await risk.isChecked()) && (await submit.isDisabled()))
  assert.match(await dialog.innerText(), /预计新建 v1 #1/)
  assert.match(await dialog.innerText(), /本次自动重试 0 次/)
  await risk.check()
  await dialog.locator('[name=reason]').fill('复核行情')
  assert.ok(!(await risk.isChecked()) && (await submit.isDisabled()))
  await risk.check()
  await page.keyboard.press('Escape')
  await dialog.waitFor({ state: 'detached' })
  assert.ok(await focused(opener))
  await enter(page, opener)
  assert.ok(!(await risk.isChecked()) && (await submit.isDisabled()))
  await priority.fill('9000')
  await risk.focus()
  await page.keyboard.press('Space')
  assert.ok(await submit.isEnabled())
  assert.deepEqual(writes, ['/v1/operations'])
  await collect(page, 'force', '.controlDialog', [], { id: 43, acknowledged: await risk.isChecked(), priority: 9000 })
  const force = {
    key: key(missed),
    action: 'force_rerun',
    expected_execution_id: 43,
    expected_version: 0,
    expected_state: 'Overdue',
    priority: 9000,
  }
  await confirm(page, source, force, [1, 44, 0], '强制一次', 'forced')
  await target(page, 44).filter({ hasText: '当前目标' }).waitFor()
  assert.match(await target(page, 43).innerText(), /v0 #1 · ID 43 · Overdue/)
  await enter(page, button(page, '查看本次执行'))
  await target(page, 44).filter({ hasText: '正在查看当前执行' }).waitFor()
  assert.match(await target(page, 44).innerText(), /v1 #1 · ID 44 · Ready/)
  assert.ok(await focused(target(page, 44)))
}

async function verifyTemporary(browser) {
  const { page } = await signIn(browser, 'repair')
  await button(page, '新建临时任务').click()
  await page.getByLabel('业务日期').fill(day)
  await page.getByLabel('初始状态').selectOption('Paused')
  await page.getByLabel('可执行文件').fill('check-repairs.exe')
  for (const name of ['预览命令', '确认提交', '查看任务实例', '直接放行']) await button(page, name).click()
  const priority = page.locator('.controlDialog [name=priority]')
  const submit = button(page, '确认直接放行')
  assert.equal(await priority.getAttribute('min'), '1000')
  assert.equal(await priority.getAttribute('max'), '8000')
  await priority.fill('9000')
  assert.ok(await submit.isDisabled())
  await priority.fill('8000')
  assert.ok(await submit.isEnabled())
  await button(page, '返回').click()
  await button(page, '直接放行').waitFor()
  assert.equal(await button(page, '核对本项等待').count(), 0)
  assert.equal(await button(page, '级联重跑').count(), 0)
}

const browser = await chromium.launch({
  channel: process.env.SEEDRAIL_BROWSER || 'msedge',
  headless: true,
  args: ['--disable-background-networking'],
})
try {
  const { page, source } = await signIn(browser, 'operator')
  await verifyHistory(page, source, browser)
  await inspectWait(page, source, key(quote), 42)
  assert.deepEqual(writes, [])
  await verifyRelease(page, source)
  await verifyForce(page, source)
  await go(page, source, 'fund_0', 1)
  await target(page, 1).waitFor()
  await inspectWait(page, source, key('fund_0'), 1, true)
  await page.close()
  await verifyTemporary(browser)
  assert.deepEqual(writes, ['/v1/operations', '/v1/operations', '/v1/cascades/run'])
  assert.deepEqual(errors, [])
} finally {
  await browser.close()
}
