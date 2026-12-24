import assert from 'node:assert/strict'

export async function inspectReviewLinks(page) {
  const graph = page.getByRole('region', { name: '版本历史图' })
  const link = graph.getByRole('button', { name: 'main · v3 · PR #2' })
  await link.waitFor()
  for (const width of [1440, 390]) {
    await page.setViewportSize({ width, height: 900 })
    const layout = await graph.evaluate((root) => {
      const elements = Array.from(root.children)
      const nodes = elements.filter((element) => getComputedStyle(element, '::after').content !== 'none')
      const links = [...root.querySelectorAll('button')].filter((button) => !button.hasAttribute('aria-pressed'))
      const rightEdge = Math.max(
        ...nodes.map((node) => {
          const dot = getComputedStyle(node, '::after')
          return node.getBoundingClientRect().left + parseFloat(dot.left) + parseFloat(dot.width)
        }),
      )
      return {
        dots: nodes.length,
        links: links.length,
        clear: links.every((button) => {
          const box = button.getBoundingClientRect()
          return (
            box.left > rightEdge &&
            box.right <= root.getBoundingClientRect().right &&
            button.scrollWidth <= button.clientWidth
          )
        }),
      }
    })
    assert.deepEqual(
      layout,
      { dots: 3, links: 2, clear: true },
      'Review links must clear the three main nodes at ' + width,
    )
  }
  await link.click()
  await page.getByRole('heading', { name: /#2 · 休市停止播种/ }).waitFor()
}
