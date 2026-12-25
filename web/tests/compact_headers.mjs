import assert from 'node:assert/strict'

// These checks run at desktop widths where the selected tools fit on a single line.
async function measureStrip(page, selector, height, controls) {
  const strip = page.locator(selector)
  await strip.waitFor()
  const metrics = await strip.evaluate((bar, controls) => {
    const rect = bar.getBoundingClientRect()
    const css = getComputedStyle(bar)
    return {
      height: rect.height,
      margins: [css.marginTop, css.marginBottom],
      controls: controls
        ? Array.from(bar.querySelectorAll(controls), (el) => {
            const box = el.getBoundingClientRect()
            return {
              name: el.getAttribute('aria-label') || el.textContent?.trim().slice(0, 24) || el.tagName,
              height: box.height,
              top: box.top - rect.top,
              bottom: rect.bottom - box.bottom,
            }
          }).filter((c) => c.height > 0)
        : [],
    }
  }, controls)
  const where = page.url().split('#').pop() + ' · ' + selector
  assert.equal(metrics.height, height, where + ' height including padding and borders')
  assert.deepEqual(metrics.margins, ['0px', '0px'], where + ' vertical margins')
  if (controls) assert.ok(metrics.controls.length, where + ' must expose a visible action')
  for (const button of metrics.controls) {
    assert.equal(button.height, 28, where + ' · ' + button.name)
    assert.ok(button.top >= 0 && button.bottom >= 0, where + ' clips ' + button.name)
  }
}

export async function verifyHeader(page, selector, controls = ':scope > button', title = true) {
  await measureStrip(page, '.mast', 44)
  if (title) await measureStrip(page, '.workspace > .pageTitle', 36, '.buttons > button')
  await measureStrip(page, selector, 36, controls)
}

export async function inspectServiceHeaders(page) {
  await page.getByRole('link', { name: 'Seeder', exact: true }).click()
  const create = page.getByRole('button', { name: '手工 Seed', exact: true })
  await create.waitFor()
  await verifyHeader(page, '.seedDesk > aside > header.line')
  await create.click()
  await page.getByRole('heading', { name: '手工 Seed', exact: true }).waitFor()
  await verifyHeader(page, '.seedDesk > article > header.line')
  await page.getByRole('link', { name: 'Worker', exact: true }).click()
  const node = page.locator('.nodeActivity .worker h3 button').first()
  await node.waitFor()
  await verifyHeader(page, '.nodeActivity > .cardTitle', '')
  await node.click()
  await page.getByRole('button', { name: '返回节点' }).waitFor()
  await verifyHeader(page, '.nodeActivity > .cardTitle')
}
