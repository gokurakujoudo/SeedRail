import assert from 'node:assert/strict'
import { chromium } from 'playwright-core'
import { verifyGrants } from './browser_grants.mjs'

const url = process.argv[2]
const browser = await chromium.launch({
  channel: process.env.SEEDRAIL_BROWSER || 'msedge',
  headless: true,
  args: ['--disable-background-networking'],
})
const context = await browser.newContext()
const remote = await browser.newContext()
const errors = []
for (const profile of [context, remote]) {
  profile.setDefaultTimeout(8000)
  profile.on('page', (p) => p.on('pageerror', (e) => errors.push(e.message)))
}
const button = (p, name) => p.getByRole('button', { name, exact: true })
const current = (p, name) => p.locator('.profile span', { hasText: name }).waitFor()
const fill = (p, name, value) => p.getByLabel(name, { exact: true }).fill(value)
async function openDesk(profile = context) {
  const p = await profile.newPage()
  await p.goto(url)
  return p
}
async function signIn(p, name, choose = false) {
  if (choose) await button(p, name).click()
  else await fill(p, '用户名', name)
  await fill(p, '密码', 'ReconcileDaily28' + name)
  await button(p, '登录').click()
  await current(p, name)
}
async function switchUser(p, name) {
  await p.locator('.profile').click()
  await button(p, '切换到 ' + name).click()
}
async function verifyRepair(page) {
  await page.goto(url + '#page=tasks&id=quotes&date=2026-02-06&run=1')
  await button(page, '以此创建临时任务').click()
  const folder = page.locator('select[name=folder_id]')
  await folder.waitFor()
  assert.equal(await folder.isDisabled(), true)
  assert.equal(await page.getByLabel('业务日期', { exact: true }).inputValue(), '2026-02-06')
  assert.equal(await page.getByLabel('期待退出码', { exact: true }).inputValue(), '[0]')
  await fill(page, '参数 3', 'print("backup")')
  await page.getByLabel('初始状态').selectOption('Paused')
  await button(page, '预览命令').click()
  await page.getByText(/当前执行已结束/).waitFor()
  await button(page, '确认提交').click()
  await button(page, '查看任务实例').click()
  await page.getByRole('button', { name: /返回原任务 · quotes/ }).click()
  await page.getByRole('button', { name: /关联临时任务 · temporary/ }).waitFor()
  await button(page, '人工确认成功').waitFor()
}
async function verifyIsolation() {
  const a = await openDesk()
  await signIn(a, 'alice')
  const separate = await openDesk(remote)
  await signIn(separate, 'alice')
  await verifyRepair(separate)
  const b = await openDesk()
  await current(b, 'alice')
  await b.locator('.profile').click()
  await button(b, '添加账号').click()
  await fill(b, '用户名', 'bob')
  await fill(b, '密码', 'ReconcileDaily28bob')
  await button(b, '登录并切换').click()
  await current(b, 'bob')
  await current(a, 'alice')
  const candidate = await openDesk()
  await signIn(candidate, 'bob', true)
  await a.reload()
  await current(a, 'alice')
  const popup = a.waitForEvent('popup')
  await a.evaluate(() => {
    window.open(location.href, '_blank')
  })
  const copy = await popup
  await current(copy, 'alice')
  await button(copy, '新建临时任务').click()
  await fill(copy, '可执行文件', 'alice-only.exe')
  copy.on('dialog', (dialog) => dialog.accept())
  await switchUser(copy, 'bob')
  await fill(copy, '密码', 'incorrect')
  await button(copy, '确认切换').click()
  await copy.getByText('用户名或密码不正确').waitFor()
  await button(copy, '取消').click()
  assert.equal(await copy.getByLabel('可执行文件').inputValue(), 'alice-only.exe')
  await switchUser(copy, 'bob')
  await fill(copy, '密码', 'ReconcileDaily28bob')
  await button(copy, '确认切换').click()
  await current(copy, 'bob')
  await current(a, 'alice')
  await button(copy, '新建临时任务').click()
  assert.equal(await copy.getByLabel('可执行文件').inputValue(), '')
  const otherPopup = a.waitForEvent('popup')
  await a.evaluate(() => {
    window.open(location.href, '_blank')
  })
  const other = await otherPopup
  await current(other, 'alice')
  await a.locator('.profile').click()
  await button(a, '退出登录').click()
  await a.getByText('登录 SeedRail').waitFor()
  await other.bringToFront()
  await other.getByText('登录 SeedRail').waitFor()
  await other.reload()
  await other.getByText('登录 SeedRail').waitFor()
  await current(b, 'bob')
  await current(copy, 'bob')
  await separate.reload()
  await current(separate, 'alice')
  assert.deepEqual(errors, [])
}
try {
  await verifyIsolation()
  await verifyGrants(browser, url, signIn)
} finally {
  await browser.close()
}
