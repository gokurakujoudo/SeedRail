import assert from 'node:assert/strict'

export async function inspectFormatting(page) {
  const outline = page.locator('.templateOutline')
  const getText = () => page.evaluate(() => window.monaco.editor.getEditors()[0].getValue())
  const original = await getText()
  const prices = outline.getByText('prices', { exact: true })
  await prices.click()
  const line = await page.evaluate(() => {
    const editor = window.monaco.editor.getEditors()[0]
    return editor.getModel().getLineContent(editor.getPosition().lineNumber)
  })
  assert.ok(line.startsWith('tasks.prices.'))
  await page.evaluate(() => {
    const editor = window.monaco.editor.getEditors()[0]
    editor.setPosition(editor.getModel().getPositionAt(editor.getValue().indexOf('parameters.portfolio.type')))
  })
  await outline.locator('[aria-current="location"]').filter({ hasText: '参数' }).waitFor()
  assert.equal(await outline.locator('.outlineBody [aria-expanded]').count(), 1)
  assert.equal(await outline.getByText('portfolio', { exact: true }).count(), 0)
  await outline.getByRole('button', { name: /^Seeder/ }).click()
  const entry = await page.evaluate(() => {
    const editor = window.monaco.editor.getEditors()[0]
    return editor.getModel().getLineContent(editor.getPosition().lineNumber)
  })
  assert.ok(entry.startsWith('seeder.'))
  const format = page.getByRole('button', { name: '格式化', exact: true })
  await format.click()
  await page.waitForFunction(() => {
    const code = window.monaco.editor.getEditors()[0].getValue()
    return code.indexOf('seeder.argv') < code.indexOf('tasks.prices.argv')
  })
  await page.keyboard.press('Control+z')
  assert.equal(await getText(), original)
  await page.waitForFunction(() => window.monaco.editor.getModelMarkers({ owner: 'seedrail-lcl' }).length === 0)
}
