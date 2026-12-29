import assert from 'node:assert/strict'
import { chromium } from 'playwright-core'
import { collect, observe } from './browser_form_evidence.mjs'

const friday = '2026-12-11'
const monday = '2026-12-14'
const last = '2027-01-14'
const task = 'fund_nav("UK").calculate_nav'
const path = 'seeders/history'
const desktop = { width: 1440, height: 940 }
const narrow = { width: 390, height: 844 }
const button = (page, name) => page.getByRole('button', { name, exact: true })
const check = (page) => page.getByRole('checkbox', { name: '换版 ' + friday + ' ' + task })
const confirm = (page) => button(page, '确认整批登记')
const day = (page, date) => button(page, date + ' 全部 1 项')
const rows = (page) => page.locator('.historyTable tbody tr[data-key]')

async function reachable(control) {
  await control.waitFor()
  const visible = await control.evaluate((node) => {
    const { left, top, width, height } = node.getBoundingClientRect()
    const center = document.elementFromPoint(left + width / 2, top + height / 2)
    return node.contains(center) && document.documentElement.scrollWidth <= innerWidth
      ? null
      : {
          left,
          top,
          width,
          height,
          innerWidth,
          pageWidth: document.documentElement.scrollWidth,
          obstruction: center?.className,
        }
  })
  assert.equal(visible, null, String(control) + ' must be reachable without horizontal page scrolling')
}

async function focused(control) {
  await reachable(control)
  assert.ok(await control.evaluate((node) => node === document.activeElement), 'Expected focus on ' + control)
}

async function enter(page, control) {
  await control.focus()
  await focused(control)
  await page.keyboard.press('Enter')
}

async function preview(page, end, count) {
  await page.getByLabel('截至业务日').fill(end)
  const [call] = await Promise.all([observe(page, path), button(page, '预览补登记').click()])
  const { input, result } = call
  assert.ok(input.origin && input.series && input.request_id && input.version && !input.confirmation)
  assert.ok(result.confirmation && result.source)
  assert.ok(!('parameters' in input || 'expressions' in input || 'selected' in input))
  assert.equal(input.template, 'fund_nav')
  assert.equal(input.include, false)
  assert.deepEqual(input.task_names, ['calculate_nav'])
  assert.deepEqual([input.day, input.end], [friday, end])
  assert.equal(result.context.origin_day, friday)
  assert.equal(result.days.length, count)
  assert.equal(result.items.length, count)
  assert.equal(result.items[0].decision, 'choose')
  assert.equal(result.items[0].execution, 1)
  assert.equal(result.items.at(-1).day, end)
  for (const [i, item] of result.items.entries()) {
    assert.equal(item.task, task)
    assert.equal(item.day, result.days[i].day)
    assert.match(result.days[i].parameter_text, /"ledger": 9007199254740993/)
    if (i) assert.equal(item.decision, 'add')
  }
  await focused(page.locator('.historyCheck > header h2'))
  await page.getByText(count + ' 个业务日', { exact: true }).waitFor()
  await page.getByText('参数取自 ' + friday + ' · 主线 v1', { exact: true }).waitFor()
  assert.equal(await rows(page).count(), count)
  return call
}

async function compareAndReturn(page) {
  const trigger = button(page, '查看拟登记 v0')
  await enter(page, trigger)
  await focused(button(page, '关闭比较'))
  await page.keyboard.press('Escape')
  await focused(trigger)
  assert.equal(await trigger.getAttribute('aria-expanded'), 'false')
}

async function reviewMonth(page, call, compact) {
  await page.setViewportSize(compact ? narrow : desktop)
  const first = day(page, friday)
  const tail = day(page, last)
  await first.focus()
  await page.keyboard.press('End')
  await focused(tail)
  await page.keyboard.press('Enter')
  assert.equal(await tail.getAttribute('aria-pressed'), 'true')
  if (compact) {
    await page.keyboard.press('Tab')
    await focused(button(page, last + ' 按分类筛选'))
    await page.keyboard.press('Enter')
  } else {
    await reachable(page.locator('.historyDayHead'))
  }
  await page.keyboard.press('Tab')
  await focused(button(page, last + ' 新增 1 项'))
  await page.keyboard.press('Enter')
  await page.getByText('当前显示 1 / 25', { exact: true }).waitFor()
  assert.equal(await rows(page).count(), 1)
  await rows(page).getByText(last, { exact: true }).waitFor()
  await enter(page, button(page, last + ' 实参与范围'))
  assert.equal(await page.locator('.dayInputs code').textContent(), call.result.days.at(-1).parameter_text)
  await enter(page, button(page, last + ' 实参与范围'))
  await compareAndReturn(page)
  await collect(page, compact ? 'month-narrow' : 'month', '.historyCheck', [call], {
    days: call.result.days.length,
    filteredDay: last,
    visible: await rows(page).count(),
    keyboard: ['End', 'Enter', 'Tab', 'Escape'],
    restoredFocus: '查看拟登记 v0',
  })
  await tail.focus()
  await page.keyboard.press('Home')
  await focused(first)
  const review = button(page, '核对影响 · 25 项')
  await enter(page, review)
  await page.locator('.historyDecision li').filter({ hasText: '结束旧执行，无在途派发' }).waitFor()
  assert.equal(await page.locator('.historyDecision li').count(), 25)
  assert.equal(await page.locator('.historyDecision input').count(), 0)
  assert.ok(await confirm(page).isEnabled())
  await reachable(confirm(page))
  await enter(page, button(page, '返回选择'))
  await focused(review)
  await enter(page, button(page, '显示全部'))
  await focused(page.locator('.historyCheck > header h2'))
  assert.equal(await check(page).isChecked(), true)
}

async function resolveOverlap(page) {
  const chooseMonday = () => enter(page, day(page, monday))
  await chooseMonday()
  await page.getByText(/筛选外仍有 1 项待决定/).waitFor()
  assert.equal(await check(page).count(), 0)
  assert.ok(await button(page, '核对影响 · 1 项').isDisabled())
  await enter(page, button(page, '定位待决定 1 项'))
  await focused(check(page))
  await page.keyboard.press('Space')
  await focused(button(page, '显示全部'))
  await page.keyboard.press('Enter')
  await button(page, friday + ' 待停 1 项').waitFor()
  await check(page).uncheck()
  await button(page, friday + ' 保留 1 项').waitFor()
  assert.equal(await button(page, friday + ' 待停 1 项').count(), 0)
  assert.ok(await button(page, '核对影响 · 1 项').isEnabled())
  await check(page).check()
  await button(page, friday + ' 手选换版 1 项').waitFor()
  await chooseMonday()
  await compareAndReturn(page)
}

async function verifyStop(page, call, compact) {
  await page.setViewportSize(compact ? narrow : desktop)
  assert.equal(await rows(page).count(), 1)
  await rows(page).getByText(monday, { exact: true }).waitFor()
  const review = button(page, '核对影响 · 2 项')
  await enter(page, review)
  const impact = page.locator('.historyDecision')
  assert.ok(await impact.locator('.decisionScroll').evaluate((node) => node === document.activeElement))
  assert.equal(await impact.locator('li').count(), 2)
  const risk = impact.locator('li.historyRisk')
  await risk.filter({ hasText: '等待 Worker 确认停止' }).waitFor()
  assert.ok((await risk.innerText()).includes(friday + ' ' + task + ' @ market · 执行 ID 1'))
  await impact.locator('li').filter({ hasText: monday }).waitFor()
  const acknowledge = impact.getByRole('checkbox', { name: '已核对 1 条待停执行，整批将等待' })
  assert.ok(!(await acknowledge.isChecked()))
  assert.ok(await confirm(page).isDisabled())
  await reachable(confirm(page))
  await page.keyboard.press('Tab')
  await focused(acknowledge)
  await collect(page, compact ? 'stop-narrow' : 'stop', '.historyCheck', [call], {
    filteredDay: monday,
    stoppingDay: friday,
    execution: call.result.items[0].execution,
    changing: await impact.locator('li').count(),
    disabled: await confirm(page).isDisabled(),
  })
  await page.keyboard.press('Space')
  assert.ok(await confirm(page).isEnabled())
  await page.keyboard.press('Tab')
  await focused(button(page, '返回选择'))
  if (!compact) {
    await page.keyboard.press('Enter')
    await focused(review)
  }
}

async function exercise(page) {
  await page.goto(process.argv[2])
  await page.getByLabel('用户名', { exact: true }).fill('operator')
  await page.getByLabel('密码', { exact: true }).fill('NavCheck2026')
  await button(page, '登录').click()
  await page.getByRole('link', { name: 'Seeder' }).click()
  await button(page, '指定日期重跑').click()
  const range = page.getByLabel('登记范围')
  const continuation = page.getByLabel('选择任务 seeder')
  await page.locator('.seedLocked').getByText('9007199254740993', { exact: true }).waitFor()
  assert.ok(await continuation.isChecked())
  await range.selectOption('range')
  assert.equal(await continuation.count(), 0)
  await range.selectOption('day')
  assert.ok(await continuation.isChecked())
  await range.selectOption('range')
  const month = await preview(page, last, 25)
  assert.equal(month.result.items[0].state, 'Paused')
  assert.equal(month.result.items[0].requires_worker_stop, false)
  assert.equal(month.result.items[0].latest_ever_dispatched, false)
  await check(page).check()
  await reviewMonth(page, month, false)
  await reviewMonth(page, month, true)
  await page.setViewportSize(desktop)
  await enter(page, button(page, '调整范围'))
  const call = await preview(page, monday, 2)
  const [old, added] = call.result.items
  assert.deepEqual([old.day, added.day], [friday, monday])
  assert.ok(Date.parse(call.result.observed_at) > Date.parse(month.result.observed_at))
  assert.equal(old.state, 'Running')
  assert.equal(old.requires_worker_stop, true)
  assert.equal(old.latest_ever_dispatched, true)
  assert.notEqual(call.input.request_id, month.input.request_id)
  await resolveOverlap(page)
  await verifyStop(page, call, false)
  await verifyStop(page, call, true)
  await page.keyboard.press('Tab')
  await focused(confirm(page))
  const [commit] = await Promise.all([observe(page, path), page.keyboard.press('Enter')])
  assert.deepEqual(commit.input, { ...call.input, selected: [old.key], confirmation: call.result.confirmation })
  assert.equal(commit.result.status, 'waiting')
  assert.ok(commit.result.batch)
  await page.setViewportSize(desktop)
  await page
    .locator('.batchReceipt')
    .getByText(/整批尚未切换/)
    .waitFor()
  await button(page, friday).click()
  await page
    .locator('.batchReceipt')
    .getByText(/确认时预计有 1 条执行/)
    .waitFor()
  const receipt = page.locator('.batchReceipt .historyLog')
  await receipt.getByText('换版重跑', { exact: true }).waitFor()
  await receipt.getByText(/执行 ID 1 · market · 曾派发/).waitFor()
  await collect(page, 'stop-receipt', '.batchReceipt .historyLog', [call, commit], {
    status: commit.result.status,
    days: call.result.days.map((item) => item.day),
    selected: commit.input.selected.length,
    includeSeeder: commit.input.include,
    matchedPreview: true,
  })
}

const browser = await chromium.launch({
  channel: process.env.SEEDRAIL_BROWSER || 'msedge',
  headless: true,
  args: ['--disable-background-networking'],
})
try {
  const page = await browser.newPage({ viewport: desktop, timezoneId: 'UTC' })
  page.setDefaultTimeout(20000)
  const errors = []
  const writes = []
  page.on('pageerror', (error) => errors.push(error.message))
  page.on('request', (request) => {
    if (request.method() === 'POST' && new URL(request.url()).pathname === '/v1/' + path)
      writes.push([!!request.postDataJSON().confirmation, !!request.headers()['x-seedrail-history-reference']])
  })
  await exercise(page)
  assert.deepEqual(writes, [
    [false, false],
    [false, false],
    [true, false],
  ])
  assert.deepEqual(errors, [])
} finally {
  await browser.close()
}
