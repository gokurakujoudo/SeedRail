import assert from 'node:assert/strict'
import { verifyHeader } from './compact_headers.mjs'
import { verifyRelease } from './browser_dispatch.mjs'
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
  await grid('group', 'market_close("UK")', 'market_close("UK").primary_quotes', '2026-12-11')
  await button('market_close("UK").primary_quotes 2026-12-11 Failure').waitFor()
  const tools = ':scope > button, .dateRange, form > button, select, input[name=limit]'
  await verifyHeader(page, '.matrixBar', tools, false)
  await page.locator('.matrixCell').nth(79).waitFor()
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
  const labels = await page
    .locator('.matrixCanvas header button')
    .evaluateAll((nodes) => nodes.map((n) => n.getAttribute('aria-label')))
  const header = await page.locator('.matrixCanvas header button').first().boundingBox()
  assert.equal(header.width, 48)
  assert.equal((await page.locator('.matrixAxis > div').first().boundingBox()).height, 36)
  assert.ok(header.height <= 46)
  assert.ok(
    await page
      .locator('.matrixCanvas header button')
      .evaluateAll((nodes) =>
        nodes.every((el) => el.clientWidth >= el.scrollWidth && el.clientHeight >= el.scrollHeight),
      ),
  )
  assert.equal(labels[4], '26-12-11 (五)')
  assert.equal(labels[5], '26-12-14 (一)')
  assert.equal(await page.getByRole('button', { name: /候选依赖|派发证据/ }).count(), 0)
  assert.ok(
    await page.locator('.matrixCell').evaluateAll((nodes) =>
      nodes.every((n) => {
        const box = n.getBoundingClientRect()
        return (
          n.textContent === '' &&
          box.width === box.height &&
          box.width > 0 &&
          box.width === 24 &&
          getComputedStyle(n).backgroundColor !== 'rgba(0, 0, 0, 0)'
        )
      }),
    ),
  )
  await button('market_close("UK").choose_quotes 2026-12-11 Success').click()
  assert.equal(await page.locator('.matrix footer button').count(), 2)
  assert.equal(await page.getByLabel('深度').count(), 0)
  await button('market_close("UK").backup_quotes 2026-12-11 Success').hover()
  await page
    .getByRole('tooltip')
    .getByText(/命中 Success/)
    .waitFor()
  await page.mouse.move(1, 1)
  const verifySelection = async (cell) =>
    assert.ok(
      await cell.evaluate((el) => {
        const style = getComputedStyle(el)
        return style.outlineColor === 'rgb(0, 0, 0)' && parseInt(style.outlineWidth) >= 3 && Number(style.zIndex) > 0
      }),
    )
  await verifySelection(button('market_close("UK").choose_quotes 2026-12-11 Success'))
  const checkHighlight = async () => {
    const marks = await page.locator('.matrixCanvas').evaluate((canvas) => {
      const selected = canvas.querySelector('.matrixCell[aria-pressed=true]').getBoundingClientRect()
      return [
        '.matrixRowBand',
        '.matrixDayBand',
        '.matrixAxis [data-selected=true]',
        'header [data-selected=true]',
      ].map((selector, i) => {
        const mark = canvas.querySelector(selector)
        const b = mark.getBoundingClientRect()
        return (
          getComputedStyle(mark).backgroundColor !== 'rgba(0, 0, 0, 0)' &&
          (i % 2
            ? b.left <= selected.left && b.right >= selected.right
            : b.top <= selected.top && b.bottom >= selected.bottom)
        )
      })
    })
    assert.deepEqual(marks, [true, true, true, true], 'Highlight the row, column and both headers together')
  }
  await checkHighlight()
  const up = page.locator('.matrixCanvas path[data-direction=upstream]')
  const down = page.locator('.matrixCanvas path[data-direction=downstream]')
  await page.setViewportSize({ width: 1120, height: 850 })
  assert.ok(await page.evaluate(() => document.documentElement.scrollHeight <= innerHeight))
  await page.setViewportSize({ width: 1440, height: 900 })
  assert.equal(await up.count(), 2)
  assert.equal(await up.first().getAttribute('stroke-width'), '3')
  assert.equal(await page.locator('#tip-upstream').getAttribute('markerWidth'), '6')
  assert.equal(await down.count(), 1)
  assert.notEqual(await up.first().getAttribute('stroke'), await down.first().getAttribute('stroke'))
  assert.equal(await up.and(page.locator('[stroke-dasharray]')).count(), 1)
  assert.equal(await down.first().getAttribute('stroke-dasharray'), null)
  assert.ok(await up.evaluateAll((nodes) => new Set(nodes.map((n) => n.getAttribute('d'))).size === 2))
  assert.equal(await page.locator('.matrixAxis small').filter({ hasText: 'market_close' }).count(), 0)
  await button('DAG').click()
  const dag = page.getByRole('dialog', { name: '任务 DAG' })
  await dag.waitFor()
  await verifyHeader(page, '.taskDag .dagHeader', '.dagTools > button', false)
  assert.ok((await dag.locator('.dagNode').count()) > 2)
  assert.ok((await dag.locator('.dagNode time[datetime]').count()) > 2)
  const canvas = dag.locator('.dagViewport')
  const matrix = () =>
    dag.locator('.dagStage').evaluate((el) => {
      const { a, e, f } = new DOMMatrix(getComputedStyle(el).transform)
      return { scale: a, x: e, y: f }
    })
  assert.ok(
    await dag
      .locator('.dagStage path[data-direction]')
      .evaluateAll(
        (paths) =>
          paths.length > 0 &&
          paths.every(
            (el) =>
              /^M/.test(el.getAttribute('d')) &&
              el.getAttribute('d').includes('C') &&
              !/[HLV]/i.test(el.getAttribute('d')),
          ),
      ),
  )
  const start = await matrix()
  const alternate = dag.locator('.dagNode').filter({ hasText: 'backup_quotes' }).first()
  const icon = alternate.locator('..').getByRole('button', { name: /^在新标签页打开任务详情 / })
  const [titleBox, iconBox] = await Promise.all([alternate.locator('b').boundingBox(), icon.boundingBox()])
  assert.ok(titleBox.x + titleBox.width - 22 <= iconBox.x)
  const openTabs = page.context().pages().length
  const grab = { x: iconBox.x + 10, y: iconBox.y + 10 }
  await page.mouse.move(grab.x, grab.y)
  await page.mouse.down()
  await page.mouse.move(grab.x + 16, grab.y + 12, { steps: 4 })
  await page.mouse.up()
  assert.notDeepEqual(await matrix(), start)
  await alternate.dblclick()
  await dag.getByRole('button', { name: '定位当前实例' }).click()
  assert.equal(page.context().pages().length, openTabs)
  const beforeOpen = await matrix()
  const [detail] = await Promise.all([page.context().waitForEvent('page', { timeout: 5000 }), icon.click()])
  await detail.waitForURL(/backup_quotes/)
  const params = new URLSearchParams(new URL(detail.url()).hash.slice(1))
  assert.equal(params.get('id'), 'market_close("UK").backup_quotes')
  assert.equal(params.get('date'), '2026-12-11')
  await detail.close()
  assert.deepEqual(await matrix(), beforeOpen)
  const box = await canvas.boundingBox()
  const x = Math.floor(box.x + 60),
    y = Math.floor(box.y + 48)
  await page.mouse.move(x, y)
  await page.mouse.down()
  await page.mouse.move(x + 60, y + 35, { steps: 5 })
  await page.mouse.up()
  const afterDrag = await matrix()
  assert.equal(afterDrag.scale, start.scale)
  assert.ok(Math.abs(afterDrag.x - beforeOpen.x - 60) < 1 && Math.abs(afterDrag.y - beforeOpen.y - 35) < 1)
  await page.mouse.wheel(0, -100)
  await page.waitForFunction(
    (scale) => new DOMMatrix(getComputedStyle(document.querySelector('.dagStage')).transform).a > scale,
    start.scale,
  )
  const afterZoom = await matrix()
  const ratio = afterZoom.scale / afterDrag.scale
  assert.ok(Math.abs((x + 60 - box.x - afterDrag.x) * ratio - (x + 60 - box.x - afterZoom.x)) < 2)
  assert.ok(Math.abs((y + 35 - box.y - afterDrag.y) * ratio - (y + 35 - box.y - afterZoom.y)) < 2)
  await verifyRelease(page, dag)
  await button('关闭任务 DAG').click()
  await page.goto(
    process.argv[2] +
      '#' +
      new URLSearchParams({
        page: 'tasks',
        grid: 'anchor',
        target: 'fund_nav("UK").carry_nav',
        focus: 'fund_nav("UK").carry_nav',
        dayKey: '2026-12-14',
        start: '2026-12-14',
        end: '2026-12-14',
      }),
  )
  const carry = button('fund_nav("UK").carry_nav 2026-12-14 Success')
  await carry.waitFor()
  await verifyHeader(page, '.matrixBar', tools, false)
  const friday = button('fund_nav("UK").publish_nav 2026-12-11 Success')
  assert.ok((await friday.boundingBox()).x < (await carry.boundingBox()).x)
  await friday.hover()
  await page
    .getByRole('tooltip')
    .getByText(/派发依据/)
    .waitFor()
  await page.mouse.move(1, 1)
  await page.locator('.matrixCanvas svg path[stroke]').first().waitFor({ state: 'attached' })
  await friday.click()
  const plus = button('展开直接上游')
  await plus.waitFor()
  await verifySelection(friday)
  await checkHighlight()
  assert.ok(await carry.evaluate((el) => getComputedStyle(el).boxShadow.includes('rgb(0, 0, 0)')))
  await page.getByLabel('显示任务组').selectOption('market_close("UK")')
  await carry.waitFor()
  await page.getByLabel('显示任务组').selectOption('')
  await plus.waitFor()
  assert.ok((await plus.boundingBox()).x < (await friday.boundingBox()).x)
  const before = await page.locator('.matrixCell').count()
  await plus.click()
  await page.waitForFunction((n) => document.querySelectorAll('.matrixCell').length > n, before)
  await carry.click()
  await button('查看实例详情').click()
  await page.getByText('首次放行证据').waitFor()
  await button('复盘本次派发').click()
  await dag.getByRole('button', { name: '首次派发时', pressed: true }).waitFor()
  await dag
    .getByText(/首次派发 .*帧/)
    .first()
    .waitFor()
  const prior = dag.locator('.dagNode').filter({ hasText: 'publish_nav' }).filter({ hasText: '2026-12-11' })
  await dag.getByRole('button', { name: '放大', exact: true }).click()
  const original = await matrix()
  await prior.click()
  await dag.getByRole('button', { name: '返回上一步' }).click()
  await dag.getByRole('button', { name: '首次派发时', pressed: true }).waitFor()
  assert.deepEqual(await matrix(), original)
  await button('关闭任务 DAG').click()
  await page.getByText('首次放行证据').waitFor()
  assert.ok(await page.evaluate(() => document.documentElement.scrollHeight <= innerHeight))
  await button('收起详情').click()
  await grid('group', 'fund_nav("UK")', 'fund_nav("UK").custody_positions', '2026-12-14')
  await button('fund_nav("UK").custody_positions 2026-12-14 Success').click()
  await page.mouse.move(1, 1)
  await button('fund_nav("UK").custody_positions 2026-12-14 Success').hover()
  await page
    .getByRole('tooltip')
    .getByText(/本版 2 次/)
    .waitFor()
  await button('查看实例详情').click()
  await page.locator('.runs button').filter({ hasText: 'Failure' }).click()
  await page.getByText(/退出码 2/).waitFor()
  assert.equal(await page.locator('.runs button').count(), 2)
  assert.match(await page.locator('.runs button').first().innerText(), /#2 · v0.*Success/)
  assert.match(await page.locator('.runs button').last().innerText(), /#1 · v0.*Failure/)
  assert.equal(await page.locator('.runs [aria-pressed="true"]').filter({ hasText: 'Failure' }).count(), 1)
  for (const view of ['任务组 Grid', '依赖 Grid']) {
    await button(view).click()
    await page.waitForFunction(
      () =>
        document.querySelector('.dateRange input[name=start]')?.value === '2026-12-07' &&
        document.querySelector('.dateRange input[name=end]')?.value === '2026-12-21',
    )
    await button('选择日期段').click()
    await button('2026-12-11').click()
    await button('2026-12-14').click()
    await button('应用日期').click()
    await button('应用范围').click()
    await page.waitForFunction(
      () => location.hash.includes('start=2026-12-11') && location.hash.includes('end=2026-12-14'),
    )
    await button('fund_nav("UK").custody_positions 2026-12-14 Success').waitFor()
    await button('查看实例详情').click()
  }
} finally {
  await browser.close()
}
