import assert from 'node:assert/strict'
import { createHash } from 'node:crypto'
import { writeFile } from 'node:fs/promises'

const tag = (value) => createHash('sha256').update(value).digest('hex').slice(0, 12)
const monday = '2026-02-09'

export async function observe(page, path) {
  const url = new URL('/v1/' + path, page.url()).href
  const reply = await page.waitForResponse((r) => r.url() === url && r.request().method() === 'POST')
  assert.equal(reply.status(), 200)
  return {
    request: { path, method: 'POST', status: reply.status() },
    input: reply.request().postDataJSON(),
    result: await reply.json(),
  }
}

export async function collect(page, name, selector, calls, fields) {
  // Never export headers, raw payloads, source text, opaque identifiers or commands.
  const requests = calls.map((call) => call.request)
  const report = { requests, viewport: page.viewportSize(), ...fields }
  await writeFile(name + '.json', JSON.stringify(report))
  if (process.env.SEEDRAIL_GRID_SCREENSHOTS === '1') {
    await page.locator(selector).screenshot({ path: name + '.png', animations: 'disabled' })
  }
}

export async function verifyDraft(page, button) {
  const [check] = await Promise.all([observe(page, 'config/check'), button(page, '检查并预览').click()])
  assert.equal(check.input.template, 'pricing')
  assert.ok(check.input.version && check.input.stamp)
  assert.equal(check.result.enabled, true)
  assert.ok(check.result.parameters.portfolio)
  await page.getByLabel('模拟业务日').fill(monday)
  await page.getByLabel(/Portfolio/).fill('A')
  const [run] = await Promise.all([observe(page, 'config/preview'), button(page, '运行模拟').click()])
  assert.equal(run.input.template, check.input.template)
  assert.ok(run.input.version === check.input.version && run.input.stamp === check.input.stamp)
  assert.equal(run.input.day, monday)
  assert.equal(run.input.parameters.portfolio, 'A')
  const { group, date, tasks } = run.result.preview
  assert.equal(group, 'pricing("A")')
  assert.equal(date, monday)
  assert.equal(run.result.preview.parameters.source, 'backup')
  await page.getByText(/pricing\("A"\).*模拟任务/).waitFor()
  await collect(page, 'draft', '.configPreview > details > summary', [check, run], {
    day: date,
    group,
    tasks: tasks.length,
    version: tag(run.input.version),
  })
  return { version: run.input.version, stamp: run.input.stamp }
}

function verifyPair(pair, day, portfolio) {
  assert.equal(pair.sample.day, day)
  const previous = pair.before.preview
  const proposed = pair.after.preview
  for (const side of [previous, proposed]) {
    assert.equal(side.date, day)
    assert.equal(side.parameters.portfolio, portfolio)
  }
  assert.equal(previous.parameters.source, 'exchange')
  assert.equal(proposed.parameters.source, 'backup')
  return { day, before: previous.tasks.length, after: proposed.tasks.length, changedParameter: 'source' }
}

export async function verifyFormal(page, button, draft) {
  const [submission, detail] = await Promise.all([
    observe(page, 'config/submit_review'),
    observe(page, 'config/review'),
    button(page, '提交评审').click(),
  ])
  const { pr, revision } = submission.result
  assert.ok(submission.input.version === draft.version && submission.input.stamp === draft.stamp)
  assert.equal(detail.input.pr, pr)
  assert.equal(detail.result.pr, pr)
  assert.equal(detail.result.revision, revision)
  assert.equal(detail.result.template, 'pricing')
  const round = detail.result.rounds.at(-1)
  assert.equal(round.revision, revision)
  assert.ok(round.base === submission.input.base)
  assert.equal(round.checks.length, 1)
  const [check] = round.checks
  assert.equal(check.status, 'passed')
  const pair = verifyPair(check.results[0], monday, 'A')
  await button(page, '正式检查').click()
  await page.locator('.valueGrid [data-delta="new"]').filter({ hasText: 'backup' }).waitFor()
  await collect(page, 'formal', '.caseResult .valueGrid', [submission, detail], {
    ...pair,
    pr,
    revision,
    main: round.official,
    version: tag(submission.input.version),
    attempt: check.attempt,
    checker: check.checker,
    status: check.status,
  })
  return { pr, revision }
}

export async function verifyTrial(page, press, reference) {
  const [trial] = await Promise.all([observe(page, 'config/simulate_review'), press('运行试跑')])
  const { template, pr, revision } = trial.input
  assert.equal(template, 'pricing')
  assert.deepEqual({ pr, revision }, reference)
  assert.equal(trial.result.results.length, 1)
  const [report] = trial.result.results
  assert.ok(report.trial)
  const pair = verifyPair(report, '2026-02-27', 'UK-2026-02-27')
  await page.locator('.valueGrid').getByText('"UK-2026-02-27"').first().waitFor()
  await collect(page, 'trial', '.caseResult .valueGrid', [trial], { ...pair, pr, revision })
}

export async function verifyRange(page, click) {
  const path = 'seeders/history'
  const [preview] = await Promise.all([observe(page, path), click('预览补登记')])
  const { input, result } = preview
  const days = ['2026-02-05', '2026-02-06', monday]
  assert.equal(input.day, days[0])
  assert.equal(input.end, monday)
  assert.equal(input.template, 'pricing')
  assert.equal(input.include, false)
  assert.deepEqual(input.task_names, ['prices'])
  assert.ok(input.version && input.request_id && !input.confirmation && !input.selected)
  assert.ok(result.confirmation && result.source)
  assert.deepEqual(
    result.days.map((item) => item.day),
    days,
  )
  assert.deepEqual(
    result.items.map((item) => item.day),
    days,
  )
  for (const item of result.items) {
    assert.equal(item.task, 'pricing("UK").prices')
    assert.equal(item.decision, 'choose')
  }
  await page.getByText('3 个业务日').waitFor()
  assert.equal(await page.locator('.historyTable input[type=checkbox]').count(), 3)
  assert.ok(await page.getByRole('button', { name: /核对影响/ }).isDisabled())
  await collect(page, 'range', '.historyCheck', [preview], {
    source: tag(result.source),
    version: tag(input.version),
    includeSeeder: input.include,
    days,
    pending: result.items.length,
  })
  await click('全部重叠项保留')
  await page.getByLabel('换版 2026-02-06 pricing("UK").prices').check()
  await click('核对影响 · 1 项')
  const [commit] = await Promise.all([observe(page, path), click('确认整批登记')])
  assert.ok(commit.input.request_id === input.request_id && commit.input.confirmation === result.confirmation)
  assert.ok(commit.input.version === input.version)
  assert.ok(commit.input.selected.length === 1 && commit.input.selected[0] === result.items[1].key)
  assert.ok(commit.result.batch)
}
