import assert from 'node:assert/strict'
import { isDeepStrictEqual } from 'node:util'
import { chromium } from 'playwright-core'
import { collect, observe } from './browser_form_evidence.mjs'

const friday = '2026-12-18'
const path = 'config/explain_release'
const check = 'fund_nav("UK").check_limits'
const market = 'market_close("UK").validate_prices'
const task = 'publish_nav'
const browser = await chromium.launch({ channel: process.env.SEEDRAIL_BROWSER || 'msedge', headless: true })
const page = await browser.newPage({ viewport: { width: 1440, height: 940 } })
page.setDefaultTimeout(24000)
const errors = []
const requests = []
const button = (name) => page.getByRole('button', { name, exact: true })
const table = page.getByRole('region', { name: '放行条件', exact: true })
const card = (name) => table.locator('.ruleTask').filter({ has: button(name) })
const lab = page.getByRole('region', { name: '假设上游结果 · ' + task })
const local = lab.getByRole('combobox', { name: /check_limits/ })
const external = lab.getByRole('combobox', { name: /validate_prices/ })
const code = lab.getByRole('textbox', { name: /退出码/ })
const trigger = card(task).getByRole('button', { name: '试算这条依赖' })

page.on('pageerror', (error) => errors.push(error.message))
page.on('request', (request) => {
  const endpoint = new URL(request.url()).pathname
  if (endpoint.startsWith('/v1/') && !endpoint.startsWith('/v1/session')) requests.push(endpoint.slice(4))
})

async function verifyPreview() {
  const resource = '**/assets/config_workspace-*.js'
  await page.route(resource, (route) => route.fulfill({ status: 404, body: '' }))
  await page.goto(process.argv[2])
  await page.getByLabel('用户名').fill('research')
  await page.getByLabel('密码', { exact: true }).fill('ResearchOnly2026')
  await button('登录').click()
  await button('重试加载配置').click()
  await button('重新加载页面').waitFor()
  await page.unroute(resource)
  await Promise.all([page.waitForEvent('load'), button('重新加载页面').click()])
  await button('打开 fund_nav.lclcfg').click()
  await page.getByLabel('当前版本').selectOption({ label: '核对条件' })
  await page.getByText('编辑模式', { exact: true }).waitFor()
  await button('检查并预览').click()
  await page.getByLabel('模拟业务日').fill(friday)
  assert.equal(await page.getByLabel(/Portfolio/).inputValue(), 'UK')
  const [preview] = await Promise.all([observe(page, 'config/preview'), button('运行模拟').click()])
  assert.equal(preview.result.preview.group, 'fund_nav("UK")')
  assert.equal(preview.result.preview.date, friday)
  const policy = preview.result.rule_effects.tasks.find((item) => item.task_id === 'check_limits')
  assert.equal(policy.allowed, null)
  assert.equal(policy.examples['2'], 'Success')
  const header = button('check_limits')
  await header.waitFor()
  if ((await header.getAttribute('aria-expanded')) === 'false') await header.press('Enter')
  await card('check_limits').getByText('本次模拟', { exact: true }).waitFor()
  await card('check_limits').getByText('返回 2 · 自然成功', { exact: true }).waitFor()
  assert.equal(await table.getByText('试算这条依赖').count(), 0)
  await page.getByLabel('模拟业务日').fill('2026-12-21')
  await page.getByText(/输入已更改/).waitFor()
  assert.equal(await table.count(), 0)
  await button('版本与比较').click()
  await button('返回源码').click()
  assert.equal(await table.count(), 0)
  return preview
}

async function submitReview(preview) {
  await button('发起 PR').click()
  await page.getByLabel('标题', { exact: true }).fill('周五净值发布条件')
  await page.getByLabel('变更原因').fill('核对返回码 2 和跳过检查时的处理')
  await page.getByLabel('运行日期').fill(friday)
  await page.getByLabel('情景标题').fill('UK 周五收盘')
  const [submitted, detail] = await Promise.all([
    observe(page, 'config/submit_review'),
    observe(page, 'config/review'),
    button('提交评审').click(),
  ])
  assert.equal(submitted.input.version, preview.input.version)
  assert.equal(submitted.input.stamp, preview.input.stamp)
  const review = detail.result
  assert.equal(review.pr, submitted.result.pr)
  assert.equal(review.checks, 'passed')
  assert.deepEqual(review.approvals, [])
  assert.ok(review.blockers.includes('needs_votes'))
  const { attempt, results } = review.rounds[0].checks[0]
  assert.equal(results[0].sample.day, friday)
  assert.equal(results[0].before.preview.group, 'fund_nav("UK")')
  assert.ok(isDeepStrictEqual(results[0].after.preview, preview.result.preview), 'Formal and draft tasks differ')
  const reference = { pr: review.pr, revision: review.revision, scenario_id: 'formal:' + attempt + ':0' }
  const [explanation] = await Promise.all([observe(page, path), button('正式检查').click()])
  assert.deepEqual(explanation.input, reference)
  assert.deepEqual(explanation.result.after, preview.result.rule_effects)
  await button('退出码策略变化 1 项').waitFor()
  await button('依赖要求变化 1 项').waitFor()
  await card('check_limits').getByText('放宽为不限退出码').waitFor()
  await card(task).getByText('新增接受跳过').waitFor()
  assert.deepEqual(await page.locator('.caseSides b').allTextContents(), ['main · 求值通过', '支线 · 求值通过'])
  return { reference, review, explanation }
}

async function assertFocus(element) {
  const visible = await element.evaluate((node) => {
    const box = node.getBoundingClientRect()
    const target = document.elementFromPoint(box.left + box.width / 2, box.top + box.height / 2)
    return node === document.activeElement && node.contains(target)
  })
  const name = (await element.getAttribute('aria-label')) || (await element.innerText())
  assert.ok(visible, 'Expected visible keyboard focus on ' + name)
}

async function checkHypothesis(reference, change, first, second, expected) {
  const [call] = await Promise.all([observe(page, path), change()])
  const inputs = []
  if (first) inputs.push({ task_instance_id: check, as_of_date: friday, ...first })
  if (second) inputs.push({ task_instance_id: market, as_of_date: friday, state: second })
  const downstream = { task_instance_id: 'fund_nav("UK").publish_nav', as_of_date: friday }
  assert.deepEqual(call.input, { ...reference, task_id: task, downstream, inputs })
  assert.deepEqual([call.result.before.verdict, call.result.after.verdict], expected)
  const labels = {
    SATISFIED: '整体满足',
    IMPOSSIBLE: '整体不满足',
    WAITING: '整体仍等待',
    null: '缺少输入，无法试算',
  }
  for (const [index, value] of expected.entries()) {
    await lab.locator('.ruleVerdict').nth(index).getByText(labels[value], { exact: true }).waitFor()
  }
  return call
}

async function inspectLayout(name, width, observations, reference) {
  await page.setViewportSize({ width, height: 940 })
  await (width === 390 ? lab.locator('.ruleResults') : lab).evaluate((box) => box.scrollIntoView({ block: 'start' }))
  const layout = await lab.evaluate((box) => {
    const [left, right] = [...box.querySelectorAll('.ruleResults > section')].map((el) => el.getBoundingClientRect())
    const root = box.closest('.releaseTable')
    return {
      stacked: left.bottom <= right.top + 1,
      overflow: document.documentElement.scrollWidth > innerWidth || root.scrollWidth > root.clientWidth,
      labels: [...box.querySelectorAll('.ruleVerdict b')].map((el) => el.textContent),
      focusable: [...root.querySelectorAll('button, input, select')].every((el) => {
        const bounds = el.getBoundingClientRect()
        return bounds.left >= -1 && bounds.right <= innerWidth + 1 && el.tabIndex === 0
      }),
    }
  })
  assert.deepEqual(layout, { stacked: width === 390, overflow: false, labels: ['main', '支线'], focusable: true })
  await collect(page, name, width === 390 ? '.scenarioContent' : '.ruleLab', observations, {
    ...reference,
    ...layout,
    day: friday,
    task,
    exit: 2,
    decisions: await lab.locator('.ruleVerdict strong').allTextContents(),
  })
}

async function checkNavigation() {
  await code.press('Escape')
  await assertFocus(trigger)
  assert.equal(await lab.count(), 0)
  const heading = button('放行条件')
  await heading.scrollIntoViewIfNeeded()
  await heading.press('Space')
  await assertFocus(heading)
  assert.equal(await heading.getAttribute('aria-expanded'), 'false')
  await heading.press('Enter')
  await page.keyboard.press('Tab')
  await assertFocus(button('退出码策略变化 1 项'))
  await page.keyboard.press('Enter')
  await assertFocus(button('check_limits'))
  await card('check_limits').getByRole('button', { name: '被 publish_nav 引用' }).press('Enter')
  await assertFocus(button(task))
  await page.keyboard.press('Tab')
  const jump = button('查看定义 · publish_nav')
  await assertFocus(jump)
  await page.keyboard.press('Enter')
  const picker = page.getByLabel('定位任务', { exact: true })
  await assertFocus(picker)
  assert.equal(await picker.inputValue(), task)
  assert.equal(await page.locator('.taskComparison').count(), 1)
  await button('返回放行条件').press('Enter')
  await assertFocus(jump)
  assert.equal(await picker.inputValue(), '')
}

async function verifyInterruption() {
  await button('变更').click()
  const endpoint = '**/v1/' + path
  // Interrupt just this read. The comparison and the subsequent retry use stored evidence.
  await page.route(endpoint, (route) => route.abort('failed'))
  try {
    await button('正式检查').click()
    await page.getByText(/解释暂不可用/).waitFor()
    await page.locator('.taskComparison h3').filter({ hasText: 'check_limits' }).waitFor()
    assert.equal(await table.count(), 0)
    assert.match(await page.locator('.gateDetails summary').innerText(), /有效批准 0 \/ 1/)
  } finally {
    await page.unroute(endpoint)
  }
  await button('重试解释').press('Enter')
  await button('依赖要求变化 1 项').waitFor()
  assert.equal(await lab.count(), 0)
}

try {
  const preview = await verifyPreview()
  const { reference, review, explanation } = await submitReview(preview)
  const start = requests.length
  const pass = 'SATISFIED'
  const fail = 'IMPOSSIBLE'
  const missing = [null, null]
  const run = (...args) => checkHypothesis(reference, ...args)
  await run(() => trigger.press('Enter'), null, null, missing)
  assert.equal(await external.locator('option[value="exit"]').count(), 0)
  const zero = { exit_code: '0' }
  await run(() => local.selectOption('exit'), zero, null, missing)
  await run(() => external.selectOption('Unsettled'), zero, 'Unsettled', ['WAITING', 'WAITING'])
  await run(() => external.selectOption('Failure'), zero, 'Failure', [fail, fail])
  await run(() => external.selectOption('Success'), zero, 'Success', [pass, pass])
  await run(() => code.fill('99'), { exit_code: '99' }, 'Success', [fail, pass])
  const result = await run(() => code.fill('2'), { exit_code: '2' }, 'Success', [fail, pass])
  const sides = lab.locator('.ruleResults > section')
  await sides.first().getByText('原始结果 · 失败 → 有效状态 · 失败').waitFor()
  await sides.last().getByText('原始结果 · 自然成功 → 有效状态 · 自然成功').first().waitFor()
  await inspectLayout('release', 1440, [preview, explanation, result], reference)
  await inspectLayout('release-narrow', 390, [explanation, result], reference)
  await checkNavigation()
  await run(() => trigger.press('Space'), null, null, missing)
  await run(() => external.selectOption('Success'), null, 'Success', missing)
  await run(() => local.selectOption('Skipped'), { state: 'Skipped' }, 'Success', [fail, pass])
  await run(() => local.selectOption('ManuallySucceeded'), { state: 'ManuallySucceeded' }, 'Success', [pass, pass])
  await run(() => local.selectOption('timeout'), { exception: 'timeout' }, 'Success', [fail, fail])
  assert.equal(await code.count(), 0)
  await verifyInterruption()
  const calls = requests.slice(start)
  assert.ok(
    calls.every((key) => [path, 'config/status', 'config/review'].includes(key)),
    calls.join(', '),
  )
  const [after] = await Promise.all([observe(page, 'config/review'), button('刷新评审').click()])
  assert.ok(isDeepStrictEqual(after.result, review), 'The read-only comparison changed the proposal')
  assert.deepEqual(errors, [])
} finally {
  await browser.close()
}
