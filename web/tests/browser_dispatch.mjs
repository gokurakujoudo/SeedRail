import assert from 'node:assert/strict'

export async function verifyRelease(page, dag) {
  const press = (name) => dag.getByRole('button', { name, exact: true }).click()
  const conditions = dag.getByLabel('依赖条件')
  await press('首次派发时')
  await conditions.waitFor()
  const accepted = conditions.getByRole('button').filter({ hasText: 'backup_quotes' })
  const discarded = conditions.getByRole('button').filter({ hasText: 'primary_quotes' })
  assert.match(await accepted.innerText(), /放行依据/)
  assert.match(await discarded.innerText(), /未命中/)
  await accepted.click()
  const link = dag.getByRole('button', { name: /^定位条件 .*backup_quotes.* → .*choose_quotes/, pressed: true })
  await link.waitFor()
  await discarded.click()
  const midpoint = await linkForInput(dag, 'backup_quotes')
  await page.mouse.click(midpoint.x, midpoint.y)
  await link.waitFor()
  assert.equal(await accepted.getAttribute('aria-pressed'), 'true')
  assert.equal(await discarded.getAttribute('aria-pressed'), 'false')
  await press('当前判定')
  await conditions.waitFor()
  assert.doesNotMatch(await conditions.innerText(), /放行依据/)
  await press('返回上一步')
  await link.waitFor()
  for (const width of [720, 1120, 1440]) {
    await page.setViewportSize({ width, height: 900 })
    assert.ok(
      await dag.evaluate((box) => {
        const list = box.querySelector('.decisionList')
        const canvas = box.querySelector('.dagViewport')
        return list.scrollWidth <= list.clientWidth && canvas.clientHeight > 150 && canvas.clientWidth > 230
      }),
      'Keep the condition list and graph readable at ' + width + 'px',
    )
  }
}

async function linkForInput(dag, name) {
  return dag
    .getByRole('button', { name: new RegExp('^定位条件 .*' + name + '.* → .*choose_quotes') })
    .evaluate((path) => {
      const p = path.getPointAtLength(path.getTotalLength() / 2).matrixTransform(path.getScreenCTM())
      return { x: p.x, y: p.y }
    })
}
