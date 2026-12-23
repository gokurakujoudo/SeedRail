import assert from 'node:assert/strict'
import { chromium } from 'playwright-core'
const browser = await chromium.launch({ channel: process.env.SEEDRAIL_BROWSER || 'msedge', headless: true })
const url = process.argv[2]
const errors = []
const button = (page, name) => page.getByRole('button', { name, exact: true })
async function signIn(user) {
  const context = await browser.newContext()
  const page = await context.newPage()
  page.setDefaultTimeout(24000)
  page.on('request', (request) => {
    const path = new URL(request.url()).pathname
    if (/^\/v1\/(instances|workers|audit|executions)/.test(path)) errors.push(path)
  })
  page.on('console', (entry) => {
    if (['warning', 'error'].includes(entry.type())) console.error(entry.text().slice(0, 450))
  })
  page.on('pageerror', (error) => errors.push(error.stack || error.message))
  await page.goto(url)
  await page.getByLabel('用户名').fill(user)
  await page.getByLabel('密码', { exact: true }).fill('ResearchOnly2026')
  await button(page, '登录').click()
  await page.getByRole('heading', { name: '配置管理' }).waitFor()
  await page.getByText('groups/本地 行情.lclcfg', { exact: true }).first().waitFor()
  return page
}
try {
  const alice = await signIn('research')
  const bob = await signIn('editor')
  const reader = await signIn('reader')
  assert.equal(await button(reader, '从此提交另开支线').count(), 0)
  await button(alice, '从此提交另开支线').click()
  await button(alice, '保存草稿').waitFor()
  const second = await alice.context().newPage()
  await second.goto(url)
  await second.getByText('groups/本地 行情.lclcfg', { exact: true }).first().waitFor()
  const select = second.getByLabel('选择版本')
  await select.selectOption({ index: 1 })
  await button(second, '保存草稿').waitFor()
  await button(second, '停用组').click()
  await alice.locator('.monaco-editor').first().waitFor()
  await alice.waitForFunction(() => window.monaco.editor.getModels().length === 1)
  await alice.evaluate(() => {
    const model = window.monaco.editor.getModels()[0]
    model.setValue(model.getValue().replace('exchange', 'backup'))
  })
  await button(alice, '保存草稿').click()
  await alice.getByText(/草稿已保存/).waitFor()
  await second.getByText(/主线或草稿已更新/).waitFor()
  await button(second, '保存草稿').click()
  await second.getByText(/草稿已更新，已保留/).waitFor()
  await button(second, '对比最新草稿').click()
  await second.waitForFunction(() => window.monaco.editor.getModels().some((m) => m.getValue().includes('backup')))
  await button(alice, '并排').click()
  await alice.locator('.monaco-diff-editor').waitFor()
  await button(alice, '检查并预览').click()
  await alice.getByLabel('模拟业务日').fill('2026-02-09')
  await alice.getByLabel(/Portfolio/).fill('A')
  await button(alice, '运行模拟').click()
  await alice.getByText(/pricing.A.*模拟任务/).waitFor()
  await alice.getByLabel('提交说明').fill('Use backup feed')
  await button(alice, '提交到临时支线').click()
  await alice.getByText(/已提交，未发布/).waitFor()
  await button(bob, '刷新视图').click()
  await bob.waitForFunction(() => document.querySelectorAll('select[aria-label="选择版本"] option').length === 2)
  await bob.getByLabel('选择版本').selectOption({ index: 1 })
  await bob.waitForFunction(() => window.monaco.editor.getModels().some((m) => m.getValue().includes('backup')))
  await button(bob, '从此提交另开支线').click()
  await button(bob, '保存草稿').waitFor()
  assert.deepEqual(errors, [])
} catch (error) {
  for (const context of browser.contexts())
    for (const page of context.pages()) console.error((await page.locator('body').innerText()).slice(-380))
  throw error
} finally {
  await browser.close()
}
