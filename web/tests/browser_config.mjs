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
  await page.goto(user === 'archivist' ? url + '#page=config' : url)
  await page.getByLabel('用户名').fill(user)
  await page.getByLabel('密码', { exact: true }).fill('ResearchOnly2026')
  await button(page, '登录').click()
  await page.getByRole('heading', { name: '配置管理' }).waitFor()
  await button(page, '打开 pricing.lclcfg').waitFor()
  return page
}
async function inspectLanguage(page) {
  await page.locator('.monaco-editor').first().waitFor()
  const original = await page.evaluate(() => {
    const model = window.monaco.editor.getModels().find((item) => item.getLanguageId() === 'lcl')
    const source = model.getValue()
    model.setValue(source.replace('calendars.ALL_WEEKDAYS', '"weekday"'))
    return source
  })
  await page.waitForFunction(() =>
    window.monaco.editor.getModelMarkers({ owner: 'seedrail-lcl' }).some((m) => m.message.includes('ALL_WEEKDAYS')),
  )
  await page.evaluate((source) => {
    const editor = window.monaco.editor.getEditors()[0]
    const model = editor.getModel()
    model.setValue(source.replace('calendars.ALL_WEEKDAYS', 'calendars.'))
    const offset = model.getValue().indexOf('calendars.') + 'calendars.'.length
    editor.focus()
    editor.setPosition(model.getPositionAt(offset))
    editor.trigger('keyboard', 'editor.action.triggerSuggest', {})
  }, original)
  await page.locator('.suggest-widget.visible').getByText('ALL_WEEKDAYS', { exact: true }).first().waitFor()
  await page.keyboard.press('Escape')
  await page.evaluate((source) => {
    const editor = window.monaco.editor.getEditors()[0]
    editor.getModel().setValue(source)
    editor.setPosition(editor.getModel().getPositionAt(source.indexOf('business_calendar') + 3))
    editor.trigger('keyboard', 'editor.action.showHover', {})
  }, original)
  await page
    .locator('.monaco-hover')
    .getByText(/业务日历/)
    .first()
    .waitFor()
  await page.keyboard.press('Escape')
  await page.waitForFunction(() => window.monaco.editor.getModelMarkers({ owner: 'seedrail-lcl' }).length === 0)
  await page.evaluate(() => {
    const editor = window.monaco.editor.getEditors()[0]
    const model = editor.getModel()
    editor.setPosition(model.getPositionAt(model.getValue().indexOf('next_date:') + 3))
    editor.trigger('keyboard', 'editor.action.showHover', {})
  })
  await page
    .locator('.monaco-hover')
    .getByText(/next_date · date/)
    .first()
    .waitFor()
  await page.keyboard.press('Escape')
  const colors = await page
    .locator('.monaco-editor .view-lines span')
    .evaluateAll((nodes) => [...new Set(nodes.map((node) => getComputedStyle(node).color))])
  assert.ok(colors.length >= 4, 'Expected distinct LCL tokens, literals and field names')
  assert.ok(colors.includes('rgb(26, 78, 119)'), 'Expected blue task fields')
  assert.ok(colors.includes('rgb(0, 106, 76)'), 'Expected green string literals')
}
try {
  const alice = await signIn('research')
  const bob = await signIn('editor')
  const reader = await signIn('reader')
  assert.equal(await button(reader, '新建文件夹').count(), 0)
  await button(alice, '新建文件夹').click()
  await alice.getByLabel('文件夹名称').fill('交易所')
  await button(alice, '确认新建文件夹').click()
  await alice.getByRole('heading', { name: '交易所', exact: true }).waitFor()
  await alice.getByRole('button', { name: /全部模板/ }).click()
  await button(alice, '移动 pricing.lclcfg').click()
  await alice.getByLabel('目标文件夹').selectOption({ label: '交易所' })
  await button(alice, '确认移动文件').click()
  await alice.getByText('已移动 pricing.lclcfg').waitFor()
  await button(alice, '打开文件夹 交易所').click()
  await button(alice, '查看 pricing.lclcfg').click()
  await alice.getByText('编辑模式', { exact: true }).waitFor()
  await inspectLanguage(alice)
  for (const page of [bob, reader]) {
    await button(page, '打开 pricing.lclcfg').click()
    await page.getByText('只读模式', { exact: true }).waitFor()
  }
  assert.equal(await button(reader, '另存为新支线').count(), 0)
  assert.equal(await button(bob, '覆盖保存').count(), 0)
  const second = await alice.context().newPage()
  await second.goto(url)
  await button(second, '打开 pricing.lclcfg').click()
  await button(second, '停用组').click()
  await alice.locator('.monaco-editor').first().waitFor()
  await alice.evaluate(() => {
    const model = window.monaco.editor.getModels()[0]
    model.setValue(model.getValue().replace('exchange', 'backup'))
  })
  await button(alice, '覆盖保存').click()
  await alice.getByText('已保存支线 · 伦敦').waitFor()
  await button(second, '对比最新草稿').click()
  await second.waitForFunction(() => window.monaco.editor.getModels().some((m) => m.getValue().includes('backup')))
  await button(second, '退出比较').click()
  await second.locator('.monaco-diff-editor').waitFor({ state: 'detached' })
  await button(second, '返回源码').click()
  await second.waitForFunction(() =>
    window.monaco.editor.getModels().some((m) => m.getValue().includes('enabled: False')),
  )
  assert.equal(await button(second, '覆盖保存').isEnabled(), false)
  await button(alice, '检查并预览').click()
  await alice.getByLabel('模拟业务日').fill('2026-02-09')
  await alice.getByLabel(/Portfolio/).fill('A')
  await button(alice, '运行模拟').click()
  await alice.getByText(/pricing.A.*模拟任务/).waitFor()
  await button(bob, '另存为新支线').click()
  await bob.getByLabel('新支线名').fill('纽约')
  await button(bob, '确认另存为新支线').click()
  await bob.getByText('已保存支线 · 纽约').waitFor()
  await button(bob, '历史与比较').click()
  await bob.getByLabel('左侧版本').selectOption({ label: '伦敦' })
  await bob.getByLabel('右侧版本').selectOption({ label: '纽约' })
  await button(bob, '比较版本').click()
  await bob.locator('.monaco-diff-editor').waitFor()
  await bob.waitForFunction(() =>
    ['backup', 'exchange'].every((word) => window.monaco.editor.getModels().some((m) => m.getValue().includes(word))),
  )
  await button(bob, '返回源码').click()
  await bob.getByLabel('载入版本').selectOption({ label: '伦敦' })
  await button(bob, '载入编辑区').click()
  await bob.getByText(/已载入 伦敦/).waitFor()
  await bob.waitForFunction(() => window.monaco.editor.getModels().some((m) => m.getValue().includes('backup')))
  await reader.reload()
  await button(reader, '打开 pricing.lclcfg').click()
  await button(reader, '历史与比较').click()
  await reader.locator('.branchRow').filter({ hasText: '纽约' }).click()
  await reader.waitForFunction(() => window.monaco?.editor?.getModels().some((m) => m.getValue().includes('exchange')))
  await button(bob, '覆盖保存').click()
  await bob.getByText('已保存支线 · 纽约').waitFor()
  await button(reader, '刷新视图').click()
  await reader.getByText(/支线已更新或已删除/).waitFor()
  bob.once('dialog', (dialog) => dialog.accept())
  await button(bob, '删除支线').click()
  await bob.getByText('已删除支线 · 纽约').waitFor()
  const admin = await signIn('archivist')
  await button(admin, '打开 pricing.lclcfg').click()
  for (const number of [4, 7]) {
    await button(admin, '导入正式版本').click()
    await admin.getByLabel('正式版本号').fill(String(number))
    await admin.getByLabel('正式版本文件').setInputFiles({
      name: 'pricing.lclcfg',
      mimeType: 'text/plain',
      buffer: Buffer.from(
        '__LCL_VERSION__: 1\ntask_group_template_id: "pricing"\nenabled: False\n# Close ' + number + '\n',
      ),
    })
    await button(admin, '确认导入正式版本').click()
    await admin.getByText('已导入只读历史版本').waitFor()
    await admin
      .getByLabel('当前版本')
      .locator('option:checked')
      .filter({ hasText: 'v' + number })
      .waitFor({ state: 'attached' })
  }
  assert.equal(await button(admin, '覆盖保存').count(), 0)
  await button(admin, '历史与比较').click()
  await admin
    .getByText(/未激活/)
    .first()
    .waitFor()
  const diagram = admin.getByRole('region', { name: '版本历史图' })
  assert.match(await diagram.locator('.mainTip button').innerText(), /v7/)
  assert.match(await diagram.locator('.mainHistory button').innerText(), /v4/)
  assert.equal(await diagram.locator('.branchGraph button').count(), 1)
  for (const number of [4, 7]) {
    assert.equal(await button(admin, 'main · v' + number + '（导入）').count(), 1)
  }
  await admin.getByLabel('左侧版本').selectOption({ label: 'main · v4（导入）' })
  await admin.getByLabel('右侧版本').selectOption({ label: 'main · v7（导入）' })
  await button(admin, '比较版本').click()
  await admin.waitForFunction(() =>
    [4, 7].every((n) => window.monaco?.editor?.getModels().some((m) => m.getValue().includes('Close ' + n))),
  )
  await button(admin, '退出比较').click()
  await button(admin, '返回源码').click()
  await admin.getByText('只读模式', { exact: true }).waitFor()
  await button(admin, '模板文件').click()
  await admin.getByRole('heading', { name: '交易所', exact: true }).waitFor()
  assert.deepEqual(errors, [])
} catch (error) {
  for (const context of browser.contexts())
    for (const page of context.pages()) console.error((await page.locator('body').innerText()).slice(-380))
  throw error
} finally {
  await browser.close()
}
