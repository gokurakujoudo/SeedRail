import assert from 'node:assert/strict'
import { chromium } from 'playwright-core'

const browser = await chromium.launch({
  channel: process.env.SEEDRAIL_BROWSER || 'msedge',
  headless: true,
  args: ['--disable-background-networking'],
})
try {
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 } })
  page.setDefaultTimeout(15000)
  const button = (name) => page.getByRole('button', { name, exact: true })
  const grid = (kind, target, focus, day) =>
    page.goto(process.argv[2] + '#' + new URLSearchParams({ page: 'tasks', grid: kind, target, focus, dayKey: day }))
  await page.goto(process.argv[2])
  await page.getByLabel('用户名').fill('observer')
  await page.getByLabel('密码', { exact: true }).fill('ReviewSettlement29')
  await button('登录').click()
  await page.getByRole('heading', { name: '任务监控' }).waitFor()
  await grid('group', 'market_close.UK', 'market_close.UK.primary_quotes', '2026-12-11')
  await button('market_close.UK.primary_quotes 2026-12-11 Failure').waitFor()
  assert.equal(await page.locator('.matrixCell').count(), 80)
  assert.equal(await page.locator('.matrixAxis > div').count(), 10)
  assert.ok(
    await page
      .locator('.matrixPane')
      .evaluate((e) => e.scrollWidth <= e.clientWidth && e.scrollHeight <= e.clientHeight),
  )
  assert.ok(await page.evaluate(() => document.documentElement.scrollHeight <= innerHeight))
  assert.equal(await page.locator('.matrixCanvas header button').count(), 8)
  assert.equal(await page.getByText('2026-12-12', { exact: true }).count(), 0)
  assert.equal(await page.locator('.matrixAxis').getByText('primary_quotes', { exact: true }).count(), 1)
  await grid('anchor', 'fund_nav.UK.carry_nav', 'fund_nav.UK.carry_nav', '2026-12-14')
  const carry = button('fund_nav.UK.carry_nav 2026-12-14 Success')
  await carry.waitFor()
  await Promise.all([
    page.waitForResponse((r) => r.url().includes('/v1/grid?') && r.url().includes('evidence=true') && r.ok()),
    button('派发证据').click(),
  ])
  await page.locator('.matrix footer').getByText(/命中 Success/).first().waitFor()
  await carry.waitFor()
  const friday = button('fund_nav.UK.publish_nav 2026-12-11 Success')
  assert.ok((await friday.boundingBox()).x < (await carry.boundingBox()).x)
  await page
    .locator('.matrix footer')
    .getByText(/publish_nav.*2026-12-11.*carry_nav.*2026-12-14/)
    .waitFor()
  await page.locator('.matrixCanvas svg path[stroke]').first().waitFor({ state: 'attached' })
  await carry.click()
  await page.getByText('首次放行证据').waitFor()
  assert.ok(await page.evaluate(() => document.documentElement.scrollHeight <= innerHeight))
  await button('收起详情').click()
  await grid('group', 'fund_nav.UK', 'fund_nav.UK.custody_positions', '2026-12-14')
  await button('fund_nav.UK.custody_positions 2026-12-14 Success').click()
  await page.getByTitle('本版共 2 次执行').waitFor()
  await page.locator('.runs button').filter({ hasText: 'Failure' }).click()
  await page.getByText(/退出码 2/).waitFor()
  assert.equal(await page.locator('.runs button').count(), 2)
  assert.equal(await page.locator('.runs [aria-pressed="true"]').filter({ hasText: 'Failure' }).count(), 1)
} finally {
  await browser.close()
}
