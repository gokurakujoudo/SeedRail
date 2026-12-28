import assert from 'node:assert/strict'

export async function inspectComparison(page) {
  await page.locator('.monaco-diff-editor.side-by-side').waitFor()
  await page.waitForFunction(() =>
    ['backup', 'exchange'].every((word) => window.monaco.editor.getModels().some((m) => m.getValue().includes(word))),
  )
  await inspectLineNumbers(page)
  await page.getByRole('button', { name: '统一', exact: true }).click()
  await page.locator('.monaco-diff-editor:not(.side-by-side)').waitFor()
  await inspectLineNumbers(page)
}

async function inspectLineNumbers(page) {
  const originals = await page.evaluate(() => {
    const models = window.monaco.editor.getModels()
    const sources = models.map((model) => model.getValue())
    for (const [i, model] of models.entries()) model.setValue('# Price checks\n'.repeat(105) + sources[i])
    return sources
  })
  for (const zoom of [1, 1.25]) {
    await page.evaluate((zoom) => {
      document.body.style.zoom = String(zoom)
      for (const editor of window.monaco.editor.getEditors()) {
        editor.layout()
        editor.setPosition({ lineNumber: 100, column: 1 })
        editor.revealLineInCenter(100)
      }
    }, zoom)
    const gutter = page.locator('.codeSurface .line-numbers:visible')
    await gutter.filter({ hasText: /^100$/ }).first().waitFor()
    const wrapped = await gutter.filter({ hasText: /^\d+$/ }).evaluateAll((numbers) =>
      numbers.flatMap((number) => {
        const text = document.createRange()
        text.selectNodeContents(number)
        const glyphs = text.getBoundingClientRect()
        const box = number.getBoundingClientRect()
        const lineHeight = parseFloat(getComputedStyle(number).lineHeight)
        return number.offsetHeight > lineHeight || glyphs.left < box.left - 1 || glyphs.right > box.right + 1
          ? [number.textContent]
          : []
      }),
    )
    assert.deepEqual(wrapped, [], 'Line numbers must fit their gutter at zoom ' + zoom)
  }
  await page.evaluate((sources) => {
    document.body.style.zoom = ''
    for (const [i, model] of window.monaco.editor.getModels().entries()) model.setValue(sources[i])
  }, originals)
}

async function inspectHelperSignatures(page, original) {
  const demo =
    'demo: (name, book, day) -> ["python", "-c", "import sys; print(*sys.argv[1:]); print(sys.version)", name, book, f"{day}"]'
  const example = [
    original,
    demo,
    'tasks.sample.expected_exit_codes: [0]',
    'tasks.sample.argv: demo(task_id, portfolio, as_of_date)',
    'tasks.next.depends: tasks.sample(required=status.Success)',
    'tasks.next.argv: demo()',
  ].join('\n')
  const replaceSource = (source) =>
    page.evaluate((value) => window.monaco.editor.getEditors()[0].getModel().setValue(value), source)
  await replaceSource(example)
  await page.waitForFunction(() =>
    window.monaco.editor.getModelMarkers({ owner: 'seedrail-lcl' }).some((m) => m.message.includes('name, book, day')),
  )
  await replaceSource(example.replace('demo()', 'demo(task_id, portfolio, as_of_date)'))
  await page.waitForFunction(() => window.monaco.editor.getModelMarkers({ owner: 'seedrail-lcl' }).length === 0)
  const position = await page.evaluate(() => {
    const editor = window.monaco.editor.getEditors()[0]
    editor.focus()
    editor.setPosition(editor.getModel().getPositionAt(editor.getValue().indexOf('sample(required') + 2))
    return editor.getPosition()
  })
  await page.keyboard.press('F12')
  const peek = page.getByRole('dialog', { name: '关联源码' })
  await peek.locator('.monaco-editor').waitFor()
  await page.keyboard.press('Escape')
  await peek.waitFor({ state: 'detached' })
  assert.deepEqual(await page.evaluate(() => window.monaco.editor.getEditors()[0].getPosition()), position)
  await page.getByRole('button', { name: '格式化', exact: true }).click()
  await page.waitForFunction(() =>
    window.monaco.editor
      .getEditors()[0]
      .getValue()
      .includes('-> ' + String.fromCharCode(92) + '\n    [ '),
  )
  await page.evaluate(() => {
    const editor = window.monaco.editor.getEditors()[0]
    const model = editor.getModel()
    editor.focus()
    editor.setPosition(model.getPositionAt(model.getValue().indexOf('demo(task_id') + 1))
    editor.trigger('keyboard', 'editor.action.showHover', {})
  })
  await page
    .locator('.monaco-hover')
    .getByText(/callable\(name: str, book: str, day: date\) → list\[str\]/)
    .first()
    .waitFor()
  await page.keyboard.press('Escape')
  await replaceSource(original)
}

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
  await inspectHelperSignatures(page, original)
  await inspectLineNumbers(page)
  await page.waitForFunction(() => window.monaco.editor.getModelMarkers({ owner: 'seedrail-lcl' }).length === 0)
}
