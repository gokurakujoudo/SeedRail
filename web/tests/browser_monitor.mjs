import assert from 'node:assert/strict'
import { inspectServiceHeaders, verifyHeader } from './compact_headers.mjs'
import { verifySeeding } from './browser_seeders.mjs'
import { createHash } from 'node:crypto'
import { chromium } from 'playwright-core'

const [url, python, folder, stage] = process.argv.slice(2)
const browser = await chromium.launch({
  channel: process.env.SEEDRAIL_BROWSER || 'msedge',
  headless: true,
  args: ['--disable-background-networking'],
})
const context = await browser.newContext({ viewport: { width: 1360, height: 900 } })
const page = await context.newPage()
const errors = []
context.on('page', (tab) => tab.on('pageerror', (err) => errors.push(err.message)))
page.setDefaultTimeout(14000)
const button = (name, tab = page) => tab.getByRole('button', { name, exact: true })
const fill = (name, value) => page.getByLabel(name, { exact: true }).fill(value)
const heading = (name, tab = page) => tab.getByRole('heading', { name, exact: true }).waitFor()
async function checkViewport() {
  assert.ok(
    await page.evaluate(
      () => document.documentElement.scrollHeight <= innerHeight && document.documentElement.scrollWidth <= innerWidth,
    ),
    'Keep long lists and forms inside the workspace',
  )
}
async function verifyLogo() {
  const logo = page.getByRole('img', { name: 'SeedRail', exact: true })
  assert.equal(await logo.count(), 1, 'Expected the SeedRail wordmark on the current page')
  const source = await logo.evaluate(async (image) => {
    await image.decode()
    return image.currentSrc
  })
  const box = await logo.boundingBox()
  assert.ok(box && Math.abs(box.width - 3 * box.height) < 1)
  if (await page.locator('.mast').count()) assert.equal(box.width, 108, 'Keep the 3:1 wordmark inside the compact mast')
  else assert.ok(box.width >= 120, 'Keep the larger sign-in wordmark')
  const response = await context.request.get(source)
  assert.equal(response.headers()['content-type'], 'image/png')
  assert.equal(
    createHash('sha256')
      .update(await response.body())
      .digest('hex'),
    '3b9e59d2af0c7cef591f758ec213b3c77a213a440b3df527f4a2d09a889aafdd',
  )
}
async function startSession(password) {
  await fill('用户名', 'alice')
  await fill('密码', password)
  await button('登录').click()
}
async function releaseExecution(name, sequence, id) {
  await button(name).click()
  await fill('操作原因', '核对持仓')
  if (name === '强制一次') {
    assert.equal(await button('确认强制一次').isDisabled(), true)
    const risk = page.getByLabel('已核对重复写入风险', { exact: true })
    await risk.focus()
    await page.keyboard.press('Space')
    assert.equal(await risk.isChecked(), true)
  }
  await button('确认' + name).click()
  const execution = page.getByRole('button', { name: new RegExp('#' + sequence + ' · v0.*Success') })
  // The Worker starts a real process tree. Wait for the terminal report separately from UI actions.
  await execution.waitFor({ state: 'visible', timeout: 45000 })
  await execution.click()
  assert.equal(await execution.getAttribute('title'), '全局执行 ID：' + id)
  await page.locator('.logs pre').getByText('组合核对').waitFor()
  await button('stderr').click()
  await page.locator('.logs pre').getByText('差异').waitFor()
}
async function publishHoldings() {
  await startSession('FirstHoldings27')
  await heading('修改密码')
  await fill('当前密码', 'FirstHoldings27')
  await fill('新密码', 'ReconcileDaily28')
  await fill('确认新密码', 'ReconcileDaily28')
  await button('保存并重新登录').click()
  await startSession('ReconcileDaily28')
  await heading('任务监控')
  await verifyHeader(page, '.taskList > .filters', ':scope > button, .dateRange, select, input[name=group]')
  await verifyLogo()
  await page.locator('.taskRow').filter({ hasText: 'WaitDependency' }).waitFor()
  await checkViewport()
  const row = await page.locator('.taskRow').first().boundingBox()
  assert.ok(row && row.height >= 28 && row.height <= 32)
  await page.locator('.upstream').filter({ hasText: '2026-02-06' }).waitFor()
  await page.locator('.upstream').first().click()
  await page.getByText(/上游实例尚未登记/).waitFor()
  await button('返回列表').click()
  await button('级联重跑').click()
  const cascade = page.getByRole('dialog', { name: '级联重跑', exact: true })
  await cascade.getByRole('button', { name: '选择日期段' }).click()
  await cascade.getByRole('dialog', { name: '选择业务日期范围' }).waitFor()
  await page.keyboard.press('Escape')
  await button('预览影响').click()
  const cards = cascade.locator('.dagNode b')
  await cards.first().waitFor()
  assert.ok(
    await cards.evaluateAll((nodes) =>
      nodes.every((n) => n.scrollWidth <= n.clientWidth && n.scrollHeight <= n.clientHeight),
    ),
  )
  assert.equal(await cascade.locator('.dagViewport').evaluate((el) => getComputedStyle(el).cursor), 'grab')
  await cascade.getByLabel('统一优先级').fill('8100')
  await cascade.getByRole('combobox', { name: /^初态 / }).selectOption('paused')
  await button('核对 1 项').click()
  await button('确认级联重跑').click()
  await cascade.getByText(/已生效，请查看/).waitFor()
  await button('总览查看批次').waitFor()
  await button('查看请求').click()
  await page.locator('.requestBatch').getByText('Paused', { exact: true }).waitFor()
  await button('执行 #1 · 查看实例').click()
  await page.locator('.detail').getByText('Paused', { exact: true }).first().waitFor()
  await page.getByRole('link', { name: '总览', exact: true }).click()
  await page.getByRole('button', { name: /级联重跑 1/ }).click()
  await page.locator('.repairHeader').first().click()
  await page.getByLabel('批次任务 DAG').getByText('优先级 8100').waitFor()
  await page.getByRole('link', { name: '任务', exact: true }).click()
  await button('新建临时任务').click()
  await fill('业务日期', '2026-02-09')
  await page.getByLabel('初始状态').selectOption('Paused')
  await fill('可执行文件', python)
  const args = [
    '-IB',
    '-c',
    "import sys;open('holdings','a').write('A');sys.stdout.buffer.write('组合核对'.encode());sys.stderr.buffer.write('差异'.encode())",
  ]
  for (const [i, arg] of args.entries()) {
    await button('添加参数').click()
    await fill('参数 ' + (i + 1), arg)
  }
  await page.locator('.taskForm summary').click()
  await fill('工作目录', folder)
  await fill('环境变量（JSON，预览隐藏值）', '{"REGION":"PRIVATE_REGION"}')
  await checkViewport()
  await fill('期待退出码', '[bad')
  await button('预览命令').click()
  await page.getByText(/JSON 格式有误/).waitFor()
  await fill('期待退出码', '[0]')
  await button('预览命令').click()
  await button('确认提交').waitFor()
  assert.ok((await page.locator('pre').innerText()).includes('组合核对'))
  assert.ok(!(await page.locator('pre').innerText()).includes('PRIVATE_REGION'))
  const second = await context.newPage()
  await second.goto(page.url())
  await button('确认提交', second).waitFor()
  await button('确认提交').click()
  await Promise.all([heading('提交记录'), heading('提交记录', second)])
  for (const tab of [page, second]) {
    await button('查看任务实例', tab).waitFor()
    assert.ok(!(await tab.locator('body').innerText()).includes('组合核对'))
  }
  assert.equal(await page.getByRole('status').innerText(), await second.getByRole('status').innerText())
  await button('另建任务', second).click()
  await second.getByLabel('业务日期').fill('2026-02-09')
  await second.getByLabel('初始状态').selectOption('Paused')
  await second.getByLabel('可执行文件').fill('check-holdings.exe')
  await button('预览命令', second).click()
  await button('确认提交', second).waitFor()
  await context.addInitScript(() => {
    window.BroadcastChannel = undefined
  })
  await second.reload()
  await button('确认提交', second).waitFor()
  const third = await context.newPage()
  await third.goto(second.url())
  await button('确认提交', third).waitFor()
  // Hold both writes until each tab has independently decided to submit.
  const requests = []
  await context.route('**/previews/*/confirm', async (route) => {
    requests.push(route)
    if (requests.length === 2) await Promise.all(requests.map((r) => r.continue()))
  })
  await Promise.all([button('确认提交', second).click(), button('确认提交', third).click()])
  await Promise.all([heading('提交记录', second), heading('提交记录', third)])
  assert.equal(requests.length, 2)
  assert.equal(await second.getByRole('status').innerText(), await third.getByRole('status').innerText())
  assert.notEqual(await second.getByRole('status').innerText(), await page.getByRole('status').innerText())
  await third.close()
  await second.close()
  await button('查看任务实例').click()
  await releaseExecution('恢复', 1, 2)
  await page.reload()
  await button('stdout').waitFor()
  await page.locator('.logs pre').getByText('组合核对').waitFor()
}
async function repeatHoldings() {
  await startSession('ReconcileDaily28')
  await page.locator('.taskRow').filter({ hasText: 'Success' }).click()
  assert.equal(await page.locator('.taskRow').count(), 3)
  await releaseExecution('强制一次', 2, 4)
  await page.setViewportSize({ width: 390, height: 844 })
  await verifyLogo()
  await button('返回列表').waitFor()
  await checkViewport()
  const overflow = await page.evaluate(() =>
    [...document.querySelectorAll('body *')]
      .filter((x) => x.getBoundingClientRect().right > innerWidth)
      .map((x) => [x.tagName, x.className, x.getBoundingClientRect().right]),
  )
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), JSON.stringify(overflow))
  await page.getByRole('link', { name: '审计' }).click()
  await page
    .getByText(/强制重跑/)
    .first()
    .waitFor()
  await checkViewport()
  assert.ok(!(await page.locator('body').innerText()).includes('组合核对'))
  await verifySeeding(page)
  await inspectServiceHeaders(page)
  await page.locator('.profile').click()
  await button('退出登录').click()
  await heading('登录 SeedRail')
}
try {
  await page.goto(url)
  await heading('登录 SeedRail')
  await verifyLogo()
  if (stage === 'preview') await publishHoldings()
  else await repeatHoldings()
  assert.deepEqual(errors, [])
} catch (error) {
  console.error(errors, (await page.locator('body').innerText()).slice(-1000))
  throw error
} finally {
  await browser.close()
}
