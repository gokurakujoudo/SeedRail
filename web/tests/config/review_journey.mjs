import { verifyTrial } from '../browser_form_evidence.mjs'
import assert from 'node:assert/strict'
import { verifyHeader } from '../compact_headers.mjs'

export async function inspectAnnotations(page, reference) {
  const press = (name) => page.getByRole('button', { name, exact: true }).click()
  const line = (n) => page.getByRole('button', { name: '支线第 ' + n + ' 行添加评论' })
  await verifyHeader(page, '.reviewDesk > .configLine', ':scope > button', false)
  await verifyHeader(page, '.reviewTabs', ':scope > button', false)
  await line(5).click()
  await line(7).click({ modifiers: ['Shift'] })
  await page.getByText('支线 · L5–L7').waitFor()
  await page.getByLabel('行评论').fill('这个源适合周一吗？')
  await press('发表评论')
  await press('编辑评论')
  await page.getByLabel('行评论').fill('确认周一行情源。')
  await press('保存修改')
  await page.getByText('确认周一行情源。').waitFor()
  await page.locator('.threadLane article').getByText('确认周一行情源。').waitFor()
  await page.getByText('已编辑', { exact: false }).waitFor()
  await press('正式检查')
  await press('编辑情景')
  await page.getByLabel('运行日期').fill('2026-02-27')
  await page.getByLabel('情景标题').fill('月末')
  await page.getByLabel('值 1').fill('f"UK-{as_of_date}"')
  await verifyTrial(page, press, reference)
  await press('保存为共享情景')
  await page.locator('.scenarioList').getByText('月末').waitFor()
  await page.locator('.scenarioHeading').getByText('月末').waitFor()
  await page.locator('.caseResult mark').first().waitFor()
  for (const width of [1440, 1024, 390]) {
    await page.setViewportSize({ width, height: 768 })
    assert.equal(
      await page.evaluate(
        () =>
          document.documentElement.scrollHeight <= innerHeight && document.documentElement.scrollWidth <= innerWidth,
      ),
      true,
    )
  }
  await page.setViewportSize({ width: 1280, height: 800 })
  await page.locator('.taskComparison h3').filter({ hasText: 'prices' }).waitFor()
  await press('关联评审')
  await page.getByText(/editor · 保存共享情景/).waitFor()
  assert.ok(await page.getByLabel('关联情景').inputValue())
}
