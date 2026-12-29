import assert from 'node:assert/strict'
import { collect, observe } from './browser_form_evidence.mjs'

export async function inspectWait(page, source, key, original, adjust = false) {
  const button = (name) => page.getByRole('button', { name, exact: true })
  const opener = button('核对本项等待')
  await opener.focus()
  const [preview] = await Promise.all([observe(page, 'cascades/preview'), page.keyboard.press('Enter')])
  const { input, result } = preview
  assert.deepEqual(input, { key, start: key.as_of_date, end: key.as_of_date })
  assert.equal(result.source, source)
  assert.deepEqual(result.roots, [original])
  const root = result.items.find((row) => row.id === original)
  assert.equal(root.action, 'reuse')
  assert.equal(root.dispatch_seq, 0)
  const keep = button('关闭，继续按原计划等待')
  await keep.waitFor()
  assert.equal(await button('核对 1 项').count(), 0)
  const dialog = page.getByRole('dialog')
  assert.equal(await dialog.getByRole('checkbox', { name: /延期/ }).isChecked(), false)
  if (!adjust) {
    assert.match(await dialog.innerText(), /之后最多再自动重试 1 次/)
    const widths = await dialog
      .locator('.cascadeTable tbody td')
      .evaluateAll((cells) => cells.slice(0, 2).map((cell) => cell.clientWidth))
    assert.ok(widths[0] >= widths[1], 'Use the full row to display the task and date on narrow screens')
    await collect(page, 'wait', '.singleDesk', [preview], { original, action: root.action, deadline: root.deadline })
    await keep.press('Enter')
    await dialog.waitFor({ state: 'detached' })
    assert.equal(await opener.evaluate((node) => document.activeElement === node), true)
    return
  }
  await page.getByLabel('统一优先级').fill('6000')
  await button('核对 1 项').click()
  const [call] = await Promise.all([observe(page, 'cascades/run'), button('确认级联重跑').click()])
  assert.deepEqual(call.input.items, [{ id: original, paused: true, extend: false }])
  assert.equal(call.input.priority, 6000)
  assert.equal(call.input.token, result.token)
  assert.equal(call.result.request_id, call.input.request_id)
  assert.equal(call.result.source, source)
  assert.equal(call.result.status, 'applied')
  assert.equal(call.result.items.length, 1)
  assert.equal(call.result.items[0].execution_id, original)
  await page.getByText(/已生效，请查看/).waitFor()
  await button('查看请求').click()
  await page.getByText('原执行 ID ' + original + ' · 生效执行 ID ' + original).waitFor()
}
