import assert from 'node:assert/strict'

const paddingLines = 105
const padding = '# Price checks\n'.repeat(paddingLines)
const replaceSource = (page, source) =>
  page.evaluate((text) => window.monaco.editor.getEditors()[0].setValue(text), source)

export async function inspectComparison(page) {
  await page.locator('.monaco-diff-editor.side-by-side').waitFor()
  await inspectDiffLines(page)
  await page.getByRole('button', { name: '统一', exact: true }).click()
  await page.locator('.monaco-diff-editor:not(.side-by-side)').waitFor()
  await inspectDiffLines(page)
}

async function changedLine(page, diff) {
  await page.waitForFunction((diff) => diff.getLineChanges() !== null, diff)
  const changes = await diff.evaluate((diff) => {
    const { original, modified } = diff.getModel()
    return diff.getLineChanges().map(({ originalStartLineNumber: left, modifiedStartLineNumber: right }) => ({
      left,
      right,
      before: original.getLineContent(left),
      after: modified.getLineContent(right),
    }))
  })
  assert.equal(changes.length, 1)
  const [{ left, right, before, after }] = changes
  assert.equal(left, right)
  assert.match(before, /backup/)
  assert.match(after, /exchange/)
  return left
}

async function inspectDiffLines(page) {
  // Monaco 0.52 also lists disposed comparisons whose models have been detached.
  const diff = await page.evaluateHandle(() => window.monaco.editor.getDiffEditors().find((entry) => entry.getModel()))
  const line = await changedLine(page, diff)
  const restore = await diff.evaluateHandle((diff, padding) => {
    const { editor } = window.monaco
    const saved = diff.getModel()
    // Replace both sides together so the old diff never sees the new line counts.
    const extend = (model) => editor.createModel(padding + model.getValue(), model.getLanguageId())
    const long = { original: extend(saved.original), modified: extend(saved.modified) }
    diff.setModel(long)
    return () => {
      diff.setModel(saved)
      long.original.dispose()
      long.modified.dispose()
    }
  }, padding)
  try {
    assert.equal(await changedLine(page, diff), line + paddingLines)
    await inspectLineNumbers(page)
  } finally {
    await restore.evaluate((restore) => restore())
    await restore.dispose()
  }
  assert.equal(await changedLine(page, diff), line)
  await diff.dispose()
  assert.equal(await page.evaluate(() => window.monaco.editor.getModels().length), 2)
}

async function inspectLineNumbers(page) {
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
  await page.evaluate(() => (document.body.style.zoom = ''))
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
  await replaceSource(page, example)
  await page.waitForFunction(() =>
    window.monaco.editor.getModelMarkers({ owner: 'seedrail-lcl' }).some((m) => m.message.includes('name, book, day')),
  )
  await replaceSource(page, example.replace('demo()', 'demo(task_id, portfolio, as_of_date)'))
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
  await replaceSource(page, original)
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
  await replaceSource(page, padding + original)
  await inspectLineNumbers(page)
  await replaceSource(page, original)
  await page.waitForFunction(() => window.monaco.editor.getModelMarkers({ owner: 'seedrail-lcl' }).length === 0)
}
