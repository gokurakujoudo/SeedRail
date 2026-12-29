import assert from 'node:assert/strict'

export async function verifyGrants(browser, url, signIn) {
  const context = await browser.newContext({ viewport: { width: 1440, height: 940 } })
  const page = await context.newPage()
  page.setDefaultTimeout(12000)
  const button = (name) => page.getByRole('button', { name, exact: true })
  const fund = 'Task Group Root / 基金'
  const uk = fund + ' / UK'
  const region = page.getByRole('region', { name: '核对范围' })
  const panel = page.locator('.accountDesk')
  const writes = []
  page.on('request', (request) => {
    if (request.method() === 'POST' && request.url().endsWith('/v1/accounts')) writes.push(request)
  })
  try {
    await page.goto(url)
    await signIn(page, 'admin')
    await panel.getByRole('combobox', { name: '账号', exact: true }).selectOption('settlement')
    await button('查看有效权限 · ' + uk).click()
    const parent = page.getByLabel(fund + ' 执行任务', { exact: true })
    assert.equal(await parent.isChecked(), true)
    await parent.uncheck()
    await button('核对变更').click()
    await region.getByText('核对 4 个现存目录，3 个目录的实际权限改变').waitFor()
    const london = region.locator('.accountImpact').filter({ hasText: uk })
    await london.getByText(/失去.*正式命令和日志/).waitFor()
    assert.doesNotMatch(await london.textContent(), /查看任务/)
    await region.getByText(fund + ' / US').waitFor()
    for (const [name, width] of [
      ['grants', 1440],
      ['narrow', 390],
    ]) {
      await page.setViewportSize({ width, height: 940 })
      await button('保存授权').scrollIntoViewIfNeeded()
      assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth))
      if (process.env.SEEDRAIL_GRID_SCREENSHOTS === '1')
        await panel.screenshot({ path: name + '.png', animations: 'disabled' })
    }
    await button('保存授权').click()
    await button('取消').click()
    assert.equal(writes.length, 0)
    assert.equal(await parent.isChecked(), false)
    await button('核对变更').click()
    await button('保存授权').click()
    await button('确认保存授权').click()
    await panel.getByText('账号已更新').waitFor()
    assert.equal(writes.length, 1)
    await panel.getByText('直接变更 0 项').waitFor()
    assert.equal(await parent.isChecked(), false)
    assert.equal(await page.getByLabel(uk + ' 查看任务', { exact: true }).isChecked(), true)
  } finally {
    await context.close()
  }
}
