import assert from 'node:assert/strict'

export async function inspectSearch(page) {
  await page.evaluate(() => window.monaco.editor.getEditors()[0].focus())
  await page.keyboard.press('Control+f')
  const widget = page.locator('.codeSurface .find-widget.visible')
  await widget.waitFor()
  await widget.locator('.find-part textarea').fill('portfolio')
  await widget.locator('.matchesCount').filter({ hasText: /\d/ }).waitFor()
  for (const part of ['find', 'replace']) {
    if (part === 'replace') await widget.locator('.button.toggle').click()
    const row = widget.locator('.' + part + '-part')
    await row.waitFor()
    const offsets = await row.evaluate((section) => {
      const middle = (el) => {
        const box = el.getBoundingClientRect()
        return box.top + box.height / 2
      }
      const field = section.querySelector('.monaco-inputbox')
      return [...section.querySelectorAll('.monaco-custom-toggle, .button')]
        .filter((el) => el.offsetWidth)
        .map((el) => [el.className, middle(el) - middle(field)])
    })
    assert.ok(offsets.length >= (part === 'find' ? 5 : 2))
    assert.deepEqual(
      offsets.filter(([, delta]) => Math.abs(delta) > 1),
      [],
      'Centre the ' + part + ' actions on the input row',
    )
  }
  await page.keyboard.press('Escape')
  await widget.waitFor({ state: 'hidden' })
}

export async function inspectVariableLinks(page) {
  const saved = await page.evaluate(() => window.monaco.editor.getEditors()[0].getValue())
  const source = [
    'task_group_template_id: "pricing"',
    'parameters.portfolio.display_title: "Portfolio"',
    'parameters.portfolio.type: "str"',
    'previous_day: (cal, day) -> cal.prev_bd(day)',
    'tasks.prices.argv: ["prices", portfolio, f"{portfolio}-{previous_day(calendars.ALL_WEEKDAYS, as_of_date)}"]',
    'tasks.close.depends: tasks.prices(as_of_date=previous_day(calendars.ALL_WEEKDAYS, as_of_date))',
  ]
  const setSource = (text) => page.evaluate((value) => window.monaco.editor.getEditors()[0].setValue(value), text)
  const cursor = () => page.evaluate(() => window.monaco.editor.getEditors()[0].getPosition())
  const count = (name) => page.locator('.variableLens[data-symbol="' + name + '"] button.variableCount')
  const entries = page.locator('button.variableUse')
  try {
    await setSource(source.join('\n'))
    await count('previous_day').waitFor()
    assert.equal(await count('portfolio').count(), 1)
    assert.equal(await count('portfolio').textContent(), '2 处引用')
    assert.equal(await count('previous_day').textContent(), '2 处引用')
    await count('portfolio').click()
    await entries.last().waitFor()
    assert.equal(await entries.count(), 2)
    await entries.last().click()
    assert.deepEqual(await cursor(), { lineNumber: 5, column: source[4].lastIndexOf('portfolio') + 1 })
    await page.keyboard.press('Alt+ArrowLeft')
    assert.equal((await cursor()).lineNumber, 2)
    await count('previous_day').click()
    await entries.first().click()
    assert.deepEqual(await cursor(), { lineNumber: 5, column: source[4].indexOf('previous_day') + 1 })
    const point = await page.evaluate(() => {
      const editor = window.monaco.editor.getEditors()[0]
      const position = editor.getPosition()
      const { left, top } = editor.getDomNode().getBoundingClientRect()
      const relative = editor.getScrolledVisiblePosition({ ...position, column: position.column + 2 })
      return { x: left + relative.left, y: top + relative.top + relative.height / 2 }
    })
    await page.mouse.move(point.x, point.y)
    await page.keyboard.down('Control')
    const link = page.locator('.definitionLink').first()
    await link.waitFor()
    assert.equal(await link.textContent(), 'previous_day')
    await page.mouse.click(point.x, point.y)
    await page.keyboard.up('Control')
    assert.equal((await cursor()).lineNumber, 4)
    await page.keyboard.press('Alt+ArrowLeft')
    assert.equal((await cursor()).lineNumber, 5)
    await page.keyboard.press('Shift+F12')
    await entries.last().waitFor()
    await page.keyboard.press('ArrowDown')
    await page.keyboard.press('Enter')
    assert.deepEqual(await cursor(), { lineNumber: 6, column: source[5].indexOf('previous_day') + 1 })
    await setSource(source.slice(0, -1).join('\n'))
    await count('previous_day').filter({ hasText: '1 处引用' }).waitFor()
  } finally {
    await setSource(saved)
  }
}
