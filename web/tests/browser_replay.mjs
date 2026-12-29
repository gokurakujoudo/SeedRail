import assert from 'node:assert/strict'
import { createHash } from 'node:crypto'
import { chromium } from 'playwright-core'
import { collect } from './browser_form_evidence.mjs'

const [url, id, date, first, second] = process.argv.slice(2)
const actions = ['强制一次', '废弃成功结果', '按条件重跑本项', '级联重跑']
const errors = []
const writes = []

async function read(page, path, params = {}) {
  const response = await page.waitForResponse((r) => {
    const url = new URL(r.url())
    return (
      r.request().method() === 'GET' &&
      url.pathname === '/v1/' + path &&
      Object.entries(params).every(([key, value]) => url.searchParams.get(key) === value)
    )
  })
  assert.equal(response.status(), 200)
  return response.json()
}

async function inspect(page) {
  const button = (name) => page.getByRole('button', { name, exact: true })
  const target = (run) => page.locator('.executionTarget [data-execution="' + run + '"]')
  const key = { task_instance_id: id, as_of_date: date }
  page.setDefaultTimeout(20000)
  page.on('pageerror', (error) => errors.push(error.message))
  page.on('request', (request) => {
    const path = new URL(request.url()).pathname
    if (request.method() !== 'GET' && path.startsWith('/v1/') && !path.startsWith('/v1/session')) writes.push(path)
  })
  await page.goto(url)
  await page.getByLabel('用户名', { exact: true }).fill('operator')
  await page.getByLabel('密码', { exact: true }).fill('LimitReview2026')
  const [{ source }] = await Promise.all([read(page, 'instances'), button('登录').click()])
  assert.ok(source)
  const route = new URLSearchParams({ page: 'tasks', id, date, source, run: first, start: date, end: date })
  const log = (run) => read(page, 'executions/' + run + '/logs', { source, stream: 'stdout', offset: '0' })
  const [original, history] = await Promise.all([
    log(first),
    read(page, 'executions', key),
    page.evaluate((hash) => (location.hash = hash), route.toString()),
  ])
  assert.ok(history.source === source)
  assert.deepEqual(
    history.items.map((r) => [r.key, r.execution_id, r.version, r.execution_number, r.state, r.exit_code]),
    [
      [key, Number(first), 0, 1, 'Success', 2],
      [key, Number(second), 0, 2, 'Success', 2],
    ],
  )
  const logs = page.locator('.logs pre')
  async function checkLog(reply, run) {
    assert.ok(reply.source === source && reply.complete && reply.stream === 'stdout')
    assert.equal(reply.execution_id, Number(run))
    const text = 'Execution ' + run + ' returned 2'
    await logs.filter({ hasText: text }).waitFor()
    assert.equal(await logs.textContent(), text)
  }
  await checkLog(original, first)
  const jump = button('转到当前')
  await jump.waitFor()
  assert.ok((await target(first).innerText()).includes('v0 #1 · ID ' + first + ' · Success'))
  assert.ok((await target(second).innerText()).includes('v0 #2 · ID ' + second + ' · Success'))
  assert.equal(await page.locator('.executionControls button, .cascadeLaunchers button').count(), 0)
  for (const action of actions) assert.equal(await button(action).count(), 0)
  const evidence = {
    source: createHash('sha256').update(source).digest('hex').slice(0, 12),
    date,
    version: 0,
    current: Number(second),
    exitCode: 2,
  }
  await collect(page, 'replay-original', '.card.detail', [], { ...evidence, viewing: Number(first), actions: [] })

  await jump.focus()
  const [detail, refreshed, current] = await Promise.all([
    read(page, 'instances/detail', key),
    read(page, 'executions', key),
    log(second),
    page.keyboard.press('Enter'),
  ])
  assert.ok(detail.source === source && refreshed.source === source)
  assert.deepEqual(detail.key, key)
  assert.equal(detail.latest_id, Number(second))
  assert.deepEqual(
    refreshed.items.map((r) => r.execution_id),
    [Number(first), Number(second)],
  )
  await checkLog(current, second)
  const heading = target(second)
  assert.match(await heading.innerText(), /正在查看当前执行/)
  assert.ok(await heading.evaluate((node) => node === document.activeElement))
  assert.equal(new URLSearchParams(new URL(page.url()).hash.slice(1)).get('run'), second)
  await button('回看 ID ' + first).waitFor()
  assert.equal(await jump.count(), 0)
  for (const action of actions) {
    await button(action).waitFor()
    assert.ok(await button(action).isEnabled())
  }
  await collect(page, 'replay-current', '.card.detail', [], { ...evidence, viewing: Number(second), actions })
}

const browser = await chromium.launch({
  channel: process.env.SEEDRAIL_BROWSER || 'msedge',
  headless: true,
  args: ['--disable-background-networking'],
})
try {
  const page = await browser.newPage({ viewport: { width: 1440, height: 1080 }, timezoneId: 'UTC' })
  await inspect(page)
  await page.close()
  assert.deepEqual(writes, [])
  assert.deepEqual(errors, [])
} finally {
  await browser.close()
}
